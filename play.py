"""Google Play Android Publisher and monthly review reports."""

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit


class ReviewRejected(Exception):
    """Google rejected this individual review ID or reply."""


class GoogleAPIError(RuntimeError):
    """An HTTP failure from the Play Reviews API or the reports bucket."""


def api_error(resp, method, url, package, account, project):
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
    source = "Historical reports (Cloud Storage)" if storage else f"Google Play reviews for {package}"
    label = f"HTTP {status}" + (f", {reason}" if reason else "")
    if reason in ("SERVICE_DISABLED", "accessNotConfigured"):
        api = "Cloud Storage API" if storage else "Google Play Android Developer API"
        hint = f"Enable the {api} in Google Cloud project {project}."
    elif status == 429 or reason in ("rateLimitExceeded", "quotaExceeded", "dailyLimitExceeded"):
        hint = "Quota exceeded. Try again later."
    elif status == 403 and storage:
        hint = (f"Check the Reviews bucket URI and grant {account} the account-level "
                "'View app information and download bulk reports (read-only)' permission in Play Console.")
    elif status == 403:
        hint = (f"Check {account} has app access and 'Reply to reviews' in Play Console. "
                f"Verify the Google Play Android Developer API is enabled in {project}.")
    elif status == 404:
        hint = "Copy the Reviews bucket URI from Play Console." if storage else "Check the app package name."
    else:
        hint = resp.reason
    return GoogleAPIError(f"{source} {method} failed ({label}). {hint}")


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
        bucket = urlsplit(uri)
        if bucket.scheme != "gs" or not re.fullmatch(r"[a-z0-9._-]+", bucket.netloc):
            raise ValueError("Set reports_uri to the gs:// URI from Play Console.")
        url = f"https://storage.googleapis.com/storage/v1/b/{bucket.netloc}/o"
        prefix = f"reviews/reviews_{self.package}_"
        params = {"prefix": prefix, "fields": "nextPageToken,items(name,generation)"}
        while True:
            page = self.request("GET", url, params=params).json()
            for obj in page.get("items", []):
                name = obj["name"]
                if re.fullmatch(re.escape(prefix) + r"\d{6}\.csv", name):
                    yield url + "/" + quote(name, safe=""), obj["generation"]
            if not page.get("nextPageToken"):
                return
            params["pageToken"] = page["nextPageToken"]

    def download(self, url, generation):
        return self.request("GET", url, params={"alt": "media", "generation": generation}).content


def report_sources(play, uri, folder: Path):
    for path in sorted(folder.glob("*.csv")):
        yield str(path), str(path.stat().st_mtime_ns), path.read_bytes
    if uri:
        for url, generation in play.reports(uri):
            yield url, generation, lambda u=url, g=generation: play.download(u, g)
