"""WalkProof command line.

python -m launch rules <text-file>... --out rules/<city>.json
python -m launch walk <video> --rules rules/<city>.json --property "<name>" --out runs/<name>
python -m launch demo                       # replay the bundled sample: no key, no network, no spend
python -m launch sample <run> --rules ... --recording ... --out samples/<name>

Every step saves its result in the run folder and is skipped on a re-run, so nothing is paid for twice.
"""

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from ember import client, export
from launch import agent, frames, page, render, stages
from launch.models import Manifest, Observation, RuleCard, Survey, TranscriptLine


def cached[T](path: Path, make: Callable[[], T]) -> T:
    """Load a step's saved result, or run the step and save it."""
    if path.exists():
        return cast(T, json.loads(path.read_text()))
    value = make()
    path.write_text(json.dumps(value, indent=2))
    return value


def cmd_rules(a: argparse.Namespace) -> None:
    """Each text file's first line, up to the first colon, names its source."""
    cards: list[RuleCard] = []
    dropped = 0
    for path in a.text:
        text = _need(path, "rules text").read_text()
        got, lost = stages.rule_cards(text, text.split("\n", 1)[0].split(":", 1)[0].strip())
        cards += got
        dropped += lost
    for n, c in enumerate(cards, 1):
        c["id"] = f"R{n}"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(cards, indent=2))
    print(f"{len(cards)} rule cards kept, {dropped} dropped (quote or section not found word for word) -> {a.out}")


def _survey(out: Path, manifest: Manifest, transcript: list[TranscriptLine]) -> Survey:
    observations, dropped = stages.survey(out, manifest, transcript)
    return {"observations": observations, "dropped": dropped}


class InputError(Exception):
    """An input or run folder the pipeline must not use (checked before any paid call)."""


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def claim_run_folder(out: Path, source: str, property_name: str) -> None:
    """A run folder belongs to one video (or sample) and one property; refuse to mix them."""
    record = out / "run.json"
    if record.is_file():
        previous = json.loads(record.read_text())
        if previous.get("source") != source:
            raise InputError(f"{out} holds the run of a different video or sample; use a new --out or empty it")
        if previous.get("property") != property_name:
            raise InputError(
                f"{out} holds the run for {previous.get('property')!r}; use a new --out for {property_name!r}"
            )
        return
    if (out / "manifest.json").exists():
        raise InputError(f"{out} holds frames with no record of their video; use a new --out or empty it")
    out.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"source": source, "property": property_name}, indent=2))


RULE_FIELDS = ("id", "source", "topic", "section", "requirement", "quote")


def load_rules(path: Path) -> list[RuleCard]:
    """Rule cards, checked for shape before any paid step runs."""
    try:
        cards = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise InputError(f"rules file {path} is not valid JSON ({e.msg}, line {e.lineno})") from None
    if not isinstance(cards, list) or not cards:
        raise InputError(f"rules file {path} must be a non-empty list of rule cards")
    for n, card in enumerate(cards, 1):
        missing = [k for k in RULE_FIELDS if not isinstance(card, dict) or not str(card.get(k, "")).strip()]
        if missing:
            raise InputError(f"rules file {path}: card {n} is missing {missing}")
    ids = [c["id"] for c in cards]
    if len(set(ids)) != len(ids):
        raise InputError(f"rules file {path}: rule ids repeat")
    return cast(list[RuleCard], cards)


class AgentIncomplete(RuntimeError):
    """The agent ran out of steps before finishing the documents."""


EXIT_CODES: list[tuple[type[BaseException], int, str]] = [
    (client.BudgetError, 3, "spend guard"),
    (client.EmberError, 4, "Muse Ember"),
    (render.PdfError, 5, "PDF"),
    (AgentIncomplete, 6, "agent"),
    (frames.FramesError, 2, "video"),
    (InputError, 2, "input"),
    (FileNotFoundError, 2, "input"),
    (json.JSONDecodeError, 2, "input"),
]


def _need(path: str, what: str) -> Path:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"{what} not found: {p}")
    return p


def run_walk(
    out: Path,
    rules_file: Path,
    property_name: str,
    *,
    video: Path | None = None,
    cost_usd: float | None = None,
    step_costs: dict[str, float] | None = None,
    quiet: bool = False,
) -> Path:
    """The whole pipeline for one property. Without a video the run folder must already hold manifest.json."""

    def say(line: str) -> None:
        if not quiet:
            print(line, flush=True)

    out.mkdir(parents=True, exist_ok=True)
    if video is None and not (out / "manifest.json").is_file():
        raise FileNotFoundError(f"no video given and no frames in {out}")
    rules = load_rules(rules_file)  # before any paid step
    first_entry = client.ledger_size()
    manifest: Manifest = cached(out / "manifest.json", lambda: frames.sample(cast(Path, video), out))
    say(
        f"frames: {len(manifest['frames'])} kept from {manifest['duration']:.0f} s of video, "
        f"{len(manifest['audio'])} audio chunk(s)"
    )
    transcript: list[TranscriptLine] = cached(out / "transcript.json", lambda: stages.transcribe(out, manifest))
    say(f"narration: {len(transcript)} timestamped lines")
    survey: Survey = cached(out / "survey.json", lambda: _survey(out, manifest, transcript))
    say(f"survey: {len(survey['observations'])} observations ({survey['dropped']} dropped by the frame check)")
    by_time = {f["t"]: f for f in manifest["frames"]}
    rooms = {o["t"]: o["room"] for o in survey["observations"]}

    def looker(t: float, question: str) -> tuple[str, list[Observation]]:
        return stages.look_closer(out, by_time[t], rooms.get(t, ""), question)

    session = agent.Session(survey["observations"], rules, list(by_time), looker=looker)
    say(f"agent: {len(rules)} rule cards; every tool call is checked")
    agent.run(session, log=say)
    if cost_usd is None:
        steps, spent_all, latest = _account(out, client.costs_by_step(client._read()[first_entry:]))
        cost = sum(steps.values())
    else:  # replay: the recorded run's figures
        steps, cost = dict(step_costs or {}), cost_usd
        spent_all = latest = cost
    record: dict[str, Any] = {
        "property": property_name,
        "docs": session.docs,
        "quote": session.quote,
        "review": session.review,
        "refusals": session.refusals,
        "looks": session.looks,
        "trace": session.trace,
        "finished": session.done,
        "cost_usd": round(cost, 6),
        "step_costs": steps,
        "spent_all_runs_usd": round(spent_all, 6),
        "latest_run_usd": round(latest, 6),
        "frames": len(manifest["frames"]),
        "duration": manifest["duration"],
        "observations": len(survey["observations"]),
    }
    (out / "docs.json").write_text(json.dumps(record, indent=2))
    with (out / "trace.csv").open("w", newline="") as f:  # one row per tool call, for the video timeline
        writer = csv.writer(f)
        writer.writerow(["seconds", "turn", "tool", "verdict", "call"])
        for e in session.trace:
            writer.writerow([e["elapsed"], e["step"], e["tool"], "refused" if not e["ok"] else "accepted", e["text"]])
    if not session.done:
        raise AgentIncomplete(f"stopped before finishing ({session.refusals} refusals); see {out / 'docs.json'}")
    pdf = render.build_pdf(session, out, manifest, property_name=property_name, cost_usd=cost)
    if video is not None and not (out / page.VIDEO_NAME).exists():
        (out / page.VIDEO_NAME).symlink_to(video.resolve())  # the demo page plays the real walk-through
    (out / "rules.json").write_text(json.dumps(rules, indent=2))  # the portfolio rewrites pages from it
    page.write_run_page(out, cast(list[Any], rules))
    print(
        f"{len(manifest['frames'])} frames, {len(survey['observations'])} observations, "
        f"{session.refusals} refusals fixed, cost ${cost:.4f} -> {pdf} and {out / 'index.html'}"
    )
    return pdf


def _account(out: Path, this_run: dict[str, float]) -> tuple[dict[str, float], float, float]:
    """Per-step cost of the artifacts the pack is built from, all spend on this property, and this run's spend.

    A step cached from an earlier run keeps that run's cost; a step run now takes this run's cost.
    """
    path = out / "costs.json"
    book = json.loads(path.read_text()) if path.is_file() else {"steps": {}, "spent_all_runs_usd": 0.0}
    book["steps"].update(this_run)
    latest = sum(this_run.values())
    book["spent_all_runs_usd"] = round(float(book["spent_all_runs_usd"]) + latest, 6)
    path.write_text(json.dumps(book, indent=2))
    return {k: float(v) for k, v in book["steps"].items()}, float(book["spent_all_runs_usd"]), latest


def cmd_walk(a: argparse.Namespace) -> None:
    video, rules_file = _need(a.video, "video"), _need(a.rules, "rules file")
    load_rules(rules_file)
    claim_run_folder(Path(a.out), f"video:{fingerprint(video)}", a.property)
    run_walk(Path(a.out), rules_file, a.property, video=video, quiet=a.quiet)


SAMPLE_FILES = ("manifest.json", "rules.json", "recording.jsonl", "sample.json")


def cmd_demo(a: argparse.Namespace) -> None:
    """Replay a recorded run: no API key, no network, no spend. The pack shows the recorded run's cost."""
    sample, out = Path(a.sample), Path(a.out)
    for name in SAMPLE_FILES:
        _need(str(sample / name), "sample file")
    meta = json.loads((sample / "sample.json").read_text())
    load_rules(sample / "rules.json")
    claim_run_folder(out, f"sample:{fingerprint(sample / 'manifest.json')}", meta["property"])
    shutil.copy2(sample / "manifest.json", out / "manifest.json")
    for folder in ("frames", "audio"):
        if (sample / folder).is_dir():
            shutil.copytree(sample / folder, out / folder, dirs_exist_ok=True)
    os.environ["EMBER_REPLAY"] = str(sample / "recording.jsonl")
    run_walk(
        out,
        sample / "rules.json",
        meta["property"],
        cost_usd=float(meta["cost_usd"]),
        step_costs=meta.get("step_costs"),
        quiet=getattr(a, "quiet", False),
    )


def cmd_sample(a: argparse.Namespace) -> None:
    """Package a finished live run (recorded with EMBER_RECORD) as a replayable sample."""
    run, dest = Path(a.run), Path(a.out)
    record = json.loads(_need(str(run / "docs.json"), "finished run").read_text())
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(run / "manifest.json", dest / "manifest.json")
    for folder in ("frames", "audio"):
        if (run / folder).is_dir():
            shutil.copytree(run / folder, dest / folder, dirs_exist_ok=True)
    shutil.copy2(_need(a.rules, "rules file"), dest / "rules.json")
    shutil.copy2(_need(a.recording, "recording"), dest / "recording.jsonl")
    meta = {"property": record["property"], "cost_usd": record["cost_usd"], "step_costs": record.get("step_costs", {})}
    (dest / "sample.json").write_text(json.dumps(meta, indent=2))
    with tempfile.TemporaryDirectory() as check:  # prove the recording replays end to end
        replay_args = argparse.Namespace(sample=str(dest), out=str(Path(check) / "run"), quiet=True)
        try:
            cmd_demo(replay_args)
        except client.EmberError as e:
            raise client.EmberError(
                f"the recording does not replay ({e}); re-run live from scratch with EMBER_RECORD"
            ) from e
        finally:
            os.environ.pop("EMBER_REPLAY", None)
            client._replays.clear()
    flags = _recording_flags(dest / "recording.jsonl")
    print(
        f"sample written to {dest}; it replays end to end. {len(flags)} items to check before publishing"
        + (":" if flags else ".")
    )
    for f in flags:
        print(f"  [{f['kind']}] {f['match']!r}: ...{f['context']}...")


def _recording_flags(path: Path) -> list[dict[str, str]]:
    """Emails, phone numbers and possible codes in the recorded answers (rule-card answers quote law: skipped)."""
    found: dict[tuple[str, str], dict[str, str]] = {}
    for line in path.read_text().splitlines():
        entry = json.loads(line)
        if str(entry.get("purpose", "")).startswith("rules:"):
            continue
        for text in export._strings(entry.get("response", {}).get("output", [])):
            for kind, rx in export.FLAGS.items():
                for m in rx.finditer(text):
                    found.setdefault(
                        (kind, m.group()),
                        {"kind": kind, "match": m.group(), "context": text[max(0, m.start() - 40) : m.end() + 40]},
                    )
    return list(found.values())


def cmd_portfolio(a: argparse.Namespace) -> None:
    runs = [Path(r) for r in a.runs if (Path(r) / "docs.json").is_file() and (Path(r) / "index.html").is_file()]
    if not runs:
        raise FileNotFoundError("no finished runs (folders with docs.json and index.html) given")
    out = page.write_portfolio(runs, Path(a.out))
    print(f"{len(runs)} properties -> {out} and {out.parent / 'costs.md'}")


def main() -> None:
    p = argparse.ArgumentParser(
        prog="walkproof", description="WalkProof: a Ray-Ban walk-through becomes a launch pack, on Muse Ember"
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rules", help="turn ordinance text files into checked rule cards")
    r.add_argument("text", nargs="+")
    r.add_argument("--out", required=True)
    w = sub.add_parser("walk", help="turn a walk-through video into the launch pack")
    w.add_argument("video")
    w.add_argument("--rules", required=True)
    w.add_argument("--property", required=True)
    w.add_argument("--out", required=True)
    w.add_argument("--quiet", action="store_true", help="only the final line")
    d = sub.add_parser("demo", help="replay the bundled sample end to end: no key, no network, no spend")
    d.add_argument("--sample", default="samples/demo")
    d.add_argument("--out", default="runs/demo")
    d.add_argument("--quiet", action="store_true", help="only the final line")
    sm = sub.add_parser("sample", help="package a recorded live run as a replayable sample")
    sm.add_argument("run")
    sm.add_argument("--rules", required=True)
    sm.add_argument("--recording", required=True)
    sm.add_argument("--out", required=True)
    pf = sub.add_parser("portfolio", help="one page comparing finished runs: cost per property")
    pf.add_argument("runs", nargs="+")
    pf.add_argument("--out", default="runs/index.html")
    a = p.parse_args()
    try:
        {"rules": cmd_rules, "walk": cmd_walk, "demo": cmd_demo, "sample": cmd_sample, "portfolio": cmd_portfolio}[
            a.cmd
        ](a)
    except Exception as e:
        for kind, code, label in EXIT_CODES:
            if isinstance(e, kind):
                print(f"walkproof: {label}: {e}", file=sys.stderr)
                raise SystemExit(code) from None
        raise


if __name__ == "__main__":
    main()
