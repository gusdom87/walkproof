"""Launch Agent command line.

python -m launch rules <text-file>... --out rules/<city>.json
python -m launch walk <video> --rules rules/<city>.json --property "<name>" --out runs/<name>

Every step saves its result in the run folder and is skipped on a re-run, so nothing is paid for twice.
"""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from ember import client
from launch import agent, frames, render, stages
from launch.models import Manifest, RuleCard, Survey, TranscriptLine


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


class AgentIncomplete(RuntimeError):
    """The agent ran out of steps before finishing the documents."""


EXIT_CODES: list[tuple[type[BaseException], int, str]] = [
    (client.BudgetError, 3, "spend guard"),
    (client.EmberError, 4, "Muse Ember"),
    (render.PdfError, 5, "PDF"),
    (AgentIncomplete, 6, "agent"),
    (frames.FramesError, 2, "video"),
    (FileNotFoundError, 2, "input"),
    (json.JSONDecodeError, 2, "input"),
]


def _need(path: str, what: str) -> Path:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"{what} not found: {p}")
    return p


def cmd_walk(a: argparse.Namespace) -> None:
    video, rules_file = _need(a.video, "video"), _need(a.rules, "rules file")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    before = client.spent()
    manifest: Manifest = cached(out / "manifest.json", lambda: frames.sample(video, out))
    transcript: list[TranscriptLine] = cached(out / "transcript.json", lambda: stages.transcribe(out, manifest))
    survey: Survey = cached(out / "survey.json", lambda: _survey(out, manifest, transcript))
    rules = cast(list[RuleCard], json.loads(rules_file.read_text()))
    session = agent.Session(survey["observations"], rules, [f["t"] for f in manifest["frames"]])
    agent.run(session)
    record: dict[str, Any] = {
        "docs": session.docs,
        "quote": session.quote,
        "review": session.review,
        "refusals": session.refusals,
        "finished": session.done,
    }
    (out / "docs.json").write_text(json.dumps(record, indent=2))
    if not session.done:
        raise AgentIncomplete(f"stopped before finishing ({session.refusals} refusals); see {out / 'docs.json'}")
    cost = client.spent() - before
    pdf = render.build_pdf(session, out, manifest, property_name=a.property, cost_usd=cost)
    print(
        f"{len(manifest['frames'])} frames, {len(survey['observations'])} observations, "
        f"{session.refusals} refusals fixed, cost ${cost:.4f} -> {pdf}"
    )


def main() -> None:
    p = argparse.ArgumentParser(prog="launch-agent", description="Ray-Ban walk-through to a launch pack, on Muse Ember")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rules", help="turn ordinance text files into checked rule cards")
    r.add_argument("text", nargs="+")
    r.add_argument("--out", required=True)
    w = sub.add_parser("walk", help="turn a walk-through video into the launch pack")
    w.add_argument("video")
    w.add_argument("--rules", required=True)
    w.add_argument("--property", required=True)
    w.add_argument("--out", required=True)
    a = p.parse_args()
    try:
        {"rules": cmd_rules, "walk": cmd_walk}[a.cmd](a)
    except Exception as e:
        for kind, code, label in EXIT_CODES:
            if isinstance(e, kind):
                print(f"launch-agent: {label}: {e}", file=sys.stderr)
                raise SystemExit(code) from None
        raise


if __name__ == "__main__":
    main()
