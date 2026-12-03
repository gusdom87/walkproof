import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from tests import fake_meta
from tests.test_frames import make_video

ROOT = Path(__file__).resolve().parent.parent
PDFTOTEXT = shutil.which("pdftotext")
PROPERTY = 'QC Unit: Upstairs "B" #2'  # YAML-hostile on purpose


class EndToEnd(unittest.TestCase):
    """The real command, client, spend guard, trace, checks and PDF; only Ember's answers are scripted."""

    @classmethod
    def setUpClass(cls):
        cls.server = fake_meta.serve()
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.env = {
            **os.environ,
            "MODEL_API_KEY": "fake",
            "EMBER_LEDGER": str(d / "ledger.jsonl"),
            "EMBER_URL": f"http://127.0.0.1:{cls.server.server_port}/v1/responses",
            "EMBER_RECORD": str(d / "recording.jsonl"),
        }
        make_video(d / "walk.mp4")
        (d / "law.txt").write_text("Test City Code: excerpts\n" + fake_meta.LAW)
        cls.rules = cls.launch(
            "rules",
            str(d / "law.txt"),
            "--out",
            str(d / "rules.json"),
        )
        cls.walk = cls.launch(
            "walk",
            str(d / "walk.mp4"),
            "--rules",
            str(d / "rules.json"),
            "--property",
            PROPERTY,
            "--out",
            str(d / "run"),
        )
        cls.d = d

    @classmethod
    def launch(cls, *args):
        return subprocess.run(
            [sys.executable, "-m", "launch", *args],
            check=False,
            cwd=ROOT,
            env=cls.env,
            capture_output=True,
            text=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.tmp.cleanup()

    def test_commands_succeed(self):
        self.assertEqual(self.rules.returncode, 0, self.rules.stderr)
        self.assertIn("2 rule cards kept, 0 dropped", self.rules.stdout)
        self.assertEqual(self.walk.returncode, 0, self.walk.stderr)
        self.assertIn("1 refusals fixed", self.walk.stdout)
        for line in (
            "frames: 7 kept",
            "narration: 2 timestamped lines",
            "survey: 7 observations",
            "agent step 1: add_item(doc='listing'",
            "REFUSED: this line needs at least one frame",
            "agent step 1: clean_quote(",
            "-> accepted",
        ):
            self.assertIn(line, self.walk.stdout)

    @unittest.skipUnless(PDFTOTEXT, "needs pdftotext (poppler) to read the PDF")
    def test_pdf_has_every_part(self):
        text = subprocess.run(
            [
                PDFTOTEXT,
                "-layout",
                str(self.d / "run" / "pack.pdf"),
                "-",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        text = " ".join(text.split())
        for want in (
            PROPERTY,
            "Checklist: frames cited",
            "WALKPROOF",
            "Permit and safety checklist",
            "Not seen on the walk",
            "Met: seen on the walk",
            "Escape plan",
            "Listing pack",
            "Cleaning quote",
            "105 minutes",
            "Dishwasher mentioned but not seen",
            "installed in each sleeping room",
        ):
            self.assertIn(want, text)
        self.assertNotIn("HANDOVER GUIDE", text)
        self.assertNotIn("Dishwasher.", text.replace("Dishwasher mentioned", ""))  # the refused claim never lands

    def test_pack_has_evidence_thumbnails_per_document(self):
        pack = (self.d / "run" / "pack.md").read_text()
        for title in ("Checklist", "Escape plan", "Listing pack"):
            self.assertIn(f"| {title}: frames cited |", pack)
        thumbs = sorted(p.name for p in (self.d / "run" / "evidence").glob("*.jpg"))
        self.assertEqual(len(thumbs), 4)  # smoke alarm, exit, extinguisher, bed
        for name in thumbs:
            self.assertIn(f"evidence/{name}", pack)

    def test_demo_replays_the_recorded_run_offline(self):
        sample, demo = self.d / "sample", self.d / "demo"
        packed = self.launch(
            "sample",
            str(self.d / "run"),
            "--rules",
            str(self.d / "rules.json"),
            "--recording",
            str(self.d / "recording.jsonl"),
            "--out",
            str(sample),
        )
        self.assertEqual(packed.returncode, 0, packed.stderr)
        ledger_before = (self.d / "ledger.jsonl").read_text()
        offline = {**self.env, "MODEL_API_KEY": "", "EMBER_URL": "http://127.0.0.1:9/v1/responses"}
        offline.pop("EMBER_RECORD")
        run = subprocess.run(
            [sys.executable, "-m", "launch", "demo", "--sample", str(sample), "--out", str(demo)],
            cwd=ROOT,
            env=offline,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        live = json.loads((self.d / "run" / "docs.json").read_text())
        replayed = json.loads((demo / "docs.json").read_text())
        self.assertEqual(replayed["docs"], live["docs"])
        self.assertEqual(replayed["cost_usd"], live["cost_usd"])  # the pack shows the recorded run's cost
        self.assertTrue((demo / "pack.pdf").stat().st_size > 0)
        self.assertEqual((self.d / "ledger.jsonl").read_text(), ledger_before)  # no spend

    def test_demo_page_written_with_steps_and_video(self):
        index = (self.d / "run" / "index.html").read_text()
        self.assertIn("Muse Ember cost of this pack", index)
        for step in ("Narration", "Frame survey", "Agent"):
            self.assertIn(step, index)
        self.assertTrue((self.d / "run" / "walk.mp4").exists())
        record = json.loads((self.d / "run" / "docs.json").read_text())
        self.assertEqual(set(record["step_costs"]), {"transcribe", "survey", "agent", "look"})
        self.assertAlmostEqual(sum(record["step_costs"].values()), record["cost_usd"], places=6)

    def test_sample_refuses_a_recording_that_does_not_replay(self):
        lines = (self.d / "recording.jsonl").read_text().splitlines()
        cut = self.d / "cut.jsonl"
        kept = [x for x in lines if json.loads(x)["purpose"] != "agent:step1"]  # lose every copy of one agent turn
        self.assertLess(len(kept), len(lines))
        cut.write_text("\n".join(kept) + "\n")
        run = self.launch(
            "sample",
            str(self.d / "run"),
            "--rules",
            str(self.d / "rules.json"),
            "--recording",
            str(cut),
            "--out",
            str(self.d / "bad-sample"),
        )
        self.assertEqual(run.returncode, 4, run.stderr)
        self.assertIn("the recording does not replay", run.stderr)

    def test_sample_says_it_replays(self):
        run = self.launch(
            "sample",
            str(self.d / "run"),
            "--rules",
            str(self.d / "rules.json"),
            "--recording",
            str(self.d / "recording.jsonl"),
            "--out",
            str(self.d / "good-sample"),
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("it replays end to end", run.stdout)

    def test_run_folder_belongs_to_one_video_and_property(self):
        run = self.d / "run"
        manifest_before = (run / "manifest.json").read_text()
        other = self.d / "other.mp4"
        make_video(other, static=1, moving=3)
        args = ["--rules", str(self.d / "rules.json"), "--out", str(run)]
        different_video = self.launch("walk", str(other), "--property", PROPERTY, *args)
        self.assertEqual(different_video.returncode, 2, different_video.stderr)
        self.assertIn("holds the run of a different video", different_video.stderr)
        renamed = self.launch("walk", str(self.d / "walk.mp4"), "--property", "Another Unit", *args)
        self.assertEqual(renamed.returncode, 2, renamed.stderr)
        self.assertIn("holds the run for", renamed.stderr)
        self.assertEqual((run / "manifest.json").read_text(), manifest_before)  # nothing was touched

    def test_folder_with_unrecorded_frames_is_refused(self):
        stray = self.d / "stray"
        stray.mkdir()
        (stray / "manifest.json").write_text("{}")
        run = self.launch(
            "walk",
            str(self.d / "walk.mp4"),
            "--rules",
            str(self.d / "rules.json"),
            "--property",
            "X",
            "--out",
            str(stray),
        )
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn("no record of their video", run.stderr)

    def test_bad_rules_file_stops_before_any_paid_call(self):
        for name, content, message in (
            ("broken.json", "{", "is not valid JSON"),
            ("empty.json", "[]", "must be a non-empty list"),
            ("short.json", '[{"id": "R1", "topic": "smoke"}]', "card 1 is missing"),
        ):
            rules = self.d / name
            rules.write_text(content)
            before = (self.d / "ledger.jsonl").read_text()
            run = self.launch(
                "walk",
                str(self.d / "walk.mp4"),
                "--rules",
                str(rules),
                "--property",
                "P",
                "--out",
                str(self.d / f"out-{name}"),
            )
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn(message, run.stderr)
            self.assertEqual((self.d / "ledger.jsonl").read_text(), before)  # no narration or survey call
            self.assertFalse((self.d / f"out-{name}" / "manifest.json").exists())

    def test_portfolio_links_both_ways(self):
        out = self.d / "portfolio.html"
        run = self.launch("portfolio", str(self.d / "run"), "--out", str(out))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn('href="run/index.html"', out.read_text())
        self.assertIn('<a href="../portfolio.html">All properties</a>', (self.d / "run" / "index.html").read_text())

    def test_agent_timeline_catch_and_closer_look(self):
        record = json.loads((self.d / "run" / "docs.json").read_text())
        tools = [e["tool"] for e in record["trace"]]
        self.assertIn("look_closer", tools)
        look = next(e for e in record["trace"] if e["tool"] == "look_closer")
        self.assertIn("Yes, a ceiling smoke alarm.", look["note"])
        self.assertEqual(record["looks"], 1)
        self.assertIn("look", record["step_costs"])  # a closer look is its own paid step
        refused = [e for e in record["trace"] if not e["ok"]]
        self.assertEqual(refused[0]["args"]["text"], "Dishwasher.")
        page = (self.d / "run" / "index.html").read_text()
        for want in (
            "Caught by the checks",
            "Sent to the host's review list: &ldquo;Dishwasher mentioned",
            "How Ember worked",
            "Looked closer at a frame",
            "Refused: this line needs at least one frame",
        ):
            self.assertIn(want, page)
        rows = (self.d / "run" / "trace.csv").read_text().splitlines()
        self.assertEqual(rows[0], "seconds,turn,tool,verdict,call")
        self.assertTrue(any(",add_item,refused," in r for r in rows))

    def test_trace_records_every_call_and_cost(self):
        lines = [json.loads(x) for x in (self.d / "ledger.jsonl").read_text().splitlines()]
        reserves = [x for x in lines if x["event"] == "reserve"]
        done = [x for x in lines if x["event"] == "done"]
        self.assertEqual(len(reserves), len(done))
        purposes = [x["purpose"] for x in reserves]
        self.assertEqual(purposes[0], "rules:Test City Code")
        self.assertTrue(any(p.startswith("transcribe:") for p in purposes))
        self.assertTrue(any(p.startswith("survey:") for p in purposes))
        self.assertIn("agent:step1", purposes)
        self.assertNotIn("fake", (self.d / "ledger.jsonl").read_text().replace('"fake"', ""))

    def test_rerun_pays_nothing_for_cached_steps(self):
        first = json.loads((self.d / "run" / "docs.json").read_text())
        before = len((self.d / "ledger.jsonl").read_text().splitlines())
        again = self.launch(
            "walk",
            str(self.d / "walk.mp4"),
            "--rules",
            str(self.d / "rules.json"),
            "--property",
            PROPERTY,
            "--out",
            str(self.d / "run"),
        )
        self.assertEqual(again.returncode, 0, again.stderr)
        new = [
            json.loads(x)["purpose"]
            for x in (self.d / "ledger.jsonl").read_text().splitlines()[before:]
            if json.loads(x)["event"] == "reserve"
        ]
        self.assertTrue(all(p.startswith(("agent:", "look:")) for p in new), new)  # no transcribe or survey again
        second = json.loads((self.d / "run" / "docs.json").read_text())
        self.assertAlmostEqual(second["cost_usd"], first["cost_usd"], places=6)  # the pack's cost stays attributable
        self.assertEqual(set(second["step_costs"]), {"transcribe", "survey", "agent", "look"})
        self.assertAlmostEqual(
            second["latest_run_usd"], second["step_costs"]["agent"] + second["step_costs"]["look"], places=6
        )
        self.assertAlmostEqual(
            second["spent_all_runs_usd"], first["spent_all_runs_usd"] + second["latest_run_usd"], places=6
        )
