"""Read-only checks for the Focus Track configuration in this Replydesk folder."""

import sys
import tomllib
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from play import GoogleAPIError, Play, report_location

ROOT = Path(__file__).resolve().parent
EXPECTED_URI = "gs://pubsite_prod_5925778957734750935/reviews/"
PACKAGE = "com.okithm.focustrack"
ACCOUNT = "play-review-manager@playconsolereply.iam.gserviceaccount.com"
KNOWN_MONTH = "202611"  # A monthly report shown in the owner's Play Console.


def probe(client):
    """Test listing and a known CSV independently. No review content is printed or stored."""
    endpoint, prefix = report_location(EXPECTED_URI, PACKAGE)
    listed = readable = False
    try:
        result = client.request("GET", endpoint, params={
            "prefix": prefix, "fields": "items(name)", "maxResults": 1
        }, allow_redirects=False)
        if result.status_code != 200:
            print("Unexpected listing response. No redirect was followed.")
            return 1
        listed = True
        print("LIST OK. Google accepted the Focus Track prefix.")
    except GoogleAPIError as error:
        print("LIST failed.", error)
        if not error.access_denied:
            return 1
    target = endpoint + "/" + quote(f"{prefix}{KNOWN_MONTH}.csv", safe="")
    try:
        with client.request("GET", target, params={"alt": "media"},
                            headers={"Range": "bytes=0-0"}, stream=True,
                            allow_redirects=False) as response:
            if response.status_code not in (200, 206):
                print("Unexpected response for the CSV. No redirect was followed.")
                return 1
            readable = True
            print(f"GET OK. Google allowed the {KNOWN_MONTH} report.")
    except GoogleAPIError as error:
        print("GET failed.", error)
        if error.status == 404:
            print("Check the November 2026 report in Play Console.")
        elif error.status == 403 and not listed:
            print("Both operations were denied. The monthly fallback needs read access too.")
    if readable:
        print("Run Sync reviews." if listed else "Run Sync reviews with the patched monthly fallback.")
        return 0
    return 1


def main():
    with (ROOT / "config.toml").open("rb") as file:
        cfg = tomllib.load(file)
    if cfg.get("package") != PACKAGE:
        print("The configured package does not match Focus Track. Stopping.")
        return 2
    if cfg.get("reports_uri", "").strip().rstrip("/") != EXPECTED_URI.rstrip("/"):
        print("The configured URI differs from the one copied from Play Console.")
        print('reports_uri = "' + EXPECTED_URI + '"')
        return 2
    cfg["credentials"] = str(ROOT / Path(cfg["credentials"]).expanduser())
    client = Play(cfg)
    with closing(client.session):
        if client.account != ACCOUNT or client.project != "playconsolereply":
            print("Service account or project mismatch. Stopping before sending any requests.")
            return 2
        print("Package, URI, service account and project match the verified settings.")
        return probe(client)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileNotFoundError:
        sys.exit("Check that config.toml and its existing credentials file are available.")
    except ModuleNotFoundError:
        sys.exit("Run this with the Python environment you use to run Replydesk.")
    except (KeyError, TypeError, ValueError):
        sys.exit("Check config.toml and the service account configuration locally.")
    except Exception as exc:
        sys.exit("Check failed (" + type(exc).__name__ + "). Private error details were omitted.")
