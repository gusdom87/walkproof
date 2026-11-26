import unittest

from ember import export


def reserve(cid, purpose, text):
    return {
        "event": "reserve",
        "id": cid,
        "ts": "t",
        "purpose": purpose,
        "worst_case_usd": 0.01,
        "request": {
            "model": "muse-ember-1.0",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": text},
                        {
                            "type": "input_image",
                            "image_url": "<image/jpeg 9 bytes sha256:ab>",
                        },
                    ],
                }
            ],
        },
    }


def done(cid, out, cost):
    return {
        "event": "done",
        "id": cid,
        "status": 200,
        "cost_usd": cost,
        "output_text": out,
        "usage": {"input_tokens": 100, "output_tokens": 20},
    }


LEDGER = [
    {
        "event": "external",
        "id": "external",
        "ts": "t",
        "cost_usd": 0.01,
        "note": "earlier tests",
    },
    reserve("a", "transcribe:a_000.mp3", "Transcribe."),
    done(
        "a",
        "The lockbox code is 4821. Call me at 815-555-0134 or gus@example.com. 12 Oak Street.",
        0.0002,
    ),
    reserve(
        "b", "rules:Lockport", "Sec. 151.29 fee $50 Ord. 20-010 passed 2020 code 1640"
    ),
    done("b", "{}", 0.001),
    reserve("c", "survey:0", "t=12.0 frames"),  # never finished: counted at worst case
]


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.trace, self.flags = export.build(LEDGER, redactions=["12 Oak Street"])

    def test_every_call_keeps_prompt_model_usage_and_cost(self):
        calls = {c["id"]: c for c in self.trace["calls"]}
        self.assertEqual(set(calls), {"a", "b", "c"})
        self.assertEqual(calls["a"]["model"], "muse-ember-1.0")
        self.assertEqual(
            calls["a"]["request"]["input"][0]["content"][0]["text"], "Transcribe."
        )
        self.assertEqual(calls["a"]["usage"]["output_tokens"], 20)
        self.assertFalse(calls["c"]["finished"])
        self.assertEqual(calls["c"]["cost_usd"], 0.01)

    def test_totals_include_external_and_unfinished_calls(self):
        s = self.trace["summary"]
        self.assertEqual(s["calls"], 3)
        self.assertAlmostEqual(s["total_cost_usd"], 0.01 + 0.0002 + 0.001 + 0.01)
        self.assertAlmostEqual(s["external_cost_usd"], 0.01)

    def test_redaction_list_is_applied(self):
        out = {c["id"]: c for c in self.trace["calls"]}["a"]["output_text"]
        self.assertNotIn("12 Oak Street", out)
        self.assertIn("[redacted]", out)

    def test_codes_phones_and_emails_are_flagged_but_law_text_is_not(self):
        kinds = {(f["kind"], f["match"]) for f in self.flags}
        self.assertIn(("number", "4821"), kinds)
        self.assertIn(("phone", "815-555-0134"), kinds)
        self.assertIn(("email", "gus@example.com"), kinds)
        self.assertFalse([f for f in self.flags if f["call"] == "b"])
