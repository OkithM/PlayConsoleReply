import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import app
from play import GoogleAPIError, Play, Review, api_error, link_id, parse_report

CFG = dict(package="org.test.app", style="Be brief", llm_url="http://localhost:1235/v1",
           model="local-chat", batch_size=10)
REVIEW = Review("abc", 5, "I like the new layout.", 1000)
ANSWER = "Glad you like the new layout!"
CSV = """Package Name,Star Rating,Review Submit Millis Since Epoch,Review Text,Review Link,Developer Reply Text
org.test.app,5,1000,"I like the new layout.",https://play.google.com/?reviewId=abc,
org.test.app,4,2000,"Good, thanks",https://play.google.com/?reviewId=def,Thanks
org.test.app,3,3000,Missing ID,,
org.other.app,3,4000,Another app,,
org.test.app,3,5000,,,
"""


def response(data):
    return Mock(status_code=200, ok=True, json=lambda: data)


class ApiTests(unittest.TestCase):
    def test_api_permissions_are_reported_separately(self):
        resp = response({"error": {"message": "private details", "errors": [{"reason": "forbidden"}]}})
        resp.status_code = 403
        def failure(host):
            return str(api_error(resp, "GET", "https://" + host, "org.test.app", "bot@example.org", "my-project"))
        history = failure("storage.googleapis.com")
        self.assertIn("download bulk reports", history)
        self.assertIn("HTTP 403, forbidden", history)
        self.assertNotIn("private details", history)
        live = failure("androidpublisher.googleapis.com")
        self.assertIn("Reply to reviews", live)
        self.assertNotIn("bulk reports", live)
        resp.json = lambda: {"error": {"details": [{"reason": "SERVICE_DISABLED"}]}}
        self.assertIn("Enable the Google Play Android Developer API", failure("androidpublisher.googleapis.com"))

    def test_paging_and_reply(self):
        play = Play.__new__(Play)
        play.base = "https://example.test/reviews"
        play.session = Mock()
        item = {"reviewId": "gp:x", "comments": [
            {"userComment": {"text": "ok", "starRating": 3,
                             "lastModified": {"seconds": "4", "nanos": 123000000}}},
            {"developerComment": {"text": "Thanks!"}}]}
        play.session.request.side_effect = [
            response({"tokenPagination": {"nextPageToken": "abc"}}),
            response({"reviews": [item]}),
            response({"result": {"replyText": "Thanks!"}}),
            Mock(status_code=404, ok=False)]
        self.assertEqual(list(play.recent()), [Review("gp:x", 3, "ok", 4123, "Thanks!")])
        self.assertEqual(play.session.request.call_args.kwargs["params"]["token"], "abc")
        self.assertEqual(play.reply("gp:x", "Thanks!"), "Thanks!")
        play.session.request.assert_called_with("POST", play.base + "/gp%3Ax:reply",
                                                json={"replyText": "Thanks!"}, timeout=45)
        self.assertIsNone(play.get("gone"))

    def test_reports(self):
        for enc in ("utf-8-sig", "utf-16", "utf-16-le"):
            rows = list(parse_report(CSV.encode(enc), CFG["package"]))
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[0], REVIEW)
            self.assertEqual(rows[1].reply, "Thanks")
            self.assertFalse(rows[2].id)
        self.assertEqual(link_id("https://x/#ReviewDetailsPlace:p=x&reviewid=gp%3Afoo"), "gp:foo")
        self.assertEqual(link_id("https://x/#ReviewPlace:id=abc"), "abc")
        self.assertEqual(link_id("https://x/?id=org.test.app"), "")

    def test_cloud_pages(self):
        play = Play.__new__(Play)
        play.package = CFG["package"]
        play.request = Mock(side_effect=[
            response({"nextPageToken": "page2"}),
            response({"items": [{"name": "reviews/reviews_org.test.app_202511.csv", "generation": "3"},
                                {"name": "reviews/reviews_org.test.app_xyz.csv", "generation": "5"}]})])
        reports = list(play.reports("gs://pubsite_12/reviews/"))
        self.assertEqual(len(reports), 1)
        self.assertTrue(reports[0][0].endswith("reviews%2Freviews_org.test.app_202511.csv"))
        self.assertEqual(play.request.call_args.kwargs["params"]["pageToken"], "page2")

    def test_llm_response(self):
        requests = Mock()
        row = {"text": "Nice!", "stars": 4}
        with patch.dict(sys.modules, requests=requests):
            for raw, expected in [(json.dumps({"reply": ANSWER}), ANSWER),
                                  ("not json", ""), ('{"reply":3}', ""), ('{"reply":"ok","extra":1}', "")]:
                requests.post.return_value = response({
                    "choices": [{"finish_reason": "stop", "message": {"content": raw}}]})
                self.assertEqual(app.generate(CFG, row), expected)
            payload = requests.post.call_args.kwargs["json"]
            self.assertEqual(requests.post.call_args.args[0], "http://localhost:1235/v1/chat/completions")
            self.assertEqual(payload["model"], CFG["model"])
            self.assertEqual(payload["response_format"]["type"], "json_schema")
            self.assertEqual(payload["response_format"]["json_schema"]["schema"]["required"], ["reply"])
            self.assertEqual(json.loads(payload["messages"][1]["content"]), {"review": "Nice!", "stars": 4})
            self.assertEqual(requests.post.call_args.kwargs["headers"], {})

    def test_full_chat_endpoint(self):
        requests = Mock()
        url = "https://example.org/v1/chat/completions"
        requests.post.return_value = response({"choices": [{"finish_reason": "length"}]})
        with patch.dict(sys.modules, requests=requests), patch.dict("os.environ", LLM_API_KEY="test"):
            app.generate(dict(CFG, llm_url=url), {"text": "Nice!", "stars": 4})
        self.assertEqual(requests.post.call_args.args[0], url)
        self.assertEqual(requests.post.call_args.kwargs["headers"], {"Authorization": "Bearer test"})
        self.assertEqual(requests.post.call_args.kwargs["json"]["response_format"], {"type": "json_object"})


@patch("builtins.print")
class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.db = app.database(":memory:")
        self.addCleanup(self.db.close)
        self.play = Mock()
        self.play.recent.return_value = [REVIEW]
        self.play.get.return_value = REVIEW
        self.play.reply.return_value = ANSWER
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        gen = patch("app.generate", return_value=ANSWER)
        self.generate = gen.start()
        self.addCleanup(gen.stop)

    def cycle(self, auto=True):
        app.sync(self.db, self.play, CFG, self.folder)
        app.process(self.db, self.play, CFG, auto)

    def states(self):
        return dict(self.db.execute("SELECT id,state FROM reviews"))

    def test_preview_send_once_and_stale_sync(self, _):
        self.cycle(False)
        self.play.reply.assert_not_called()
        self.cycle()
        self.cycle()
        self.generate.assert_called_once()
        self.play.reply.assert_called_once_with("abc", ANSWER)
        self.assertEqual(self.states(), {"abc": "answered"})

    def test_manual_reply_after_preview(self, _):
        self.cycle(False)
        self.play.get.return_value = Review("abc", 5, REVIEW.text, 1000, "Manual response")
        self.cycle()
        self.play.reply.assert_not_called()
        self.assertEqual(self.states()["abc"], "answered")

    def test_review_edited_after_preview(self, _):
        self.cycle(False)
        changed = Review("abc", 1, "Now it crashes", 2000)
        self.play.get.return_value = changed
        self.cycle()
        self.play.reply.assert_not_called()
        self.play.recent.return_value = [changed]
        self.generate.return_value = "Sorry about the crash."
        self.cycle()
        self.play.reply.assert_called_once_with("abc", "Sorry about the crash.")

    def test_lost_response(self, _):
        self.play.reply.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.cycle()
        self.play.get.return_value = Review("abc", 5, REVIEW.text, 1000, ANSWER)
        self.cycle()
        self.play.reply.assert_called_once()
        self.assertEqual(self.states()["abc"], "answered")

    def test_history_without_recent(self, _):
        self.play.recent.return_value = []
        (self.folder / "reviews.csv").write_bytes(CSV.encode("utf-16"))
        self.cycle()
        self.cycle()
        self.assertCountEqual(self.states().values(), ["answered", "answered", "archive"])
        self.play.reply.assert_called_once_with("abc", ANSWER)

    def test_held_and_unavailable(self, _):
        self.play.recent.return_value = [Review(str(i), 2, "Problems", 1000) for i in range(4)]
        self.generate.side_effect = ["", "x"*351, "Email me at user@example.com", "Sorry to hear it."]
        self.play.get.return_value = None
        self.cycle()
        self.cycle()
        self.assertCountEqual(self.states().values(), ["held"]*3 + ["unavailable"])
        self.play.reply.assert_not_called()

    def test_batch_limit(self, _):
        self.play.recent.return_value = [Review(str(i), 4, "Nice", i) for i in range(12)]
        self.play.get.side_effect = lambda rid: self.play.recent.return_value[int(rid)]
        self.cycle()
        self.assertEqual(self.play.reply.call_count, 10)
        self.cycle()
        self.assertEqual(self.play.reply.call_count, 12)
        self.assertEqual(self.play.reply.call_args_list, [call(str(i), ANSWER) for i in reversed(range(12))])

    def test_invalid_review_does_not_block_backlog(self, _):
        self.play.recent.return_value = [Review("bad", 3, "Old ID", 1100), REVIEW]
        self.play.get.side_effect = [app.ReviewRejected("Invalid ID"), REVIEW]
        self.cycle()
        self.assertEqual(self.states(), {"bad": "held", "abc": "answered"})
        self.play.reply.assert_called_once_with("abc", ANSWER)

    def test_import_updated_reports_only(self, _):
        cfg = dict(CFG, reports_uri="gs://pubsite_12")
        self.play.reports.return_value = [("url", "1")]
        self.play.download.return_value = CSV.encode()
        app.sync(self.db, self.play, cfg, self.folder)
        app.sync(self.db, self.play, cfg, self.folder)
        self.play.download.assert_called_once_with("url", "1")
        self.play.reports.return_value = [("url", "2")]
        app.sync(self.db, self.play, cfg, self.folder)
        self.assertEqual(self.play.download.call_count, 2)
        self.assertEqual(len(self.states()), 3)

    def test_both_services_denied(self, _):
        self.play.reports.side_effect = GoogleAPIError("Reports denied")
        self.play.recent.side_effect = GoogleAPIError("Reviews denied")
        with patch("sys.stderr"), self.assertRaisesRegex(GoogleAPIError, "Reviews denied Reports denied"):
            app.sync(self.db, self.play, dict(CFG, reports_uri="gs://bucket"), self.folder)
        self.play.reply.assert_not_called()

    def test_changed_model_invalidates_preview(self, _):
        self.cycle(False)
        self.generate.return_value = "New draft"
        app.process(self.db, self.play, dict(CFG, model="another"), True)
        self.play.reply.assert_called_once_with("abc", "New draft")


if __name__ == "__main__":
    unittest.main()
