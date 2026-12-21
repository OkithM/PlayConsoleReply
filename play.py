"""Google Play Android Publisher and monthly review reports."""

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit


class ReviewRejected(Exception):
    """Google rejected this individual review ID or reply."""


class GoogleAPIError(RuntimeError):
    """An HTTP failure from the Play Reviews API or the reports bucket."""

    def __init__(self, message, *, status=None, reason=""):
        super().__init__(message)
        self.status = status
        self.reason = reason

    @property
    def access_denied(self):
        return self.status == 403 and self.reason in (
            "", "forbidden", "PERMISSION_DENIED", "accessDenied", "IAM_PERMISSION_DENIED")


def api_error(resp, method, url, package, account, project):
    error = {}
    # Only surface Google's reason codes. Messages and request headers can contain private data.
    try:
        error = resp.json().get("error", {})
        codes = [entry.get("reason") for key in ("details", "errors")
                 for entry in error.get(key, []) if isinstance(entry, dict)]
        codes.append(error.get("status"))
    except (ValueError, AttributeError, TypeError):
        codes = []
    reason = next((code for code in codes if isinstance(code, str)
                   and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", code)), "")
    status = resp.status_code
    storage = urlsplit(url).hostname == "storage.googleapis.com"
    if storage:
        operation = "list" if urlsplit(url).path.endswith("/o") else "get"
        source = f"Historical reports (storage.objects.{operation})"
    else:
        source = f"Google Play reviews for {package}"
    if reason in ("SERVICE_DISABLED", "accessNotConfigured"):
        api = "Cloud Storage API" if storage else "Google Play Android Developer API"
        hint = f"Enable the {api} in Google Cloud project {project}."
    elif status == 429 or reason in ("rateLimitExceeded", "quotaExceeded", "dailyLimitExceeded"):
        hint = "Quota exceeded. Try again later."
    elif status == 403 and storage:
        # Never print Google response bodies, URLs, headers, or tokens.
        message = str(error.get("message", "") if isinstance(error, dict) else "").lower()
        if reason in ("ACCESS_TOKEN_SCOPE_INSUFFICIENT", "insufficientPermissions") or (
                "insufficient authentication scopes" in message):
            reason = "ACCESS_TOKEN_SCOPE_INSUFFICIENT"
            hint = "Google rejected the token scope. Check devstorage.read_only."
        elif "anonymous caller" in message:
            reason = "ANONYMOUS_CALLER"
            hint = "Google received an anonymous request. Check the service account session."
        else:
            hint = ("Check the copied Reviews URI and the Play account's 'View app information and "
                    "download bulk reports (read-only)' permission. Recent changes can take time to reach Storage.")
    elif status == 403:
        hint = (f"Check {account} has app access and 'Reply to reviews' in Play Console. "
                f"Verify the Google Play Android Developer API is enabled in {project}.")
    elif status == 404:
        hint = "Copy the Reviews bucket URI from Play Console." if storage else "Check the app package name."
    else:
        hint = resp.reason
    label = f"HTTP {status}" + (f", {reason}" if reason else "")
    return GoogleAPIError(f"{source} {method} failed ({label}). {hint}",
                          status=status, reason=reason)


@dataclass(frozen=True)
class Review:
    id: str
    stars: int
    text: str
    updated: int  # Unix milliseconds
    reply: str = ""
    author: str = ""
    device: str = ""
    version: str = ""
    language: str = ""


def parse_review(data):
    comments = data["comments"]
    user = next(c["userComment"] for c in comments if "userComment" in c)
    reply = next((c["developerComment"]["text"] for c in comments if "developerComment" in c), "")
    stamp = user["lastModified"]
    millis = int(stamp["seconds"]) * 1000 + int(stamp.get("nanos", 0)) // 1_000_000
    return Review(data["reviewId"], int(user["starRating"]), user.get("text", "").strip(),
                  millis, reply, data.get("authorName", ""),
                  user.get("deviceMetadata", {}).get("productName") or user.get("device", ""),
                  user.get("appVersionName", ""), user.get("reviewerLanguage", ""))


def link_id(link):
    # Both current reviewId query strings and older Play Console fragments.
    match = re.search(r"[?&#:]reviewid=([^&#\s]+)", link, re.I)
    if not match:
        match = re.search(r"#ReviewPlace:id=([^&#\s]+)", link, re.I)
    return unquote(match[1]) if match else ""


def parse_report(raw, package):
    encoding = "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif raw[1:2] == b"\0":
        encoding = "utf-16-le"
    rows = csv.DictReader(io.StringIO(raw.decode(encoding), newline=""))
    required = {"Package Name", "Review Text", "Star Rating", "Review Submit Millis Since Epoch"}
    if not required.issubset(rows.fieldnames or []):
        raise ValueError("Expected a Google Play monthly reviews CSV")
    for row in rows:
        if row["Package Name"] != package:
            continue
        text = "\t".join(filter(None, [row.get("Review Title"), row["Review Text"]])).strip()
        if not text:
            continue
        updated = row.get("Review Last Update Millis Since Epoch") or row["Review Submit Millis Since Epoch"]
        yield Review(link_id(row.get("Review Link") or ""), int(row["Star Rating"]), text,
                     int(updated), row.get("Developer Reply Text") or "", "",
                     row.get("Device") or "", row.get("App Version Name") or "",
                     row.get("Reviewer Language") or "")


def report_location(uri, package):
    if not isinstance(uri, str):
        raise GoogleAPIError("The reports_uri value must be a string.")
    try:
        bucket = urlsplit(uri.strip())
    except ValueError:
        raise GoogleAPIError("The configured Reviews URI is invalid.") from None
    if (bucket.scheme != "gs" or not re.fullmatch(r"[a-z0-9._-]+", bucket.netloc)
            or bucket.path not in ("", "/", "/reviews", "/reviews/")
            or bucket.query or bucket.fragment):
        raise GoogleAPIError("Use the gs:// URI copied from the Reviews page in Play Console.")
    return (f"https://storage.googleapis.com/storage/v1/b/{bucket.netloc}/o",
            f"reviews/reviews_{package}_")


def report_months(start, now):
    """Newest first. Focus Track's first export in Play Console was July 2025."""
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", str(start)):
        raise GoogleAPIError('Use YYYY-MM for reports_start_month in config.toml.')
    year, month = map(int, str(start).split("-"))
    first = year * 12 + month - 1
    last = now.year * 12 + now.month - 1
    if year < 2012 or first > last:
        raise GoogleAPIError("Check reports_start_month. It must be a past or current Play month.")
    for index in range(last, first - 1, -1):
        yield f"{index // 12:04d}{index % 12 + 1:02d}"


class Play:
    def __init__(self, config):
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account

        scopes = ["https://www.googleapis.com/auth/androidpublisher"]
        if config.get("reports_uri"):
            scopes.append("https://www.googleapis.com/auth/devstorage.read_only")
        credentials = service_account.Credentials.from_service_account_file(
            config["credentials"], scopes=scopes)
        self.session = AuthorizedSession(credentials)
        self.account = credentials.service_account_email
        self.project = credentials.project_id
        self.package = config["package"]
        self.report_start = config.get(
            "reports_start_month", "2025-07" if self.package == "com.okithm.focustrack" else None)
        self.base = ("https://androidpublisher.googleapis.com/androidpublisher/v3/"
                     f"applications/{self.package}/reviews")

    def request(self, method, url, **kwargs):
        resp = self.session.request(method, url, timeout=45, **kwargs)
        if url.startswith(self.base + "/") and resp.status_code in (400, 404):
            if resp.status_code == 404 and method == "GET":
                return None
            raise ReviewRejected(f"Google rejected this review or reply (HTTP {resp.status_code}).")
        if not resp.ok:
            raise api_error(resp, method, url, self.package, self.account, self.project)
        return resp

    def recent(self):
        params = {"maxResults": 100}
        while True:
            data = self.request("GET", self.base, params=params).json()
            for item in data.get("reviews", []):
                yield parse_review(item)
            token = data.get("tokenPagination", {}).get("nextPageToken")
            if not token:
                return
            params["token"] = token

    def get(self, review_id):
        resp = self.request("GET", f"{self.base}/{quote(review_id, safe='')}")
        return parse_review(resp.json()) if resp is not None else None

    def reply(self, review_id, text):
        url = f"{self.base}/{quote(review_id, safe='')}:reply"
        return self.request("POST", url, json={"replyText": text}).json()["result"]["replyText"]

    def reports(self, uri):
        url, prefix = report_location(uri, self.package)
        params = {"prefix": prefix, "fields": "nextPageToken,items(name,generation)"}
        while True:
            try:
                page = self.request("GET", url, params=params).json()
            except GoogleAPIError as error:
                # A report reader can sometimes fetch known CSVs without listing objects.
                # Only use this path on a first-page access denial. Never bypass quota
                # failures, change buckets, try other accounts or broaden the scope.
                if not error.access_denied or "pageToken" in params or self.report_start is None:
                    raise
                yield from self._monthly_reports(url, prefix, error)
                return
            for obj in page.get("items", []):
                name = obj["name"]
                if re.fullmatch(re.escape(prefix) + r"\d{6}\.csv", name):
                    yield url + "/" + quote(name, safe=""), obj["generation"]
            if not page.get("nextPageToken"):
                return
            params["pageToken"] = page["nextPageToken"]

    def _monthly_reports(self, url, prefix, listing_error):
        found = False
        for month in report_months(self.report_start, datetime.now(timezone.utc)):
            name = f"{prefix}{month}.csv"
            target = url + "/" + quote(name, safe="")
            try:
                meta = self.request("GET", target, params={"fields": "generation"}).json()
            except GoogleAPIError as error:
                if error.status == 404:
                    continue  # No review export for this month.
                if error.status == 403:
                    raise GoogleAPIError(
                        "Historical reports (storage.objects.list) returned HTTP 403. "
                        f"Direct CSV check for {month} also failed. {error}",
                        status=403, reason=error.reason) from error
                raise
            found = True
            yield target, meta["generation"]
        if not found:
            raise GoogleAPIError(
                f"{listing_error} No monthly CSV was found since {self.report_start}. "
                "Verify the date range in Play Console.") from listing_error

    def download(self, url, generation):
        return self.request("GET", url, params={"alt": "media", "generation": generation}).content


def report_sources(play, uri, folder: Path):
    for path in sorted(folder.glob("*.csv")):
        yield str(path), str(path.stat().st_mtime_ns), path.read_bytes
    if uri:
        for url, generation in play.reports(uri):
            yield url, generation, lambda u=url, g=generation: play.download(u, g)
