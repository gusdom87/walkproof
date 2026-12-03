"""Turn the checked documents into one Markdown source, then a branded PDF with the kit in pdf/."""

import json
import os
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

from launch.agent import Session
from launch.models import CleanQuote, DocItem, Manifest

ROOT = Path(__file__).resolve().parent.parent
PDF_KIT = ROOT / "pdf"
BRAND = PDF_KIT / "brand" / "comfi-stays" / "brand.yml"
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
EVIDENCE_COLS = 4
EVIDENCE_MAX = 16
COVER_ART = PDF_KIT / "brand" / "comfi-stays" / "cover-art.png"
STATUS_HEAD = {
    "met": "Met: seen on the walk",
    "to_do": "To do before inspection",
    "not_seen": "Not seen on the walk: check by hand",
    "paperwork": "Paperwork to file (a walk cannot show these)",
}


def md(s: object) -> str:
    """Model text is data: escape anything Markdown would treat as formatting."""
    return re.sub(r"([\\`*_{}\[\]<>()#+!|~])", r"\\\1", str(s)).replace("\n", " ").strip()


def clock(t: float) -> str:
    t = round(t)
    return f"{t // 60}:{t % 60:02d}"


def seen(frames: list[float]) -> str:
    return f" *(seen at {', '.join(clock(t) for t in frames)})*" if frames else ""


def by_section(items: list[DocItem]) -> dict[str, list[DocItem]]:
    out = {}
    for i in items:
        out.setdefault(i["section"], []).append(i)
    return out


def pack_markdown(
    session: Session,
    *,
    property_name: str,
    cost_usd: float,
    run_date: date | None = None,
    cover_art: str | Path = COVER_ART,
    evidence: dict[str, list[tuple[str, float]]] | None = None,
) -> str:
    """The pack as kit Markdown. evidence: per document, (thumbnail path, frame time) for its cited frames."""
    evidence = evidence or {}
    if session.quote is None:
        raise ValueError("the pack needs a finished session (no cleaning quote yet)")
    quote = session.quote
    rules = session.rules
    lines = [
        "---",
        "kind: guide",
        "title: Launch Pack",
        "label: WalkProof",
        "subtitle: Permit checklist, escape plan, listing pack and cleaning quote",
        "client: Comfi Stays",
        f"property: {json.dumps(str(property_name))}",  # a quoted YAML string: colons, quotes and # are safe
        f"date: {(run_date or date.today()).isoformat()}",
        "prepared_by: WalkProof on Muse Ember",
        "status: draft",
        f"cover_art: {json.dumps(str(cover_art))}",
        "cover_text: top",
        "---",
        "",
        "## How this was made",
        "",
        (
            f"One walk-through filmed on Ray-Ban Meta glasses. Muse Ember read the narration, looked at the frames, "
            f"read the city rules and filled these pages through checked tools. Every line cites the moment in the "
            f"video that shows it; requirements quote the rule they come from. Muse Ember cost for this pack: "
            f"**${cost_usd:.4f}**."
        ),
        "",
        "## Permit and safety checklist",
        "",
    ]
    permit = session.docs["permit"]
    for status in ("to_do", "not_seen", "paperwork", "met"):
        items = [i for i in permit if i["status"] == status]
        if not items:
            continue
        lines += [f"### {STATUS_HEAD[status]}", ""]
        for i in items:
            r = rules[i["rule_id"] or ""]
            lines.append(f"- [{'x' if status == 'met' else ' '}] {md(i['text'])}{seen(i['frames'])}\\")
            lines.append(
                f"  Rule: {md(r['requirement'])}. “{md(r['quote'])}” ({md(r['source'])} {md(r.get('section', ''))})"
            )
        lines.append("")
    lines += evidence_table(evidence.get("permit", []), "Checklist")
    lines += ["## Escape plan", ""]
    for section, items in by_section(session.docs["escape"]).items():
        lines += [f"### {md(section)}", ""] + [f"- {md(i['text'])}{seen(i['frames'])}" for i in items] + [""]
    lines += evidence_table(evidence.get("escape", []), "Escape plan")
    lines += ["## Listing pack", ""]
    for section, items in by_section(session.docs["listing"]).items():
        lines += [f"### {md(section)}", ""] + [f"- {md(i['text'])}{seen(i['frames'])}" for i in items] + [""]
    lines += evidence_table(evidence.get("listing", []), "Listing pack")
    lines += quote_lines(quote)
    if session.review:
        lines += ["## For you to check", ""] + [f"- {md(t)}" for t in session.review] + [""]
    return "\n".join(lines)


class PdfError(RuntimeError):
    pass


NOT_QUOTED = "Not quoted: no rooms on this walk."


def quote_lines(q: CleanQuote) -> list[str]:
    """The cleaning quote section. A walk that shows no rooms (a hallway, a stairwell) gets no number."""
    lines = ["## Cleaning quote", ""]
    if not any(q["counts"].values()):
        return [*lines, NOT_QUOTED, ""]
    lines += [
        "| Item | Count | Minutes each |",
        "|---|---|---|",
        f"| Base visit | 1 | {q['assumptions']['base']} |",
    ]
    names = {
        "bedroom": "Bedrooms",
        "bed": "Beds to make",
        "bathroom": "Bathrooms",
        "kitchen": "Kitchens",
    }
    for k, label in names.items():
        lines.append(f"| {label} | {q['counts'][k]} | {q['assumptions'][k]} |")
    return [
        *lines,
        "",
        (
            f"Estimated time per turnover: **{q['minutes']} minutes** ({q['minutes'] / 60:.1f} hours). "
            "Counts were checked against what the walk showed; minutes per item are starting assumptions to adjust."
        ),
        "",
    ]


def evidence_table(frames: list[tuple[str, float]], title: str = "Document") -> list[str]:
    """A grid of the frames a document cites, each captioned with its time (the kit's image title)."""
    if not frames:
        return []
    shown = frames[:EVIDENCE_MAX]
    lines = [f"| {title}: frames cited |" + " |" * (EVIDENCE_COLS - 1), "|" + "---|" * EVIDENCE_COLS]
    for i in range(0, len(shown), EVIDENCE_COLS):
        row = [f'![frame at {clock(t)}]({path} "{clock(t)}")' for path, t in shown[i : i + EVIDENCE_COLS]]
        row += [" "] * (EVIDENCE_COLS - len(row))
        lines.append("| " + " | ".join(row) + " |")
    if len(frames) > len(shown):
        lines += ["", f"*{len(frames) - len(shown)} more frames are cited; the demo page shows them all.*"]
    return [*lines, ""]


def make_evidence(session: Session, out: Path, manifest: Manifest) -> dict[str, list[tuple[str, float]]]:
    """Thumbnails of every cited frame (made once), grouped by document, in time order."""
    files = {f["t"]: f["file"] for f in manifest["frames"]}
    folder = out / "evidence"
    folder.mkdir(exist_ok=True)
    result: dict[str, list[tuple[str, float]]] = {}
    for doc, items in session.docs.items():
        times = sorted({t for item in items for t in item["frames"] if t in files})
        for t in times:
            thumb = folder / Path(files[t]).name
            if not thumb.exists():
                run = subprocess.run(
                    [
                        FFMPEG,
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-i",
                        str(out / files[t]),
                        "-vf",
                        "scale=360:-2",
                        "-q:v",
                        "5",
                        str(thumb),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if run.returncode != 0:
                    raise PdfError(f"could not make an evidence thumbnail: {run.stderr.strip()[-300:]}")
        result[doc] = [(f"evidence/{Path(files[t]).name}", t) for t in times]
    return result


def build_pdf(
    session: Session, out_dir: str | Path, manifest: Manifest, *, property_name: str, cost_usd: float
) -> Path:
    """Write pack.md beside the run and print pack.pdf with the vendored kit (needs Node 22 and `just setup`)."""
    out = Path(out_dir)
    node = os.environ.get("NODE") or shutil.which("node")
    if not node:
        raise PdfError("Node.js 22 or newer is needed for the PDF step: install it, then run `just setup`")
    if not (PDF_KIT / "node_modules").is_dir():
        raise PdfError("the PDF kit's packages are missing: run `just setup` (npm ci --prefix pdf)")
    src, pdf = out / "pack.md", out / "pack.pdf"
    cover = os.path.relpath(COVER_ART, out)
    evidence = make_evidence(session, out, manifest)
    src.write_text(
        pack_markdown(session, property_name=property_name, cost_usd=cost_usd, cover_art=cover, evidence=evidence)
    )
    run = subprocess.run(
        [
            node,
            str(PDF_KIT / "src" / "cli.mjs"),
            "build",
            str(src),
            "-o",
            str(pdf),
            "--brand",
            str(BRAND),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        raise PdfError(f"PDF step failed: {run.stderr.strip() or run.stdout.strip()}")
    return pdf
