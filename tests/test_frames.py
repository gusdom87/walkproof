import itertools
import subprocess
import tempfile
import unittest
from pathlib import Path

from launch import frames


def make_video(path, static=8, moving=12, audio=True):
    """A still colour section (should collapse to ~1 frame) then a moving test pattern."""
    cmd = [
        frames.FFMPEG,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=navy:s=640x360:r=30:d={static}",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s=640x360:r=30:d={moving}",
    ]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={static + moving}"]
    cmd += ["-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]"]
    if audio:
        cmd += ["-map", "2:a", "-c:a", "aac"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True)


class FramesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.video = Path(cls.tmp.name) / "walk.mp4"
        make_video(cls.video)
        cls.m = frames.sample(
            cls.video, Path(cls.tmp.name) / "out", every=2.0, audio_chunk=8.0
        )

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_frames_are_spaced_and_timestamped(self):
        ts = [f["t"] for f in self.m["frames"]]
        self.assertTrue(all(b - a >= 1.99 for a, b in itertools.pairwise(ts)), ts)
        self.assertTrue(all(0 <= t <= self.m["duration"] for t in ts))
        for f in self.m["frames"]:
            self.assertTrue(
                (Path(self.tmp.name) / "out" / f["file"]).stat().st_size > 0
            )

    def test_still_section_collapses_moving_section_kept(self):
        ts = [f["t"] for f in self.m["frames"]]
        still = [t for t in ts if t < 8]
        moving = [t for t in ts if t >= 8]
        self.assertLessEqual(len(still), 2, ts)  # 8 s of no change: not 4 frames
        self.assertGreaterEqual(len(moving), 5, ts)  # 12 s of motion at one per 2 s

    def test_audio_chunks_have_start_offsets(self):
        self.assertEqual([a["start"] for a in self.m["audio"]], [0.0, 8.0, 16.0])

    def test_video_without_audio(self):
        v = Path(self.tmp.name) / "silent.mp4"
        make_video(v, static=2, moving=4, audio=False)
        m = frames.sample(v, Path(self.tmp.name) / "silent", every=2.0)
        self.assertEqual(m["audio"], [])
        self.assertGreaterEqual(len(m["frames"]), 2)
