import unittest

from launch import render


class EvidenceTable(unittest.TestCase):
    def test_grid_of_four_with_time_captions(self):
        rows = render.evidence_table([("evidence/a.jpg", 8.0), ("evidence/b.jpg", 70.4)])
        self.assertEqual(rows[0], "| Document: frames cited | | | |")
        self.assertIn('![frame at 0:08](evidence/a.jpg "0:08")', rows[2])
        self.assertIn('![frame at 1:10](evidence/b.jpg "1:10")', rows[2])
        self.assertEqual(rows[2].count("|"), 5)  # four cells, padded

    def test_caps_the_grid_and_says_how_many_more(self):
        frames = [(f"evidence/{i}.jpg", float(i)) for i in range(render.EVIDENCE_MAX + 3)]
        rows = render.evidence_table(frames)
        self.assertEqual(sum(r.count("![") for r in rows), render.EVIDENCE_MAX)
        self.assertIn("*3 more frames are cited; the demo page shows them all.*", rows)

    def test_no_frames_no_table(self):
        self.assertEqual(render.evidence_table([]), [])
