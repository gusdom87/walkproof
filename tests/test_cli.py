import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from ember import client
from launch import __main__ as cli
from launch import frames, render

ROOT = Path(__file__).resolve().parent.parent


class ExitCodes(unittest.TestCase):
    def run_main(self, argv, error):
        with (
            mock.patch.object(sys, "argv", ["launch-agent", *argv]),
            mock.patch.object(cli, "cmd_walk", side_effect=error),
            redirect_stderr(io.StringIO()) as err,
            self.assertRaises(SystemExit) as stop,
        ):
            cli.main()
        return stop.exception.code, err.getvalue()

    def test_each_failure_has_its_own_code_and_message(self):
        argv = ["walk", "v.mp4", "--rules", "r.json", "--property", "p", "--out", "o"]
        cases = [
            (client.BudgetError("cap"), 3, "spend guard: cap"),
            (client.EmberError("down", 503), 4, "Muse Ember: down"),
            (render.PdfError("no node"), 5, "PDF: no node"),
            (cli.AgentIncomplete("stopped"), 6, "agent: stopped"),
            (frames.FramesError("bad video"), 2, "video: bad video"),
            (FileNotFoundError("video not found: v.mp4"), 2, "input: video not found"),
        ]
        for error, code, message in cases:
            got, text = self.run_main(argv, error)
            self.assertEqual(got, code, message)
            self.assertIn(f"launch-agent: {message}", text)

    def test_unexpected_errors_still_raise(self):
        with self.assertRaises(KeyError):
            self.run_main(["walk", "v", "--rules", "r", "--property", "p", "--out", "o"], KeyError("bug"))


class RealCommand(unittest.TestCase):
    def launch(self, *args, **env):
        return subprocess.run(
            [sys.executable, "-m", "launch", *args],
            cwd=ROOT,
            env={**os.environ, **env},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_missing_video_is_a_clear_input_error(self):
        with tempfile.TemporaryDirectory() as d:
            rules = Path(d) / "rules.json"
            rules.write_text(json.dumps([]))
            run = self.launch(
                "walk",
                str(Path(d) / "nope.mp4"),
                "--rules",
                str(rules),
                "--property",
                "p",
                "--out",
                str(Path(d) / "run"),
            )
        self.assertEqual(run.returncode, 2)
        self.assertIn("launch-agent: input: video not found", run.stderr)
        self.assertNotIn("Traceback", run.stderr)

    def test_spend_guard_refusal_exits_3(self):
        with tempfile.TemporaryDirectory() as d:
            law = Path(d) / "law.txt"
            law.write_text("City Code: excerpts\nSec. 1.1. Every unit shall have a smoke detector.")
            run = self.launch(
                "rules",
                str(law),
                "--out",
                str(Path(d) / "r.json"),
                MODEL_API_KEY="",
                EMBER_URL="http://127.0.0.1:9/v1/responses",
                EMBER_LEDGER=str(Path(d) / "l.jsonl"),
            )
        self.assertEqual(run.returncode, 3)
        self.assertIn("launch-agent: spend guard: MODEL_API_KEY is not set", run.stderr)
