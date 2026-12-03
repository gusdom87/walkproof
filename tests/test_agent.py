import json
import unittest

from launch.agent import Session, run

SURVEY = [
    {"t": 2.0, "room": "Bedroom 1", "kind": "bedroom", "label": "bedroom"},
    {"t": 2.0, "room": "Bedroom 1", "kind": "bed", "label": "queen bed"},
    {
        "t": 4.0,
        "room": "Bedroom 1",
        "kind": "smoke_detector",
        "label": "ceiling smoke alarm",
    },
    {"t": 6.0, "room": "Bedroom 1", "kind": "exit", "label": "egress window"},
    {"t": 8.0, "room": "Bathroom", "kind": "bathroom", "label": "full bath"},
    {"t": 10.0, "room": "Kitchen", "kind": "kitchen", "label": "kitchen"},
    {
        "t": 12.0,
        "room": "Kitchen",
        "kind": "extinguisher",
        "label": "fire extinguisher under sink",
    },
]
FRAMES = [0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0]
RULES = [
    {
        "id": "R1",
        "topic": "smoke",
        "requirement": "Smoke alarm in every sleeping room",
        "quote": "...",
    },
    {
        "id": "R2",
        "topic": "co",
        "requirement": "CO alarm within 15 feet of sleeping rooms",
        "quote": "...",
    },
]


def session():
    return Session(SURVEY, RULES, FRAMES)


def fc(name, i, **args):
    return {
        "type": "function_call",
        "name": name,
        "call_id": f"c{i}",
        "arguments": json.dumps(args),
    }


class FakeEmber:
    """Plays back scripted tool calls, one list per turn, and records what it was sent."""

    def __init__(self, turns):
        self.turns, self.sent = list(turns), []

    def __call__(self, items, **kw):
        self.sent.append((items, kw))
        out = self.turns.pop(0) if self.turns else []
        return {
            "id": f"resp{len(self.sent)}",
            "output": out,
            "usage": {"input_tokens": 100, "output_tokens": 50},
        }


GOOD = [
    [fc("find_rules", 1, topic="smoke")],
    [
        fc(
            "add_item",
            2,
            doc="permit",
            section="Smoke alarms",
            text="Smoke alarm on the bedroom ceiling.",
            frames=[4.0],
            rule_id="R1",
            status="met",
        ),
        fc(
            "add_item",
            3,
            doc="permit",
            section="CO alarms",
            text="No CO alarm seen near the bedroom.",
            frames=[],
            rule_id="R2",
            status="not_seen",
        ),
        fc(
            "add_item",
            4,
            doc="escape",
            section="Bedroom 1",
            text="Egress window.",
            frames=[6.0],
        ),
        fc(
            "add_item",
            5,
            doc="listing",
            section="Bedroom 1",
            text="Queen bed.",
            frames=[2.0],
        ),
        fc("clean_quote", 6, bedrooms=1, beds=1, bathrooms=1, kitchens=1),
    ],
    [fc("finish", 7)],
]


class AgentTest(unittest.TestCase):
    def test_happy_path_fills_every_document(self):
        s = run(session(), respond=FakeEmber(GOOD))
        self.assertTrue(s.done)
        self.assertEqual(s.refusals, 0)
        self.assertEqual([len(s.docs[d]) for d in ("permit", "escape", "listing")], [2, 1, 1])
        self.assertEqual(s.quote["minutes"], 30 + 20 + 25 + 25 + 5)

    def test_claims_without_evidence_are_refused(self):
        s = session()
        self.assertFalse(s.add_item("listing", "Kitchen", "Dishwasher.", [])["ok"])  # no frame
        self.assertFalse(s.add_item("listing", "Kitchen", "Dishwasher.", [99.0])["ok"])  # no such frame
        self.assertFalse(s.add_item("listing", "Kitchen", "Dishwasher.", [14.0])["ok"])  # frame, nothing observed
        self.assertTrue(s.add_item("listing", "Kitchen", "Extinguisher under the sink.", [12.2])["ok"])  # within slack
        self.assertEqual(s.docs["listing"][0]["frames"], [12.0])

    def test_permit_lines_need_a_real_rule_and_status(self):
        s = session()
        self.assertFalse(s.add_item("permit", "X", "Licence posted.", [4.0], rule_id="R9", status="met")["ok"])
        self.assertFalse(s.add_item("permit", "X", "Smoke alarm.", [4.0], rule_id="R1", status="maybe")["ok"])
        self.assertFalse(s.add_item("permit", "X", "Smoke alarm.", [], rule_id="R1", status="met")["ok"])
        self.assertTrue(s.add_item("permit", "X", "CO alarm not seen.", [], rule_id="R2", status="not_seen")["ok"])
        paperwork = s.add_item(
            "permit",
            "Y",
            "Register with the city.",
            [],
            rule_id="R1",
            status="paperwork",
        )
        self.assertTrue(paperwork["ok"])
        self.assertEqual(s.docs["permit"][-1]["frames"], [])

    def test_clean_quote_counts_must_match_observations(self):
        s = session()
        r = s.clean_quote(bedrooms=2, beds=1, bathrooms=1, kitchens=1)
        self.assertFalse(r["ok"])
        self.assertIn('"observed": 1', r["error"])
        self.assertIsNone(s.quote)

    def test_clean_quote_counts_each_physical_bed_once(self):
        # The same bed seen in three frames is one bed, not three; more beds than sightings is refused.
        s = session()
        s.obs += [
            {"t": 4.0, "room": "Bedroom 1", "kind": "bed", "label": "made bed with pillows"},
            {"t": 6.0, "room": "Bedroom 1", "kind": "bed", "label": "bed partly visible"},
        ]
        ok = s.clean_quote(bedrooms=1, beds=1, bathrooms=1, kitchens=1)
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(s.quote["counts"]["bed"], 1)
        refused = session().clean_quote(bedrooms=1, beds=5, bathrooms=1, kitchens=1)
        self.assertFalse(refused["ok"])
        self.assertIn("allowed", refused["error"])

    def test_finish_refused_until_complete(self):
        s = session()
        self.assertFalse(s.finish()["ok"])
        self.assertFalse(s.done)

    def test_refusal_goes_back_to_ember(self):
        fake = FakeEmber(
            [
                [
                    fc(
                        "add_item",
                        1,
                        doc="listing",
                        section="K",
                        text="Dishwasher.",
                        frames=[],
                    )
                ]
            ]
        )
        s = run(session(), respond=fake)
        items, kw = fake.sent[1]
        self.assertEqual(items[0]["call_id"], "c1")
        self.assertFalse(json.loads(items[0]["output"])["ok"])
        self.assertEqual(kw["extra"]["previous_response_id"], "resp1")
        self.assertFalse(s.done)

    def test_loop_stops_at_max_steps(self):
        fake = FakeEmber([[fc("find_rules", i, topic="smoke")] for i in range(50)])
        run(session(), respond=fake, max_steps=5)
        self.assertEqual(len(fake.sent), 6)

    def test_bad_tool_and_bad_json_are_refused(self):
        fake = FakeEmber(
            [
                [
                    fc("delete_everything", 1),
                    {
                        "type": "function_call",
                        "name": "add_item",
                        "call_id": "c2",
                        "arguments": "{oops",
                    },
                ]
            ]
        )
        s = run(session(), respond=fake)
        self.assertEqual(s.refusals, 2)


class DescribeCall(unittest.TestCase):
    def test_one_readable_line(self):
        from launch.agent import describe_call

        line = describe_call(
            "add_item",
            {"doc": "permit", "section": "Smoke", "text": "x" * 100, "frames": [4.0], "rule_id": "R1", "status": "met"},
            {"ok": False, "error": "nothing seen"},
        )
        self.assertTrue(line.startswith("add_item(doc='permit', section='Smoke', status='met', rule_id='R1'"))
        self.assertIn("text='" + "x" * 67 + "...'", line)
        self.assertTrue(line.endswith("-> REFUSED: nothing seen"))
        self.assertEqual(
            describe_call("find_rules", {"topic": "smoke"}, {"rules": [1, 2]}), "find_rules(topic='smoke') -> 2 found"
        )


class EvidenceRelevance(unittest.TestCase):
    """A claim must cite a frame showing the thing it claims, not just any frame where something was seen."""

    def setUp(self):
        survey = [
            {"t": 3.0, "room": "Kitchen", "kind": "appliance", "label": "refrigerator"},
            {"t": 6.0, "room": "Hall", "kind": "smoke_detector", "label": "ceiling smoke alarm"},
            {"t": 9.0, "room": "Hall", "kind": "co_detector", "label": "CO alarm"},
            {"t": 12.0, "room": "Bedroom", "kind": "bed", "label": "queen bed"},
            {"t": 15.0, "room": "Bedroom", "kind": "exit", "label": "egress window"},
        ]
        rules = [
            {
                "id": "S",
                "topic": "smoke",
                "requirement": "Smoke alarm within 15 feet of sleeping rooms",
                "quote": "q",
                "source": "x",
                "section": "1",
            },
            {
                "id": "C",
                "topic": "carbon monoxide",
                "requirement": "CO alarm; may be combined with smoke detectors",
                "quote": "q",
                "source": "x",
                "section": "2",
            },
            {
                "id": "T",
                "topic": "hotel tax",
                "requirement": "File monthly tax returns",
                "quote": "q",
                "source": "x",
                "section": "3",
            },
        ]
        self.s = Session(survey, rules, [3.0, 6.0, 9.0, 12.0, 15.0])

    def test_unrelated_frame_cannot_prove_a_smoke_alarm(self):
        r = self.s.add_item("permit", "Smoke", "Smoke alarms installed and working.", [3.0], rule_id="S", status="met")
        self.assertFalse(r["ok"])
        self.assertIn("show no ['smoke_detector']", r["error"])
        self.assertTrue(
            self.s.add_item("permit", "Smoke", "Smoke alarm in the hall.", [6.0], rule_id="S", status="met")["ok"]
        )

    def test_co_rule_needs_a_co_alarm_not_a_smoke_alarm(self):
        self.assertFalse(self.s.add_item("permit", "CO", "CO alarm present.", [6.0], rule_id="C", status="met")["ok"])
        self.assertTrue(
            self.s.add_item("permit", "CO", "CO alarm in the hall.", [9.0], rule_id="C", status="met")["ok"]
        )

    def test_paperwork_rule_can_never_be_met_by_a_frame(self):
        r = self.s.add_item("permit", "Tax", "Tax returns filed.", [6.0], rule_id="T", status="met")
        self.assertFalse(r["ok"])
        self.assertIn("not something a walk can show", r["error"])
        self.assertTrue(
            self.s.add_item("permit", "Tax", "File monthly returns.", [], rule_id="T", status="paperwork")["ok"]
        )

    def test_owner_duty_rules_are_never_met_by_a_frame_of_an_alarm(self):
        self.s.rules["D"] = {
            "id": "D",
            "source": "x",
            "topic": "Smoke alarms - owner responsibility",
            "section": "s",
            "requirement": "The owner must supply and install all required smoke detectors.",
            "quote": "q",
        }
        r = self.s.add_item("permit", "Smoke", "Owner installs detectors.", [6.0], rule_id="D", status="met")
        self.assertFalse(r["ok"])
        self.assertIn("not something a walk can show", r["error"])

    def test_escape_lines_need_an_exit_or_safety_item(self):
        self.assertFalse(self.s.add_item("escape", "Bedroom", "Bed by the door.", [12.0])["ok"])
        self.assertTrue(self.s.add_item("escape", "Bedroom", "Egress window.", [15.0])["ok"])
