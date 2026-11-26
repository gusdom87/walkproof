"""Launch Agent command line.

python -m launch rules <text-file> --source "<name>" --out rules/<city>.json
python -m launch walk <video> --rules rules/<city>.json --property "<name>" --out runs/<name>

Every step saves its result in the run folder and is skipped on a re-run, so nothing is paid for twice.
"""

import argparse
import json
from pathlib import Path

from ember import client
from launch import agent, frames, render, stages


def cached(path, make):
    path = Path(path)
    if path.exists():
        return json.loads(path.read_text())
    value = make()
    path.write_text(json.dumps(value, indent=2))
    return value


def cmd_rules(a):
    """Each text file's first line, up to the first colon, names its source."""
    cards, dropped = [], 0
    for path in a.text:
        text = Path(path).read_text()
        got, lost = stages.rule_cards(
            text, text.split("\n", 1)[0].split(":", 1)[0].strip()
        )
        cards += got
        dropped += lost
    for n, c in enumerate(cards, 1):
        c["id"] = f"R{n}"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(cards, indent=2))
    print(
        f"{len(cards)} rule cards kept, {dropped} dropped (quote or section not found word for word) -> {a.out}"
    )


def cmd_walk(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    before = client.spent()
    manifest = cached(out / "manifest.json", lambda: frames.sample(a.video, out))
    transcript = cached(
        out / "transcript.json", lambda: stages.transcribe(out, manifest)
    )
    survey = cached(
        out / "survey.json",
        lambda: dict(
            zip(
                ("observations", "dropped"),
                stages.survey(out, manifest, transcript),
                strict=True,
            )
        ),
    )
    rules = json.loads(Path(a.rules).read_text())
    session = agent.Session(
        survey["observations"], rules, [f["t"] for f in manifest["frames"]]
    )
    agent.run(session)
    (out / "docs.json").write_text(
        json.dumps(
            {
                "docs": session.docs,
                "quote": session.quote,
                "review": session.review,
                "refusals": session.refusals,
                "finished": session.done,
            },
            indent=2,
        )
    )
    if not session.done:
        raise SystemExit(
            f"agent stopped before finishing ({session.refusals} refusals); see {out / 'docs.json'}"
        )
    cost = client.spent() - before
    pdf = render.build_pdf(
        render.pack_markdown(session, property_name=a.property, cost_usd=cost), out
    )
    print(
        f"{len(manifest['frames'])} frames, {len(survey['observations'])} observations, "
        f"{session.refusals} refusals fixed, cost ${cost:.4f} -> {pdf}"
    )


def main():
    p = argparse.ArgumentParser(prog="launch")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rules")
    r.add_argument("text", nargs="+")
    r.add_argument("--out", required=True)
    w = sub.add_parser("walk")
    w.add_argument("video")
    w.add_argument("--rules", required=True)
    w.add_argument("--property", required=True)
    w.add_argument("--out", required=True)
    a = p.parse_args()
    {"rules": cmd_rules, "walk": cmd_walk}[a.cmd](a)


if __name__ == "__main__":
    main()
