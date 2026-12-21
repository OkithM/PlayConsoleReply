"""Loopback-only review inbox. Start with python web.py."""
import argparse
import hashlib
import json
import sys
import threading
import time
import tomllib
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import app
from play import Play, Review

STATIC = app.ROOT / "ui"
FILES = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
         "/inbox.js": ("inbox.js", "text/javascript")}
EDITABLE = ("manual", "held")
SAMPLES = [
    ("Maya Patel", 5, "Pixel 8 Pro", "I’ve tried so many habit trackers, but this is the first one I’ve actually stuck with. The weekly progress view is so motivating! Would love to see a dark mode for those late-night check-ins.",
     "Thanks for the kind words, Maya! We’re glad the weekly progress view helps you stay motivated. A dark mode for late-night check-ins is a great suggestion. Thanks for sharing it with us!"),
    ("James Wilson", 3, "Galaxy S23", "Love the design, but my reminders stopped working after the last update. I’ve already checked the notification settings.",
     "Sorry your reminders stopped working, James. Thanks for checking your notification settings and sharing when the problem started. That context is helpful."),
    ("Sofia Chen", 4, "Pixel 7", "Really clean interface and super easy to use. A home screen widget would make it perfect.",
     "Glad you’re enjoying the design, Sofia! Thanks for letting us know a home screen widget would make tracking easier."),
    ("Daniel Brooks", 2, "Galaxy A54", "The app freezes when I try to open my monthly stats. Hope this gets fixed soon.",
     "Sorry the monthly stats screen is freezing, Daniel. Thanks for explaining exactly where it happens."),
    ("Amara Okafor", 5, "OnePlus 12", "Finally hit my 30-day streak! The little celebrations make my morning.", "Congratulations on 30 days, Amara! We’re glad the celebrations help you start the day."),
    ("Leo Garcia", 4, "Pixel 9", "Could you add more colors for the habit icons? I use them to group my routines.", "Thanks for the suggestion, Leo. It’s helpful to understand how you group your routines."),
    ("Nina Park", 5, "Galaxy S24", "The daily checklist has made a big difference for me.", "We’re happy your daily checklist is making a difference. Thanks, Nina!"),
    ("Oliver King", 1, "Pixel 8", "My streak disappeared after I switched phones.", "Sorry about your missing streak, Oliver. Thanks for telling us what happened after switching phones."),
    ("Avery Bell", 5, "Pixel 7a", "The charts are so helpful.", "So glad the charts are helping you, Avery!"),
    ("Alex Lee", 4, "Galaxy S22", "I would love more options for reminders.", "Thanks for sharing your feedback on reminders, Alex!"),
    ("Isla Scott", 5, "Pixel 8", "I enjoy starting each day with this app.", "Thanks for making us part of your morning, Isla!"),
    ("Evan Kim", 4, "OnePlus 11", "Very simple to set up and use.", "We’re happy setup went smoothly. Thank you!"),
]


class Conflict(Exception):
    pass


def version(row):
    data = [row[k] for k in ("id", "stars", "text", "updated", "state", "reply", "draft")]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def manual_queue(db):
    db.execute("UPDATE reviews SET state='manual' WHERE state='pending'")


class Inbox:
    def __init__(self, cfg, db, demo=False):
        self.cfg, self.db, self.demo = cfg, db, demo
        self.lock = threading.Lock()
        self.synced = None
        with db:
            if demo:
                self.synced = int(time.time() * 1000)
                for i, (name, stars, device, text, reply) in enumerate(SAMPLES):
                    minutes = [8, 32, 64, 120, 195, 250, 362, 450, 480, 600, 780, 900][i]
                    app.save(db, Review(str(i), stars, text, self.synced - minutes * 60000,
                                        reply if i >= 8 else "", name, device, "2.4.1", "en"))
                    if i < 8:
                        db.execute("UPDATE reviews SET draft=?,settings='sample' WHERE id=?", (reply, str(i)))
            manual_queue(db)

    def listing(self):
        with self.db:
            manual_queue(self.db)
        rows = self.db.execute("SELECT * FROM reviews ORDER BY updated DESC, id")
        return dict(package=self.cfg["package"], demo=self.demo, synced=self.synced,
                    model=self.cfg["model"], reviews=[dict(dict(r), rev=version(r)) for r in rows])

    def find(self, data):
        row = self.db.execute("SELECT * FROM reviews WHERE id=?", (data.get("id"),)).fetchone()
        if not row or row["state"] not in EDITABLE or version(row) != data.get("rev"):
            raise Conflict("This review or draft changed. Copy any edits and reload the inbox.")
        return row

    def client(self):
        if not Path(self.cfg["credentials"]).is_file():
            raise ValueError("Service account file missing. Check credentials in config.toml.")
        return Play(self.cfg)

    def action(self, path, data):
        if path == "/api/reviews":
            return self.listing()
        if path == "/api/sync":
            warning = ""
            if not self.demo:
                play = self.client()
                with closing(play.session):
                    warning = app.sync(self.db, play, self.cfg, app.ROOT / "reports")
            self.synced = int(time.time() * 1000)
            return dict(self.listing(), warning=warning)
        if path not in ("/api/generate", "/api/save", "/api/send"):
            raise ValueError("Unknown action.")
        row = self.find(data)
        if path == "/api/generate":
            if self.demo:
                original = SAMPLES[int(row["id"])][4]
                alternative = original.replace("!", ".").replace("Thanks", "Thank you")
                if alternative == original:
                    alternative = "Thanks for the feedback. " + original
                draft = alternative if row["draft"] == original else original
            else:
                if app.UNSAFE.search(row["text"]):
                    raise ValueError("Write a reply manually. This review may contain contact details.")
                draft = app.generate(self.cfg, row)
            if not app.valid(draft):
                raise ValueError("The model did not return a suitable reply. Edit manually or try again.")
        else:
            draft = data.get("draft")
            if not isinstance(draft, str) or len(draft) > 350:
                raise ValueError("Enter up to 350 characters.")
        if path == "/api/send":
            if not draft.strip() or draft != row["draft"]:
                raise Conflict("Save and review the current draft before sending.")
            if self.demo:
                with self.db:
                    self.db.execute("UPDATE reviews SET state='answered',reply=? WHERE id=?", (draft, row["id"]))
            else:
                play = self.client()
                with closing(play.session):
                    error = app.publish(self.db, play, row, draft, manual=True)
                if error:
                    raise Conflict(error)
        else:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.find(data)
                source = "generated" if path == "/api/generate" else ""
                self.db.execute("UPDATE reviews SET state='manual',draft=?,settings=? WHERE id=?",
                                (draft, source, row["id"]))
        saved = self.db.execute("SELECT * FROM reviews WHERE id=?", (row["id"],)).fetchone()
        return dict(dict(saved), rev=version(saved))


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, data, mime="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        path = urlsplit(self.path).path
        if not self.allowed() or path not in FILES:
            return self.respond(404, {})
        name, mime = FILES[path]
        self.respond(200, (STATIC / name).read_bytes(), mime)

    def do_POST(self):
        if (not self.allowed() or self.headers.get("Origin") != "http://" + self.headers["Host"]
                or self.headers.get_content_type() != "application/json"):
            return self.respond(403, {"error": "Open the app from its local address."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16384:
                raise ValueError("Invalid request size.")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Invalid request.")
            with self.server.inbox.lock:
                result = self.server.inbox.action(self.path, data)
        except Conflict as error:
            return self.respond(409, {"error": str(error)})
        except (ValueError, RuntimeError) as error:
            return self.respond(400, {"error": str(error)})
        except ModuleNotFoundError:
            return self.respond(503, {"error": "Install packages with python -m pip install -r requirements.txt"})
        except Exception as error:
            print(type(error).__name__, error)
            message = {"/api/generate": "Check that the configured LLM is running.",
                       "/api/send": "Could not confirm sending. Sync reviews before trying again."}
            return self.respond(502, {"error": message.get(self.path, "Request failed. Check the terminal.")})
        self.respond(200, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="Use temporary sample reviews")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    config = app.ROOT / "config.toml"
    demo = (args.demo or not config.exists() or
            tomllib.loads(config.read_text(encoding="utf-8")).get("package") == "com.example.app")
    cfg = {"package": "Habitly", "model": "Sample replies"} if demo else app.read_config(require_key=False)
    path = ":memory:" if demo else app.ROOT / (cfg["package"] + ".sqlite3")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        db = app.database(path, check_same_thread=False)
        with closing(db):
            server.inbox = Inbox(cfg, db, demo)
            url = f"http://127.0.0.1:{server.server_port}/"
            print("Demo inbox" if demo else "Review inbox", url, flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            server.serve_forever()


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    try:
        main()
    except KeyboardInterrupt:
        pass
