import io
import json
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import app
import web
from play import GoogleAPIError, Review, parse_review


class AppSelectionTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(app, "ROOT", Path(folder)))
        self.cfg = dict(package="org.test.first", model="local")
        self.other = "org.test.second"
        self.stack = self.enterContext(ExitStack())
        self.apps = web.Inboxes(self.cfg, False, self.stack)

    def test_add_and_reopen(self):
        added = self.apps.action("/api/add", {"package": self.other})
        self.assertEqual(added["packages"], ["org.test.first", self.other])
        self.assertEqual(added["package"], self.other)
        self.assertEqual(added["reviews"], [])
        self.stack.close()
        reopened = web.Inboxes(self.cfg, False, self.stack)
        self.assertEqual(reopened.action("/api/reviews", {"preferred": self.other}), added)
        self.assertEqual(reopened.action("/api/reviews", {"preferred": "Habitly"})["package"],
                         self.cfg["package"])

    def test_reject_invalid_or_unregistered_packages(self):
        for name in ("../outside", "C:\\folder", "NUL.test", None, [], "ORG.test.first"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.apps.action("/api/add", {"package": name})
        with self.assertRaises(ValueError):
            self.apps.action("/api/reviews", {"package": self.other})
        with self.assertRaises(ValueError):
            self.apps.action("/api/sync", {})
        self.assertEqual(list(app.ROOT.iterdir()), [app.ROOT / "org.test.first.sqlite3"])

    def test_same_review_id_in_two_apps(self):
        self.apps.action("/api/add", {"package": self.other})
        first = self.cfg["package"]
        for name in (first, self.other):
            inbox = self.apps.open(name)
            with inbox.db:
                app.save(inbox.db, Review("id", 4, "Nice app", 123))
        def review(name):
            return self.apps.action("/api/reviews", {"package": name})["reviews"][0]
        edit = dict(review(first), package=self.other, draft="First app only")
        with self.assertRaises(web.Conflict):
            self.apps.action("/api/save", edit)
        edit["package"] = first
        self.apps.action("/api/save", edit)
        self.assertEqual(review(first)["draft"], edit["draft"])
        self.assertEqual(review(self.other)["draft"], "")

    def test_sync_uses_selected_package(self):
        self.apps.action("/api/add", {"package": self.other})
        with patch.object(web.Inbox, "client"), patch("app.sync", return_value="") as sync:
            result = self.apps.action("/api/sync", {"package": self.other})
        self.assertEqual(sync.call_args.args[2]["package"], self.other)
        self.assertIsNotNone(result["synced"])
        self.assertIsNone(self.apps.action("/api/reviews", {})["synced"])

    def test_demo_switch_stays_local(self):
        demo = web.Inboxes(dict(package="Habitly", model="Sample"), True, self.stack)
        first = demo.action("/api/reviews", {})
        second = demo.action("/api/sync", {"package": first["packages"][1]})
        self.assertNotEqual(first["reviews"][0]["text"], second["reviews"][0]["text"])
        with self.assertRaises(ValueError):
            demo.action("/api/add", {"package": self.other})


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.db = app.database(":memory:")
        self.addCleanup(self.db.close)
        self.cfg = dict(package="org.test.app", model="local", style="", llm_url="", batch_size=10)
        self.review = Review("id", 4, "Good app!", 123, author="Alex")
        app.save(self.db, self.review)
        self.inbox = web.Inbox(self.cfg, self.db)
        self.play = Mock()
        self.play.get.return_value = self.review
        self.play.reply.side_effect = lambda rid, text: text
        self.inbox.client = Mock(return_value=self.play)
        self.row = self.inbox.action("/api/reviews", {})["reviews"][0]

    def save(self, text):
        return self.inbox.action("/api/save", dict(self.row, draft=text))

    def answered(self):
        live = Review("id", 4, "Good app!", 123, "Original reply", author="Alex")
        self.play.get.return_value = live
        app.save(self.db, live)
        return self.inbox.listing()["reviews"][0]

    def test_update_published_reply(self):
        edit = dict(self.answered(), draft="Thanks for the feedback, Alex!")
        for action in ("save", "generate", "send"):
            with self.assertRaises(web.Conflict):
                self.inbox.action("/api/" + action, edit)
        result = self.inbox.action("/api/update", edit)
        self.play.get.assert_called_once_with("id")
        self.play.reply.assert_called_once_with("id", edit["draft"])
        self.assertEqual(result["reply"], edit["draft"])
        self.assertEqual(result["state"], "answered")
        self.assertEqual(self.inbox.listing()["reviews"], [result])
        with self.assertRaises(web.Conflict):
            self.inbox.action("/api/update", edit)
        self.play.reply.assert_called_once()

    def test_update_requires_answer_and_changed_valid_text(self):
        with self.assertRaises(web.Conflict):
            self.inbox.action("/api/update", dict(self.row, draft="Not an edit"))
        row = self.answered()
        for draft in ("   ", "Original reply ", "x"*351, None):
            with self.assertRaises(ValueError):
                self.inbox.action("/api/update", dict(row, draft=draft))
        for state in ("unavailable", "archive"):
            self.db.execute("UPDATE reviews SET state=?", (state,))
            row = self.inbox.listing()["reviews"][0]
            with self.assertRaises(web.Conflict):
                self.inbox.action("/api/update", dict(row, draft="New reply"))
        self.play.get.assert_not_called()
        self.play.reply.assert_not_called()

    def test_update_conflict_refreshes_live_reply(self):
        for live in (Review("id", 4, "Good app!", 123, "Changed elsewhere"),
                     Review("id", 1, "Edited review", 456, "Original reply"),
                     Review("id", 4, "Good app!", 123)):
            with self.subTest(live=live):
                self.db.execute("DELETE FROM reviews")
                edit = dict(self.answered(), draft="New reply")
                self.play.get.return_value = live
                with self.assertRaises(web.Conflict):
                    self.inbox.action("/api/update", edit)
                result = self.inbox.listing()["reviews"][0]
                self.assertEqual(result["reply"], live.reply)
                self.assertEqual(result["state"], "answered" if live.reply else "manual")
        self.play.reply.assert_not_called()

    def test_rejected_edit_keeps_original_answer(self):
        row = self.answered()
        self.play.reply.side_effect = app.ReviewRejected("Rejected")
        with self.assertRaisesRegex(web.Conflict, "Rejected"):
            self.inbox.action("/api/update", dict(row, draft="Updated answer"))
        self.assertEqual(self.inbox.listing()["reviews"], [row])

    def test_edit_generate_and_publish(self):
        with patch("app.generate", return_value="Thanks!"):
            self.row = self.inbox.action("/api/generate", self.row)
        self.assertEqual(self.row["draft"], "Thanks!")
        saved = self.save("Thanks for trying our app! 😊")
        self.assertEqual(web.Inbox(self.cfg, self.db).listing()["reviews"][0], saved)
        self.play.reply.assert_not_called()
        sent = self.inbox.action("/api/send", saved)
        self.play.reply.assert_called_once_with("id", saved["draft"])
        self.assertEqual(sent["state"], "answered")
        self.assertEqual(sent["reply"], saved["draft"])
        with self.assertRaises(web.Conflict):
            self.inbox.action("/api/send", saved)
        self.play.reply.assert_called_once()

    def test_protect_against_automatic_posting(self):
        self.save("Hold for approval")
        app.process(self.db, self.play, self.cfg, True)
        self.play.reply.assert_not_called()

    def test_history_403_still_loads_recent_reviews_for_approval(self):
        self.cfg["reports_uri"] = "gs://bucket/reviews/"
        self.play.reports.side_effect = GoogleAPIError("Cloud Storage GET failed (HTTP 403).")
        self.play.recent.return_value = [Review("new", 5, "Great!", 9000)]
        with patch("sys.stderr"), patch("builtins.print"):
            result = self.inbox.action("/api/sync", {})
        self.assertIn("Synced 1 recent review", result["warning"])
        self.assertIn("HTTP 403", result["warning"])
        self.assertEqual(result["reviews"][0]["id"], "new")
        self.assertEqual(result["reviews"][0]["state"], "manual")
        self.play.reply.assert_not_called()

    def test_stale_tab_and_unsaved_text(self):
        saved = self.save("My edit")
        with self.assertRaises(web.Conflict):
            self.save("Stale edit")
        with self.assertRaises(web.Conflict):
            self.inbox.action("/api/send", dict(saved, draft="A different response"))
        self.play.reply.assert_not_called()

    def test_live_review_changed(self):
        self.play.get.return_value = Review("id", 1, "Now it crashes", 456)
        with self.assertRaises(web.Conflict):
            self.inbox.action("/api/send", self.save("Thank you"))
        self.play.reply.assert_not_called()
        current = self.inbox.listing()["reviews"][0]
        self.assertEqual(current["draft"], "")
        self.assertEqual(current["text"], "Now it crashes")

    def test_invalid_reply(self):
        with self.assertRaises(ValueError):
            self.save("x" * 351)
        with self.assertRaises(web.Conflict):
            self.inbox.action("/api/send", self.save("   "))
        self.play.reply.assert_not_called()

    def test_held_review_manual_edit(self):
        self.db.execute("UPDATE reviews SET state='held'")
        self.row = self.inbox.listing()["reviews"][0]
        self.assertEqual(self.save("Manual reply")["state"], "manual")

    def test_metadata(self):
        review = parse_review({"authorName":"Alex", "reviewId":"id", "comments":[{"userComment":{
            "starRating":4, "lastModified":{"seconds":"0", "nanos":123000000}, "text":"Good app!",
            "reviewerLanguage":"en", "deviceMetadata":{"productName":"Pixel"}, "appVersionName":"4.0"}}]})
        self.save("My draft")
        app.save(self.db, review)
        row = self.inbox.listing()["reviews"][0]
        self.assertEqual((row["author"],row["language"],row["device"],row["version"],row["draft"]),
                         ("Alex","en","Pixel","4.0","My draft"))

    def test_demo_is_local(self):
        db = app.database(":memory:")
        self.addCleanup(db.close)
        demo = web.Inbox(self.cfg, db, demo=True)
        with patch("web.Play") as client:
            row = demo.action("/api/sync",{})["reviews"][0]
            sent = demo.action("/api/send",row)
            self.assertEqual(sent["reply"],row["draft"])
            updated = demo.action("/api/update", dict(sent, draft="Updated sample"))
            self.assertEqual(updated["reply"], "Updated sample")
            client.assert_not_called()

    def test_http_origin_and_static_files(self):
        def request(method,path,origin):
            body = b'{}'
            headers = (f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\nOrigin: {origin}\r\n"
                       "Content-Type: application/json\r\nContent-Length: 2\r\n\r\n")
            sock = Mock()
            sock.makefile.return_value = io.BytesIO(headers.encode()+body)
            with patch.object(web.Handler,"log_message"):
                web.Handler(sock,("127.0.0.1",123),Mock(server_port=8765,inbox=self.inbox))
            return b"".join(c.args[0] for c in sock.sendall.call_args_list)
        origin = "http://127.0.0.1:8765"
        for path in web.FILES:
            self.assertIn(b"200 OK",request("GET",path,origin))
        self.assertIn(b"404 Not Found",request("GET","/config.toml",origin))
        self.assertIn(b"403 Forbidden",request("POST","/api/reviews","https://example.org"))
        raw = request("POST","/api/reviews",origin).split(b"\r\n\r\n")[1]
        self.assertEqual(json.loads(raw)["reviews"][0],self.row)


if __name__ == "__main__":
    unittest.main()
