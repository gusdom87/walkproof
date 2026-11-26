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
            "Muse Ember cost, this property",
            "frames from 1:15 of video",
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
