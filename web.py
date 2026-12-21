"""Loopback-only review inbox. Start with python web.py."""
import argparse
import hashlib
import json
import sys
import threading
import time
import tomllib
import webbrowser
from contextlib import ExitStack, closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import app
from play import Play, Review

STATIC = app.ROOT / "ui"
FILES = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
         "/theme.js": ("theme.js", "text/javascript"),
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
NOTES_SAMPLES = [
    ("Sam Rivera", 4, "Pixel 9", "I use this for lecture notes. Could you add folders for each class?",
     "Thanks, Sam! Folders for each class sound useful. We appreciate the suggestion."),
    ("Rae Kim", 5, "Galaxy S24", "Pinning a note to the top of my list is so handy.",
     "Glad pinned notes are helping you stay organized, Rae!"),
    ("Ben Ford", 3, "Pixel 8", "Finding older notes takes a while. A date filter would help.",
     "Thanks for sharing how you look up older notes, Ben. We appreciate the feedback on date filters."),
]


class Conflict(Exception):
    pass


def version(package, row):
    data = [package] + [row[k] for k in ("id", "stars", "text", "updated", "state", "reply", "draft")]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def manual_queue(db):
    db.execute("UPDATE reviews SET state='manual' WHERE state='pending'")


class Inbox:
    def __init__(self, cfg, db, demo=False, samples=SAMPLES):
        self.cfg, self.db, self.demo = cfg, db, demo
        self.samples = samples
        self.synced = None
        with db:
            if demo:
                self.synced = int(time.time() * 1000)
                for i, (name, stars, device, text, reply) in enumerate(samples):
                    minutes = [8, 32, 64, 120, 195, 250, 362, 450, 480, 600, 780, 900][i]
                    app.save(db, Review(str(i), stars, text, self.synced - minutes * 60000,
                                        reply if i >= 8 else "", name, device, "2.4.1", "en"))
                    if i < 8:
                        db.execute("UPDATE reviews SET draft=?,settings='sample' WHERE id=?", (reply, str(i)))
            manual_queue(db)

    def serialize(self, row):
        return dict(dict(row), rev=version(self.cfg["package"], row))

    def listing(self):
        with self.db:
            manual_queue(self.db)
        rows = self.db.execute("SELECT * FROM reviews ORDER BY updated DESC, id")
        return dict(package=self.cfg["package"], demo=self.demo, synced=self.synced,
                    model=self.cfg["model"], reviews=[self.serialize(r) for r in rows])

    def find(self, data, *, edit=False):
        row = self.db.execute("SELECT * FROM reviews WHERE id=?", (data.get("id"),)).fetchone()
        if not row or version(self.cfg["package"], row) != data.get("rev"):
            raise Conflict("This review or draft changed. Copy any edits and reload the inbox.")
        if edit:
            if row["state"] != "answered" or not row["reply"]:
                raise Conflict("This review has no editable published reply.")
        elif row["state"] not in EDITABLE:
            raise Conflict("This review is no longer awaiting a reply. Reload the inbox.")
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
        if path not in ("/api/generate", "/api/save", "/api/send", "/api/update"):
            raise ValueError("Unknown action.")
        edit = path == "/api/update"
        row = self.find(data, edit=edit)
        if path == "/api/generate":
            if self.demo:
                original = self.samples[int(row["id"])][4]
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
        if edit or path == "/api/send":
            if edit:
                if not draft.strip() or draft.strip() == row["reply"].strip():
                    raise ValueError("Enter a new reply before updating.")
            elif not draft.strip() or draft != row["draft"]:
                raise Conflict("Save and review the current draft before sending.")
            if self.demo:
                with self.db:
                    self.db.execute("UPDATE reviews SET state='answered',reply=?,draft='',settings='' WHERE id=?",
                                    (draft, row["id"]))
            else:
                play = self.client()
                with closing(play.session):
                    error = app.publish(self.db, play, row, draft, manual=True, edit=edit)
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
        return self.serialize(saved)


class Inboxes:
    """Route each request independently so browser tabs can use different apps."""
    def __init__(self, cfg, demo, stack):
        self.cfg, self.demo, self.stack = cfg, demo, stack
        self.lock = threading.Lock()
        self.default = cfg["package"]
        self.opened = {}
        self.packages = [self.default]
        self.registry = self.open(self.default).db
        if demo:
            self.packages.append("Jotpad")
        else:
            with self.registry:
                self.registry.execute("CREATE TABLE IF NOT EXISTS apps(package TEXT PRIMARY KEY COLLATE NOCASE)")
                for (name,) in self.registry.execute("SELECT package FROM apps ORDER BY package"):
                    if app.valid_package(name) and name.lower() != self.default.lower():
                        self.packages.append(name)

    def open(self, name):
        if name not in self.opened:
            path = ":memory:" if self.demo else app.ROOT / (name + ".sqlite3")
            db = self.stack.enter_context(closing(app.database(path, check_same_thread=False)))
            samples = NOTES_SAMPLES if name == "Jotpad" else SAMPLES
            self.opened[name] = Inbox(dict(self.cfg, package=name), db, self.demo, samples)
        return self.opened[name]

    def action(self, path, data):
        with self.lock:
            name = data.get("package")
            if path == "/api/add":
                if self.demo or not app.valid_package(name):
                    raise ValueError("Enter a valid Google Play package name, such as org.example.notes.")
                if any(p.lower() == name.lower() for p in self.packages):
                    raise ValueError("This app is already in the list.")
                self.open(name)
                with self.registry:
                    self.registry.execute("INSERT INTO apps VALUES (?)", (name,))
                self.packages.append(name)
                path = "/api/reviews"
            if path == "/api/reviews" and "package" not in data:
                preferred = data.get("preferred")
                name = preferred if preferred in self.packages else self.default
            if name not in self.packages:
                raise ValueError("Select an app from the inbox.")
            result = self.open(name).action(path, data)
            if path in ("/api/reviews", "/api/sync"):
                result["packages"] = self.packages.copy()
            return result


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
                       "/api/update": "Could not confirm the update. Sync reviews before trying again.",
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
    with ExitStack() as stack, ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.inbox = Inboxes(cfg, demo, stack)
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
