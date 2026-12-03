import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import ClassVar
from unittest import mock

from ember import client

USAGE = {
    "input_tokens": 1000,
    "output_tokens": 200,
    "input_tokens_details": {"cached_tokens": 0},
}


class Fake(BaseHTTPRequestHandler):
    """Meta stand-in: /v1/responses/input_tokens counts, /v1/responses answers."""

    status = 200
    count = 1000
    count_status = 200
    usage: ClassVar[dict] = dict(USAGE)
    seen: ClassVar[list] = []  # inference requests
    queue: ClassVar[list] = []  # (status, retry_after) per inference request, then status
    count_queue: ClassVar[list] = []  # statuses for count requests, then count_status
    counts: ClassVar[list] = []  # count requests

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/input_tokens"):
            Fake.counts.append(body)
            if Fake.count_queue:
                return self._send(Fake.count_queue.pop(0), {"error": "busy"})
            return self._send(
                Fake.count_status,
                {"object": "response.input_tokens", "input_tokens": Fake.count},
            )
        Fake.seen.append((dict(self.headers), body))
        if Fake.queue:
            status, retry_after = Fake.queue.pop(0)
            if status != 200:
                return self._send(status, {"error": "busy"}, retry_after)
        elif Fake.status != 200:
            return self._send(Fake.status, {"error": "nope"})
        out = {
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "hello"}],
                }
            ]
        }
        if Fake.usage is not None:
            out["usage"] = Fake.usage
        self._send(200, out)

    def _send(self, status, obj, retry_after=None):
        data = json.dumps(obj).encode()
        self.send_response(status)
        if retry_after is not None:
            self.send_header("Retry-After", str(retry_after))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


TEXT = [{"type": "input_text", "text": "hi"}]


class ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        client.LEDGER = Path(self.tmp.name) / "ledger.jsonl"
        client.URL = f"http://127.0.0.1:{self.server.server_port}/v1/responses"
        os.environ["MODEL_API_KEY"] = "test-secret-key"
        os.environ["EMBER_CAP_USD"] = "8.00"
        Fake.status, Fake.count, Fake.count_status, Fake.seen, Fake.counts = (
            200,
            1000,
            200,
            [],
            [],
        )
        Fake.usage = dict(USAGE)
        Fake.queue, Fake.count_queue = [], []
        self.sleeps = []
        client._sleep = self.sleeps.append

    def tearDown(self):
        self.tmp.cleanup()

    def entries(self):
        return [json.loads(x) for x in client.LEDGER.read_text().splitlines()]

    def external(self, usd):
        client._append({"event": "external", "id": "external", "cost_usd": usd})

    def test_call_counts_first_then_sends_low_effort_with_output_cap(self):
        text, _ = client.call(TEXT, purpose="t", max_output_tokens=500)
        self.assertEqual(text, "hello")
        self.assertEqual(Fake.counts[0]["input"][0]["content"], TEXT)
        self.assertNotIn("max_output_tokens", Fake.counts[0])
        body = Fake.seen[0][1]
        self.assertEqual(body["model"], "muse-ember-1.0")
        self.assertEqual(body["reasoning"], {"effort": "low"})
        self.assertEqual(body["max_output_tokens"], 500)
        reserve, done = self.entries()
        self.assertEqual(reserve["counted_input_tokens"], 1000)
        self.assertAlmostEqual(reserve["worst_case_usd"], client.worst_case(1000, 500))
        self.assertAlmostEqual(done["cost_usd"], 1000 * 0.10e-6 + 200 * 0.50e-6)

    def test_count_includes_tools_history_and_format(self):
        extra = {
            "tools": [{"type": "function", "name": "f"}],
            "previous_response_id": "r1",
            "text": {"format": {"type": "json_schema"}},
        }
        client.respond(
            [{"type": "function_call_output", "call_id": "c", "output": "ok"}],
            purpose="t",
            extra=extra,
        )
        for k, v in extra.items():
            self.assertEqual(Fake.counts[0][k], v)

    def test_reviewers_overshoot_case_is_refused(self):
        # $7.9993 spent; one image; Meta counts 3,000 input; output cap 1,000.
        self.external(7.9993)
        Fake.count = 3000
        img = Path(self.tmp.name) / "a.jpg"
        img.write_bytes(b"\xff\xd8jpg")
        with self.assertRaises(client.BudgetError):
            client.call([client.image_part(img)], purpose="t", max_output_tokens=1000)
        self.assertEqual(Fake.seen, [])
        self.assertLessEqual(client.spent(), 8.00)

    def test_worst_case_covers_the_count_and_the_output_cap(self):
        self.assertGreater(client.worst_case(3000, 1000), 3000 * 0.10e-6 + 1000 * 0.50e-6)
        self.assertAlmostEqual(
            client.worst_case(250_000, 10),
            (int(250_000 * 1.10) + 50) * 0.30e-6 + 10 * 1.50e-6,
        )
        self.assertAlmostEqual(
            client.worst_case(190_000, 0), (int(190_000 * 1.10) + 50) * 0.30e-6
        )  # padding crosses the tier

    def test_count_failure_refuses_the_call(self):
        Fake.count_status = 500
        with self.assertRaises(client.BudgetError):
            client.call(TEXT, purpose="t")
        self.assertEqual(Fake.seen, [])

    def test_over_long_context_is_refused(self):
        Fake.count = 250_000
        with self.assertRaises(client.BudgetError):
            client.call(TEXT, purpose="t")
        self.assertEqual(Fake.seen, [])

    def test_missing_usage_keeps_the_reservation(self):
        Fake.usage = None
        client.call(TEXT, purpose="t", max_output_tokens=1000)
        reserve, done = self.entries()
        self.assertEqual(done["cost_usd"], reserve["worst_case_usd"])

    def test_cached_and_long_context_pricing(self):
        self.assertAlmostEqual(
            client.cost(
                {
                    "input_tokens": 1000,
                    "output_tokens": 0,
                    "input_tokens_details": {"cached_tokens": 600},
                }
            ),
            400 * 0.10e-6 + 600 * 0.004e-6,
        )
        self.assertAlmostEqual(
            client.cost({"input_tokens": 250_000, "output_tokens": 10}),
            250_000 * 0.30e-6 + 10 * 1.50e-6,
        )

    def test_unfinished_reservation_counts_at_worst_case(self):
        client._append({"event": "reserve", "id": "x", "worst_case_usd": 7.9999})
        with self.assertRaises(client.BudgetError):
            client.call(TEXT, purpose="t")
        self.assertEqual(Fake.seen, [])

    def test_4xx_costs_nothing_5xx_counts_worst_case(self):
        Fake.status = 401
        with self.assertRaises(RuntimeError):
            client.call(TEXT, purpose="t", max_output_tokens=1000)
        self.assertEqual(client.spent(), 0)
        Fake.status = 502
        with self.assertRaises(client.EmberError) as e:
            client.call(TEXT, purpose="t", max_output_tokens=1000)
        self.assertEqual(e.exception.status, 502)
        self.assertEqual(len(Fake.seen), 1 + 3)  # the 401 once; the 502 tried three times
        self.assertAlmostEqual(client.spent(), 3 * client.worst_case(1000, 1000))  # each unknown try at worst case
        self.assertEqual(self.sleeps, [2.0, 4.0])

    def test_trace_hides_media_bytes_and_never_holds_the_key(self):
        img = Path(self.tmp.name) / "a.jpg"
        img.write_bytes(b"\xff\xd8fakejpeg")
        audio = base64.b64encode(b"ID3fakeaudio" * 50).decode()
        client.call(
            [
                client.image_part(img),
                {
                    "type": "input_audio",
                    "input_audio": {"data": audio, "format": "mp3"},
                },
            ],
            purpose="t",
        )
        raw = client.LEDGER.read_text()
        self.assertNotIn("test-secret-key", raw)
        self.assertNotIn(base64.b64encode(b"\xff\xd8fakejpeg").decode(), raw)
        self.assertNotIn(audio, raw)
        self.assertIn("image/jpeg 10 bytes sha256:", raw)
        self.assertIn("mp3 600 bytes sha256:", raw)
        self.assertEqual(Fake.seen[0][0]["Authorization"], "Bearer test-secret-key")

    def test_cap_can_be_lowered_but_not_raised(self):
        os.environ["EMBER_CAP_USD"] = "20"
        self.assertEqual(client.cap_usd(), 8.00)
        os.environ["EMBER_CAP_USD"] = "2.5"
        self.assertEqual(client.cap_usd(), 2.5)
        for bad in ("nan", "inf", "-1", "lots"):
            os.environ["EMBER_CAP_USD"] = bad
            with self.assertRaises(client.BudgetError):
                client.cap_usd()

    def test_real_endpoint_refuses_any_other_ledger(self):
        client.URL = client.REAL_URL
        with (
            mock.patch.object(client, "_post", side_effect=AssertionError("no request may be sent")),
            self.assertRaisesRegex(client.BudgetError, "one ledger"),
        ):
            client.call(TEXT, purpose="t")

    def test_external_entries_must_be_real_positive_amounts_with_a_note(self):
        for bad in ("-1", "0", "nan", "inf", "11", "lots"):
            with self.assertRaises(client.BudgetError, msg=bad):
                client.add_external(bad, "offline test")
        with self.assertRaises(client.BudgetError):
            client.add_external("0.01", "  ")
        self.assertFalse(client.LEDGER.exists())
        client.add_external("0.01", "earlier tests")
        self.assertAlmostEqual(client.spent(), 0.01)

    def test_cli_rejects_a_negative_external_amount(self):
        env = {
            **os.environ,
            "EMBER_URL": client.URL,
            "EMBER_LEDGER": str(client.LEDGER),
        }
        run = subprocess.run(
            [sys.executable, "-m", "ember", "external", "-1", "offline test"],
            cwd=Path(__file__).resolve().parent.parent,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("more than 0", run.stderr)
        self.assertFalse(client.LEDGER.exists())

    def test_a_tampered_ledger_stops_spending(self):
        client._append({"event": "external", "id": "external", "cost_usd": -5.0})
        with self.assertRaises(client.BudgetError):
            client.spent()
        with self.assertRaises(client.BudgetError):
            client.call(TEXT, purpose="t")
        self.assertEqual(Fake.seen, [])

    def real_mode(self):
        """Point the client at Meta's real URL with the test ledger as the one ledger; no request may leave."""
        client.URL = client.REAL_URL
        return mock.patch.object(client, "DEFAULT_LEDGER", client.LEDGER)

    def test_live_call_refused_without_a_ledger(self):
        with (
            self.real_mode(),
            mock.patch.object(client, "_post", side_effect=AssertionError("sent")),
            self.assertRaisesRegex(client.BudgetError, "no reconciliation"),
        ):
            client.call(TEXT, purpose="t")
        self.assertFalse(client.LEDGER.exists())

    def test_live_call_refused_when_reconciliation_is_stale(self):
        client._append(
            {
                "event": "reconcile",
                "id": "reconcile",
                "epoch": 0,
                "meta_usd": 0,
                "ledger_usd": 0,
            }
        )
        with (
            self.real_mode(),
            mock.patch.object(client, "_post", side_effect=AssertionError("sent")),
            self.assertRaisesRegex(client.BudgetError, "reconcile again"),
        ):
            client.call(TEXT, purpose="t")

    def test_live_call_allowed_after_a_fresh_reconciliation(self):
        client.add_reconcile("0", "Meta usage page shows no spend yet")
        answers = [
            (200, {"input_tokens": 10}, None, None),
            (200, {"output": [], "usage": {"input_tokens": 10, "output_tokens": 5}}, None, None),
        ]
        with (
            self.real_mode(),
            mock.patch.object(client, "_post", side_effect=answers) as post,
        ):
            client.call(TEXT, purpose="t")
        self.assertEqual(post.call_count, 2)

    def test_reconcile_requires_the_ledger_to_cover_meta(self):
        client.add_external("0.01", "earlier tests")
        with self.assertRaises(client.BudgetError):
            client.add_reconcile("0.02", "Meta shows more than the ledger")
        for bad in ("-1", "nan", "11"):
            with self.assertRaises(client.BudgetError):
                client.add_reconcile(bad, "x")
        with self.assertRaises(client.BudgetError):
            client.add_reconcile("0.005", " ")
        self.assertAlmostEqual(client.add_reconcile("0.005", "Meta usage page"), 0.01)
        self.assertAlmostEqual(client.spent(), 0.01)  # a reconciliation adds no cost

    def test_transient_failure_is_retried_then_succeeds(self):
        Fake.queue = [(503, None), (200, None)]
        text, _ = client.call(TEXT, purpose="t", max_output_tokens=1000)
        self.assertEqual(text, "hello")
        attempts = [e for e in self.entries() if e["event"] == "reserve"]
        self.assertEqual([e["attempt"] for e in attempts], [1, 2])
        done = [e for e in self.entries() if e["event"] == "done"]
        self.assertEqual(done[0]["cost_usd"], attempts[0]["worst_case_usd"])  # the failed try counts at worst case
        self.assertAlmostEqual(done[1]["cost_usd"], 1000 * 0.10e-6 + 200 * 0.50e-6)
        self.assertEqual(self.sleeps, [2.0])

    def test_rate_limit_honours_retry_after(self):
        Fake.queue = [(429, 7), (200, None)]
        client.call(TEXT, purpose="t")
        self.assertEqual(self.sleeps, [7.0])
        self.assertEqual(self.entries()[1]["cost_usd"], 0.0)  # a 429 did no work

    def test_client_errors_are_not_retried(self):
        Fake.queue = [(400, None)]
        with self.assertRaises(client.EmberError) as e:
            client.call(TEXT, purpose="t")
        self.assertEqual(e.exception.status, 400)
        self.assertEqual((len(Fake.seen), self.sleeps), (1, []))

    def test_a_retry_that_would_pass_the_cap_is_refused(self):
        os.environ["EMBER_CAP_USD"] = str(client.worst_case(1000, 2000) * 1.5)  # room for one try, not two
        Fake.queue = [(503, None)]
        with self.assertRaises(client.BudgetError):
            client.call(TEXT, purpose="t")
        self.assertEqual(len(Fake.seen), 1)
        self.assertLessEqual(client.spent(), client.cap_usd())

    def test_token_count_retries_transient_failures(self):
        Fake.count_queue = [500, 429]
        client.call(TEXT, purpose="t")
        self.assertEqual((len(Fake.counts), len(Fake.seen)), (3, 1))

    def test_replay_answers_only_recorded_requests_without_key_or_network(self):
        rec = Path(self.tmp.name) / "rec.jsonl"
        first, second = TEXT, [{"type": "input_text", "text": "second question"}]
        os.environ["EMBER_RECORD"] = str(rec)
        try:
            Fake.usage = {"input_tokens": 1, "output_tokens": 1}
            _, live_first = client.call(first, purpose="t")
            Fake.usage = {"input_tokens": 2, "output_tokens": 2}
            _, live_second = client.call(second, purpose="t")
        finally:
            del os.environ["EMBER_RECORD"]
        del os.environ["MODEL_API_KEY"]
        os.environ["EMBER_REPLAY"] = str(rec)
        try:
            with mock.patch.object(client, "_post", side_effect=AssertionError("network")):
                self.assertEqual(client.call(second, purpose="t")[1], live_second)  # matched by request, not order
                self.assertEqual(client.call(first, purpose="t")[1], live_first)
                with self.assertRaisesRegex(client.EmberError, "no recorded answer"):
                    client.call([{"type": "input_text", "text": "never asked"}], purpose="t")
        finally:
            del os.environ["EMBER_REPLAY"]
            client._replays.clear()

    def test_no_key_no_call(self):
        del os.environ["MODEL_API_KEY"]
        with self.assertRaises(client.BudgetError):
            client.call(TEXT, purpose="t")
        self.assertEqual((Fake.seen, Fake.counts), ([], []))


if __name__ == "__main__":
    unittest.main()
