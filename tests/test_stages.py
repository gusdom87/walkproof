import json
import tempfile
import unittest
from pathlib import Path

from launch import stages


def reply(obj):
    return {
        "id": "r",
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": json.dumps(obj)}],
            }
        ],
        "usage": {"input_tokens": 10, "output_tokens": 10},
    }


class Recorder:
    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []

    def __call__(self, items, **kw):
        self.sent.append((items, kw))
        return self.replies.pop(0)


class StagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "frames").mkdir()
        (d / "audio").mkdir()
        for i in range(12):
            (d / "frames" / f"f_{i:05d}.jpg").write_bytes(b"\xff\xd8jpg")
        (d / "audio" / "a_000.mp3").write_bytes(b"mp3")
        (d / "audio" / "a_001.mp3").write_bytes(b"mp3")
        self.dir = d
        self.manifest = {
            "duration": 90.0,
            "frames": [{"file": f"frames/f_{i:05d}.jpg", "t": i * 2.0} for i in range(12)],
            "audio": [
                {"file": "audio/a_000.mp3", "start": 0.0},
                {"file": "audio/a_001.mp3", "start": 60.0},
            ],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_transcript_times_are_offset_by_chunk_and_bad_lines_dropped(self):
        ember = Recorder(
            reply(
                {
                    "lines": [
                        {"t": 3, "text": "This is the bedroom."},
                        {"t": 500, "text": "bogus"},
                    ]
                }
            ),
            reply({"lines": [{"t": 1.5, "text": "Kitchen."}, {"t": 2, "text": "  "}]}),
        )
        lines = stages.transcribe(self.dir, self.manifest, respond=ember)
        self.assertEqual(
            lines,
            [
                {"t": 3.0, "text": "This is the bedroom."},
                {"t": 61.5, "text": "Kitchen."},
            ],
        )
        kw = ember.sent[0][1]
        self.assertEqual(kw["extra"]["text"]["format"]["type"], "json_schema")
        self.assertEqual(ember.sent[0][0][0]["content"][1]["type"], "input_audio")

    def test_survey_keeps_only_observations_on_frames_it_was_shown(self):
        ember = Recorder(
            reply(
                {
                    "observations": [
                        {
                            "t": 4.1,
                            "room": "Bedroom",
                            "kind": "bed",
                            "label": "queen bed",
                        },
                        {
                            "t": 40.0,
                            "room": "Bedroom",
                            "kind": "bed",
                            "label": "frame not in batch",
                        },
                        {"t": 6, "room": " ", "kind": "exit", "label": "door"},
                    ]
                }
            ),
            reply(
                {
                    "observations": [
                        {
                            "t": 22.0,
                            "room": "Kitchen",
                            "kind": "extinguisher",
                            "label": "extinguisher",
                        }
                    ]
                }
            ),
        )
        obs, dropped = stages.survey(self.dir, self.manifest, [{"t": 3.0, "text": "bedroom"}], respond=ember)
        self.assertEqual(
            obs,
            [
                {"t": 4.0, "room": "Bedroom", "kind": "bed", "label": "queen bed"},
                {
                    "t": 22.0,
                    "room": "Kitchen",
                    "kind": "extinguisher",
                    "label": "extinguisher",
                },
            ],
        )
        self.assertEqual(dropped, 2)
        self.assertEqual(len(ember.sent), 2)  # 12 frames in batches of 10
        first = ember.sent[0][0][0]["content"]
        self.assertIn("[3.0] bedroom", first[0]["text"])
        self.assertEqual(sum(1 for p in first if p["type"] == "input_image"), 10)

    def test_rule_cards_keep_only_verbatim_quotes(self):
        law = "Sec. 5.2. Every dwelling unit shall have an approved smoke detector\ninstalled in each sleeping room."
        ember = Recorder(
            reply(
                {
                    "rules": [
                        {
                            "topic": "smoke",
                            "section": "Sec. 5.2",
                            "requirement": "Smoke alarm per bedroom",
                            "quote": "an approved smoke detector installed in each sleeping room",
                        },
                        {
                            "topic": "co",
                            "section": "Sec. 5.2",
                            "requirement": "CO alarm",
                            "quote": "a carbon monoxide alarm shall be installed",
                        },  # not in the law
                        {
                            "topic": "x",
                            "section": "Sec. 5.2",
                            "requirement": "too short",
                            "quote": "shall",
                        },
                        {
                            "topic": "smoke",
                            "section": "Sec. 9.9",
                            "requirement": "Wrong section",
                            "quote": "installed in each sleeping room",
                        },  # section not in the law
                    ]
                }
            )
        )
        cards, dropped = stages.rule_cards(law, "Lockport 5-2", respond=ember)
        self.assertEqual([c["requirement"] for c in cards], ["Smoke alarm per bedroom"])
        self.assertEqual(cards[0]["id"], "R1")
        self.assertEqual(cards[0]["section"], "Sec. 5.2")
        self.assertEqual(dropped, 3)


class SectionCheck(unittest.TestCase):
    LAW = (
        "City Code: excerpts\n"
        "§ 1.02 SMOKE DETECTORS.\n   Every unit shall have an approved smoke detector in each sleeping room, "
        "as further set out in § 1.03.\n"
        "§ 1.03 TAX.\n   Every owner shall file a monthly tax return.\n"
        "(425 ILCS 60/3) (from Ch. 127 1/2, par. 803)\n Sec. 3.\n (a) Every dwelling unit shall be equipped "
        "with at least one approved smoke detector.\n"
    )

    def test_quote_must_sit_in_the_section_it_names(self):
        quote = "an approved smoke detector in each sleeping room"
        self.assertTrue(stages.quote_in_section(self.LAW, "§ 1.02", quote))
        self.assertFalse(stages.quote_in_section(self.LAW, "§ 1.03", quote))  # genuine quote, wrong section
        self.assertFalse(stages.quote_in_section(self.LAW, "§ 9.99", quote))

    def test_cross_references_do_not_start_a_section(self):
        headings = [h for h, _ in stages.sections(self.LAW)]
        self.assertEqual(headings, ["§ 1.02", "§ 1.03", "(425 ILCS 60/3) Sec. 3."])

    def test_ilcs_heading_and_its_sec_line_are_one_section(self):
        quote = "Every dwelling unit shall be equipped with at least one approved smoke detector"
        self.assertTrue(stages.quote_in_section(self.LAW, "425 ILCS 60/3(a)", quote))

    def test_rule_cards_drop_a_card_naming_the_wrong_section(self):
        answer = {
            "rules": [
                {
                    "topic": "smoke",
                    "section": "§ 1.03",
                    "requirement": "Smoke detector per sleeping room",
                    "quote": "an approved smoke detector in each sleeping room",
                },
                {
                    "topic": "tax",
                    "section": "§ 1.03",
                    "requirement": "Monthly return",
                    "quote": "Every owner shall file a monthly tax return",
                },
            ]
        }
        cards, dropped = stages.rule_cards(self.LAW, "City Code", respond=Recorder(reply(answer)))
        self.assertEqual([c["topic"] for c in cards], ["tax"])
        self.assertEqual(dropped, 1)
