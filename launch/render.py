"""Turn the checked documents into one Markdown source for the client-docs kit, then a PDF."""

import re
import subprocess
from datetime import date
from pathlib import Path

CLIENT_DOC = "/Users/gusopenclaw/OpenBot/Shared/fleet-tools/bin/client-doc"
STATUS_HEAD = {
    "met": "Met: seen on the walk",
    "to_do": "To do before inspection",
    "not_seen": "Not seen on the walk: check by hand",
    "paperwork": "Paperwork to file (a walk cannot show these)",
}


def md(s):
    """Model text is data: escape anything Markdown would treat as formatting."""
    return (
        re.sub(r"([\\`*_{}\[\]<>()#+!|~])", r"\\\1", str(s)).replace("\n", " ").strip()
    )


def clock(t):
    t = round(t)
    return f"{t // 60}:{t % 60:02d}"


def seen(frames):
    return f" *(seen at {', '.join(clock(t) for t in frames)})*" if frames else ""


def by_section(items):
    out = {}
    for i in items:
        out.setdefault(i["section"], []).append(i)
    return out


def pack_markdown(session, *, property_name, cost_usd, run_date=None):
    rules = session.rules
    lines = [
        "---",
        "kind: guide",
        "title: Launch Pack",
        "subtitle: Permit checklist, escape plan, listing pack and cleaning quote",
        "client: Comfi Stays",
        f"property: {md(property_name)}",
        f"date: {(run_date or date.today()).isoformat()}",
        "prepared_by: Launch Agent on Muse Ember",
        "status: draft",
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
            r = rules[i["rule_id"]]
            lines.append(
                f"- [{'x' if status == 'met' else ' '}] {md(i['text'])}{seen(i['frames'])}\\"
            )
            lines.append(
                f"  Rule: {md(r['requirement'])}. “{md(r['quote'])}” ({md(r['source'])} {md(r.get('section', ''))})"
            )
        lines.append("")
    lines += ["## Escape plan", ""]
    for section, items in by_section(session.docs["escape"]).items():
        lines += (
            [f"### {md(section)}", ""]
            + [f"- {md(i['text'])}{seen(i['frames'])}" for i in items]
            + [""]
        )
    lines += ["## Listing pack", ""]
    for section, items in by_section(session.docs["listing"]).items():
        lines += (
            [f"### {md(section)}", ""]
            + [f"- {md(i['text'])}{seen(i['frames'])}" for i in items]
            + [""]
        )
    q = session.quote
    lines += [
        "## Cleaning quote",
        "",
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
    lines += [
        "",
        (
            f"Estimated time per turnover: **{q['minutes']} minutes** ({q['minutes'] / 60:.1f} hours). "
            "Counts were checked against what the walk showed; minutes per item are starting assumptions to adjust."
        ),
        "",
    ]
    if session.review:
        lines += (
            ["## For you to check", ""] + [f"- {md(t)}" for t in session.review] + [""]
        )
    return "\n".join(lines)


def build_pdf(markdown, out_dir):
    out = Path(out_dir)
    src, pdf = out / "pack.md", out / "pack.pdf"
    src.write_text(markdown)
    run = subprocess.run(
        [CLIENT_DOC, "build", str(src), "-o", str(pdf)],
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode != 0:
        raise RuntimeError(
            f"client-doc failed: {run.stderr.strip() or run.stdout.strip()}"
        )
    return pdf
