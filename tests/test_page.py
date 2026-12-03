import json
import re
import tempfile
import unittest
from pathlib import Path

from launch import page

RULES = {
    "R1": {
        "id": "R1",
        "source": "Code",
        "section": "Sec. 1",
        "topic": "smoke",
        "requirement": "Smoke alarm",
        "quote": "a smoke detector",
    }
}
MANIFEST = {
    "video": "w.mp4",
    "duration": 75.0,
    "every": 2.0,
    "audio": [],
    "frames": [{"file": "frames/f_00001.jpg", "t": 0.0}, {"file": "frames/f_00002.jpg", "t": 12.0}],
}


def record(text="Smoke alarm on the ceiling.", cost=0.0123):
    return {
        "property": 'Unit <b>2</b> "Upstairs"',
        "docs": {
            "permit": [{"section": "Smoke", "text": text, "frames": [12.0], "rule_id": "R1", "status": "met"}],
            "escape": [{"section": "Bedroom", "text": "Window.", "frames": [0.0], "rule_id": None, "status": None}],
            "listing": [{"section": "Bedroom", "text": "Queen bed.", "frames": [0.0], "rule_id": None, "status": None}],
        },
        "quote": {
            "counts": {"bedroom": 1, "bed": 1, "bathroom": 1, "kitchen": 1},
            "minutes": 105,
            "assumptions": {"base": 30, "bedroom": 20, "bathroom": 25, "kitchen": 25, "bed": 5},
        },
        "review": ["Check the CO alarm."],
        "refusals": 2,
        "cost_usd": cost,
        "step_costs": {"transcribe": 0.001, "survey": 0.004, "agent": 0.0073},
        "frames": 2,
        "observations": 5,
    }


class RunPage(unittest.TestCase):
    def test_model_text_cannot_inject_markup_or_break_the_script(self):
        with tempfile.TemporaryDirectory() as d:
            html = page.run_page(Path(d), record(text="</script><script>alert(1)</script>"), MANIFEST, RULES)
        self.assertNotIn("<script>alert(1)", html)
        self.assertIn("&lt;/script&gt;&lt;script&gt;alert(1)", html)
        self.assertIn("Unit &lt;b&gt;2&lt;/b&gt; &quot;Upstairs&quot;", html)
        frames_json = re.search(r'<script type="application/json" id="frames">(.*?)</script>', html, re.S).group(1)
        self.assertEqual(json.loads(frames_json)[1]["t"], 12.0)

    def test_stats_times_and_quote(self):
        with tempfile.TemporaryDirectory() as d:
            html = page.run_page(Path(d), record(), MANIFEST, RULES)
        for want in (
            "$0.0123",
            "Muse Ember cost of this pack",
            "frames read, from 1:15 of video",
            "$0.0073",
            "Agent",
            'data-t="12"',
            "0:12",
            "Base visit",
            "Beds to make",
            "105 minutes",
            "Check the CO alarm.",
            "&ldquo;a smoke detector&rdquo; (Code Sec. 1)",
        ):
            self.assertIn(want, html)

    def test_walk_with_no_rooms_is_not_quoted(self):
        r = record()
        r["quote"]["counts"] = {"bedroom": 0, "bed": 0, "bathroom": 0, "kitchen": 0}
        with tempfile.TemporaryDirectory() as d:
            html = page.run_page(Path(d), r, MANIFEST, RULES)
        self.assertIn("Not quoted: no rooms on this walk.", html)
        self.assertNotIn("Estimated time per turnover", html)

    def test_frame_viewer_without_video_and_player_with_it(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIn('<img id="still" src="frames/f_00001.jpg"', page.run_page(Path(d), record(), MANIFEST, RULES))
            (Path(d) / page.VIDEO_NAME).write_bytes(b"x")
            self.assertIn(f'<video src="{page.VIDEO_NAME}"', page.run_page(Path(d), record(), MANIFEST, RULES))


class Portfolio(unittest.TestCase):
    def test_average_and_projection(self):
        html = page.portfolio_page([("a/index.html", record(cost=0.01)), ("b/index.html", record(cost=0.03))])
        self.assertIn("$0.0200", html)  # average per property
        self.assertIn("$20.00", html)  # projected for 1,000
        self.assertIn("$0.0400", html)  # total
        self.assertIn('<a href="a/index.html">', html)
        self.assertIn("Cost by step", html)
        self.assertIn("Total for 2", html)
        self.assertIn("Muse Ember API cost only", html)

    def test_cost_markdown_for_the_readme(self):
        md = page.cost_markdown([record(cost=0.01), record(cost=0.03)])
        self.assertIn("| **Total for 2** | | | | **$0.0400** |", md)
        self.assertIn("| Agent | $0.0073 | $0.0146 |", md)  # step costs: average per property and total
        self.assertIn("Muse Ember API cost only", md)


class DesignRules(unittest.TestCase):
    """Fixes from the design review: brand contrast, phone layout, tap targets, navigation."""

    def test_amber_is_never_text_or_behind_white(self):
        for rule in re.findall(r"[^{}]*\{[^{}]*\}", page.CSS):
            body = rule[rule.index("{") :]
            self.assertNotRegex(body, r"(?<![-\w])color:\s*#C7924B", rule)  # amber as text colour
            if re.search(r"background:\s*#C7924B", body):
                self.assertNotRegex(body, r"(?<![-\w])color:\s*#fff", rule)  # white on amber

    def test_phone_layout_and_tap_targets(self):
        phone = page.CSS[page.CSS.index("@media (max-width: 900px)") :]
        self.assertIn('grid-template-areas: "viewer" "stats" "docs"', phone)  # video first on phones
        self.assertIn("repeat(2, minmax(0, 1fr))", phone)
        self.assertIn("min-height: 44px; min-width: 44px", phone)
        self.assertIn(".table-wrap { overflow-x: auto; }", page.CSS)
        self.assertIn("@media (max-width: 600px) { th, td { padding: 6px 4px; font-size: 13px; }", page.CSS)
        self.assertRegex(page.CSS, r"header a \{[^}]*min-height: 44px")

    def test_back_link_only_when_given_and_chip_label_escaped(self):
        with tempfile.TemporaryDirectory() as d:
            plain = page.run_page(Path(d), record(text='Bed <b>"x"</b>'), MANIFEST, RULES)
            linked = page.run_page(Path(d), record(), MANIFEST, RULES, back="../index.html")
        self.assertNotIn("All properties", plain)
        self.assertIn('<a href="../index.html">All properties</a>', linked)
        self.assertIn('data-what="Bed &lt;b&gt;&quot;x&quot;&lt;/b&gt;"', plain)
