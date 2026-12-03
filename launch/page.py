"""The demo page: the walk-through beside the four documents, every timestamp jumps to its moment.

One self-contained HTML file per run (inline CSS and JS, frames referenced relatively). Uses the real
video when the run folder has walk.mp4, else a frame viewer built from the sampled frames, so a
replayed sample works without shipping the video. A portfolio page compares several runs.
Brand: navy for text and fills, amber only for rules, borders and fills (never as text, never behind white).
"""

import html
import json
import os
from pathlib import Path
from typing import Any

from launch.models import Json, Manifest
from launch.render import NOT_QUOTED

BRAND = {"navy": "#101E3C", "amber": "#C7924B", "cream": "#F7F3EB", "text": "#1E2430", "muted": "#5B6475"}
STATUS = {
    "to_do": ("To do before inspection", "todo"),
    "not_seen": ("Not seen on the walk", "unseen"),
    "paperwork": ("Paperwork", "paper"),
    "met": ("Met", "met"),
}
STEP_NAMES = {
    "transcribe": "Narration",
    "survey": "Frame survey",
    "agent": "Agent",
    "look": "Closer looks",
    "rules": "Rule cards",
}
VIDEO_NAME = "walk.mp4"
TOOL_LABELS = {
    "find_observations": "Searched what the walk showed",
    "find_rules": "Looked up the rules",
    "look_closer": "Looked closer at a frame",
    "add_item": "Wrote a line",
    "clean_quote": "Worked out the cleaning time",
    "send_to_review": "Sent to the host's review list",
    "finish": "Finished",
}
DOC_NAMES = {"permit": "Checklist", "escape": "Escape plan", "listing": "Listing pack"}


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def clock(t: float) -> str:
    t = round(t)
    return f"{t // 60}:{t % 60:02d}"


def script_json(value: Any) -> str:
    """JSON safe to place inside a <script> element."""
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


N, A, C, T, M = BRAND["navy"], BRAND["amber"], BRAND["cream"], BRAND["text"], BRAND["muted"]
CSS = f"""
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 15px/1.5 -apple-system, "Segoe UI", Inter, Helvetica, Arial, sans-serif; color: {T};
  background: {C}; }}
a {{ color: {N}; font-weight: 600; text-decoration: underline; text-decoration-color: {A};
  text-decoration-thickness: 2px; text-underline-offset: 3px; }}
a:focus-visible, button:focus-visible, video:focus-visible {{ outline: 3px solid {N}; outline-offset: 2px; }}
header {{ background: {N}; color: #fff; padding: 18px 28px; display: flex; align-items: baseline; gap: 18px;
  flex-wrap: wrap; }}
header h1 {{ margin: 0; font-size: 22px; }} header .sub {{ opacity: .85; }}
header a {{ color: #fff; margin-left: auto; display: inline-block; padding: 12px 0; min-height: 44px; }}
header a:focus-visible {{ outline-color: #fff; }}
.layout {{ display: grid; grid-template-columns: minmax(300px, 5fr) minmax(0, 7fr); gap: 20px; padding: 16px 28px 28px;
  grid-template-areas: "stats stats" "viewer docs"; }}
.layout.single {{ grid-template-columns: minmax(0, 1fr); grid-template-areas: "stats" "docs"; }}
.stats {{ grid-area: stats; display: flex; gap: 12px; flex-wrap: wrap; }}
.stat {{ background: #fff; border-radius: 10px; padding: 10px 16px; min-width: 130px; box-shadow: 0 1px 2px #0001; }}
.stat b {{ display: block; font-size: 22px; color: {N}; }}
.stat span, .stat li {{ color: {M}; font-size: 13px; }}
.stat.money {{ border-left: 4px solid {A}; }}
.stat ul {{ list-style: none; margin: 2px 0 0; padding: 0; }} .stat li b {{ display: inline; font-size: 15px; }}
.viewer {{ grid-area: viewer; position: sticky; top: 12px; align-self: start; background: #000; border-radius: 12px;
  overflow: hidden; }}
.viewer video, .viewer img {{ width: 100%; display: block; max-height: 78vh; object-fit: contain; background: #000; }}
.viewer .time {{ color: #fff; padding: 8px 12px; font-variant-numeric: tabular-nums; background: {N}; }}
.docs {{ grid-area: docs; min-width: 0; }}
.docs section {{ background: #fff; border-radius: 12px; padding: 16px 20px; margin-bottom: 16px;
  box-shadow: 0 1px 2px #0001; }}
.docs h2 {{ margin: 0 0 8px; color: {N}; font-size: 18px; border-bottom: 2px solid {A}; padding-bottom: 4px; }}
.docs h3 {{ margin: 12px 0 4px; font-size: 14px; color: {N}; }}
.item {{ padding: 6px 0; border-bottom: 1px solid #eee7da; }}
.rule {{ color: {M}; font-size: 13px; }}
.tag {{ font-size: 12px; font-weight: 600; padding: 1px 8px; border-radius: 9px; }}
.tag.met {{ background: #e3f1e6; color: #22603a; }} .tag.todo {{ background: #fbe6dc; color: #a4461e; }}
.tag.unseen {{ background: #eceff4; color: #4a5568; }} .tag.paper {{ background: #f4ecdf; color: #6b4a1c; }}
button.t {{ border: 1px solid {A}; background: #fff; color: {N}; border-radius: 6px; padding: 0 6px; margin-left: 4px;
  cursor: pointer; font: inherit; font-size: 12px; }}
button.t:hover, button.t.on {{ background: {A}; color: {N}; }}
.table-wrap {{ overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; }} th, td {{ text-align: left; padding: 6px 8px;
  border-bottom: 1px solid #eee7da; }}
th {{ background: {N}; color: #fff; font-weight: 600; }}
footer {{ padding: 0 28px 28px; color: {M}; font-size: 13px; }}
ol.calls {{ list-style: none; margin: 8px 0 0; padding: 0; }}
.call {{ padding: 6px 10px; border-left: 3px solid {A}; margin-bottom: 6px; background: #fff; }}
.call.refused {{ border-left-color: #a4461e; background: #fbe6dc; }}
.call .when {{ color: {M}; font-size: 12px; font-variant-numeric: tabular-nums; margin-right: 6px; }}
.call .verdict {{ display: block; font-size: 13px; color: {M}; }}
.call.refused .verdict {{ color: #7d2f12; font-weight: 600; }}
.catch {{ padding: 8px 0; border-bottom: 1px solid #eee7da; }} .catch .next {{ color: #22603a; font-size: 13px; }}
details summary {{ cursor: pointer; color: {N}; font-weight: 600; }}
@media (max-width: 900px) {{
  header {{ padding: 14px 16px; }}
  .layout, .layout.single {{ grid-template-columns: minmax(0, 1fr); padding: 12px; gap: 12px; }}
  .layout {{ grid-template-areas: "viewer" "stats" "docs"; }}
  .layout.single {{ grid-template-areas: "stats" "docs"; }}
  .stats {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
  .stat {{ min-width: 0; padding: 8px 12px; }} .stat.wide {{ grid-column: 1 / -1; }}
  .viewer {{ position: static; }}
  button.t {{ min-height: 44px; min-width: 44px; margin: 4px 0 0 4px; }}
  footer {{ padding: 0 16px 16px; }}
}}
@media (max-width: 600px) {{ th, td {{ padding: 6px 4px; font-size: 13px; }} th {{ font-size: 12px; }} }}
"""

JS = """
const frames = JSON.parse(document.getElementById('frames').textContent);
const video = document.querySelector('video');
const still = document.getElementById('still');
const label = document.getElementById('time');
function clock(t) { t = Math.round(t); return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0'); }
function show(t, what) {
  const at = 'At ' + clock(t) + (what ? ': ' + what : '');
  if (video) {
    label.textContent = 'Jumping to ' + clock(t) + '\\u2026';
    video.addEventListener('seeked', () => { label.textContent = at; }, { once: true });
    const seek = () => { video.currentTime = t; video.play(); };
    if (video.readyState >= 1) seek(); else video.addEventListener('loadedmetadata', seek, { once: true });
  } else if (still) {
    let best = frames[0];
    for (const f of frames) if (Math.abs(f.t - t) < Math.abs(best.t - t)) best = f;
    still.src = best.file;
    still.alt = 'Frame at ' + clock(best.t) + (what ? ': ' + what : '');
    label.textContent = at;
  }
  document.querySelectorAll('button.t').forEach(b => b.classList.toggle('on', Number(b.dataset.t) === t));
}
document.querySelectorAll('button.t').forEach(b =>
  b.addEventListener('click', () => show(Number(b.dataset.t), b.dataset.what)));
"""


def _times(frames: list[float], what: str) -> str:
    return "".join(
        f'<button class="t" data-t="{t:g}" data-what="{esc(what)}" title="show this moment">{clock(t)}</button>'
        for t in frames
    )


def _call_detail(entry: Json) -> str:
    """What Ember asked for, in plain words, with frame times as clickable chips."""
    a, tool = entry.get("args") or {}, entry["tool"]
    if tool == "add_item":
        status = (
            f' <span class="tag {STATUS[a["status"]][1]}">{esc(STATUS[a["status"]][0])}</span>'
            if a.get("status") in STATUS
            else ""
        )
        where = f"{DOC_NAMES.get(a.get('doc', ''), a.get('doc', ''))} &middot; {esc(a.get('section', ''))}"
        return (
            f"{where}: &ldquo;{esc(a.get('text', ''))}&rdquo;{status}{_times(a.get('frames', []), a.get('text', ''))}"
        )
    if tool == "find_rules":
        return f"topic &ldquo;{esc(a.get('topic', ''))}&rdquo;"
    if tool == "find_observations":
        return esc(" ".join(str(a[k]) for k in ("kind", "room") if a.get(k))) or "everything"
    if tool == "look_closer" and "t" in a:
        return f"{_times([float(a['t'])], str(a.get('question', '')))} &ldquo;{esc(a.get('question', ''))}&rdquo;"
    if tool == "clean_quote":
        return esc(", ".join(f"{v} {k}" for k, v in a.items()))
    if tool == "send_to_review":
        return f"&ldquo;{esc(a.get('text', ''))}&rdquo;"
    return ""


def _call(entry: Json) -> str:
    refused = not entry["ok"]
    verdict = f"Refused: {entry.get('error')}" if refused else (entry.get("note") or "Accepted")
    return (
        f'<li class="call{" refused" if refused else ""}">'
        f'<span class="when">{float(entry.get("elapsed", 0)):.0f}s</span>'
        f"<b>{esc(TOOL_LABELS.get(entry['tool'], entry['tool']))}</b> {_call_detail(entry)}"
        f'<span class="verdict">{esc(verdict)}</span></li>'
    )


def _next_after(trace: list[Json], i: int) -> str:
    """What happened after a refused line: the fixed line in the same place, or the review list."""
    bad = trace[i].get("args") or {}
    for later in trace[i + 1 : i + 12]:
        a = later.get("args") or {}
        if (
            later["ok"]
            and later["tool"] == "add_item"
            and (a.get("doc"), a.get("section"))
            == (
                bad.get("doc"),
                bad.get("section"),
            )
        ):
            return f"Fixed: &ldquo;{esc(a.get('text', ''))}&rdquo;"
        if later["ok"] and later["tool"] == "send_to_review":
            return f"Sent to the host's review list: &ldquo;{esc(a.get('text', ''))}&rdquo;"
    return ""


def _catches(trace: list[Json]) -> str:
    rows = []
    for i, e in enumerate(trace):
        if not e["ok"]:
            nxt = _next_after(trace, i)
            rows.append(
                f'<div class="catch"><b>{esc(TOOL_LABELS.get(e["tool"], e["tool"]))}</b> {_call_detail(e)}'
                f'<div class="rule">Refused: {esc(e.get("error"))}</div>'
                + (f'<div class="next">{nxt}</div>' if nxt else "")
                + "</div>"
            )
    if not rows:
        return "<p>No claim was refused in this run: every line had its evidence the first time.</p>"
    return "".join(rows)


def _rule(rule: Json | None) -> str:
    if not rule:
        return ""
    where = f"{rule['source']} {rule.get('section', '')}".strip()
    return f'<div class="rule">{esc(rule["requirement"])} &ldquo;{esc(rule["quote"])}&rdquo; ({esc(where)})</div>'


def _stat(value: str, label: str, css: str = "") -> str:
    return f'<div class="stat {css}"><b>{esc(value)}</b><span>{esc(label)}</span></div>'


def _sections(items: list[Json]) -> dict[str, list[Json]]:
    out: dict[str, list[Json]] = {}
    for i in items:
        out.setdefault(i["section"], []).append(i)
    return out


def run_page(run: Path, record: Json, manifest: Manifest, rules: dict[str, Json], back: str | None = None) -> str:
    """The demo page for one finished run (record is the run's docs.json). back: link to the portfolio page."""
    docs, quote = record["docs"], record["quote"]
    steps = record.get("step_costs") or {}
    cost = float(record["cost_usd"])
    has_video = (run / VIDEO_NAME).is_file()
    first = manifest["frames"][0] if manifest["frames"] else None
    viewer = (
        f'<video src="{VIDEO_NAME}" controls playsinline preload="metadata"></video>'
        if has_video
        else f'<img id="still" src="{esc(first["file"]) if first else ""}" '
        f'alt="Frame at {clock(first["t"]) if first else "0:00"}">'
    )
    stats = [
        _stat(f"${cost:.4f}", "Muse Ember cost of this pack", "money wide"),
        _stat(
            str(record.get("frames", len(manifest["frames"]))),
            f"frames read, from {clock(manifest['duration'])} of video",
        ),
        _stat(str(record.get("observations", "")), "things seen in the video"),
        _stat(str(sum(len(v) for v in docs.values())), "lines in the pack, each checked"),
        _stat(str(record.get("refusals", 0)), "claims the checks refused"),
    ]
    if steps:
        lines = "".join(f"<li>{esc(STEP_NAMES.get(str(k), k))} <b>${float(v):.4f}</b></li>" for k, v in steps.items())
        stats.append(f'<div class="stat wide"><span>Cost by step</span><ul>{lines}</ul></div>')
    spent_all = float(record.get("spent_all_runs_usd", cost))
    if spent_all > cost + 1e-9:
        stats.append(_stat(f"${spent_all:.4f}", "spent on this property across all runs", "wide"))
    permit = "".join(
        f'<h3><span class="tag {STATUS[st][1]}">{esc(STATUS[st][0])}</span></h3>'
        + "".join(
            f'<div class="item">{esc(i["text"])}'
            f"{_times(i['frames'], i['text'])}" + _rule(rules.get(i.get("rule_id") or "")) + "</div>"
            for i in docs["permit"]
            if i["status"] == st
        )
        for st in STATUS
        if any(i["status"] == st for i in docs["permit"])
    )

    def plain(doc: str) -> str:
        return "".join(
            f"<h3>{esc(section)}</h3>"
            + "".join(f'<div class="item">{esc(i["text"])}{_times(i["frames"], i["text"])}</div>' for i in items)
            for section, items in _sections(docs[doc]).items()
        )

    labels = {"bedroom": "Bedrooms", "bed": "Beds to make", "bathroom": "Bathrooms", "kitchen": "Kitchens"}
    rows = f"<tr><td>Base visit</td><td>1</td><td>{quote['assumptions']['base']}</td></tr>" + "".join(
        f"<tr><td>{labels[k]}</td><td>{quote['counts'][k]}</td><td>{quote['assumptions'][k]}</td></tr>" for k in labels
    )
    head = "<tr><th>Item</th><th>Count</th><th>Minutes each</th></tr>"
    quote_html = (
        f'<div class="table-wrap"><table>\n{head}{rows}</table></div>\n'
        f"<p>Estimated time per turnover: <b>{quote['minutes']} minutes</b>.</p>"
        if any(quote["counts"].values())
        else f"<p>{NOT_QUOTED}</p>"
    )
    review = "".join(f'<div class="item">{esc(t)}</div>' for t in record.get("review", []))
    trace = record.get("trace") or []
    steps_used = max((int(e.get("step", 0)) for e in trace), default=0)
    elapsed = max((float(e.get("elapsed", 0)) for e in trace), default=0.0)
    frame_list = [{"t": f["t"], "file": f["file"]} for f in manifest["frames"]]
    back_link = f'<a href="{esc(back)}">All properties</a>' if back else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WalkProof: {esc(record["property"])}</title><style>{CSS}</style></head><body>
<header><h1>WalkProof</h1><span class="sub">Launch pack for {esc(record["property"])} &middot; one Ray-Ban Meta \
walk-through, Muse Ember as the agent</span>{back_link}</header>
<main class="layout"><div class="stats">{"".join(stats)}</div>
<div class="viewer">{viewer}<div class="time" id="time" aria-live="polite">Click any time to see that moment</div></div>
<div class="docs">
<section><h2>Caught by the checks</h2>{_catches(trace)}</section>
<section><h2>Permit and safety checklist</h2>{permit}</section>
<section><h2>Escape plan</h2>{plain("escape")}</section>
<section><h2>Listing pack</h2>{plain("listing")}</section>
<section><h2>Cleaning quote</h2>{quote_html}</section>
{f"<section><h2>For the host to check</h2>{review}</section>" if review else ""}
<section><h2>How Ember worked</h2><details open><summary>{len(trace)} tool calls in {steps_used} turns, \
{elapsed:.0f} seconds</summary><ol class="calls">{"".join(_call(e) for e in trace)}</ol></details></section>
</div></main>
<footer>Each line was accepted only after code checked it: a cited frame where the item itself was seen, \
or a rule quote found word for word in the section it names. The PDF version is pack.pdf in this folder.</footer>
<script type="application/json" id="frames">{script_json(frame_list)}</script><script>{JS}</script>
</body></html>"""


COST_NOTE = (
    "Muse Ember API cost only: Meta's measured token counts at list price ($0.10 per million input, "
    "$0.50 per million output tokens). No hosting or other costs."
)


def step_totals(records: list[Json]) -> dict[str, float]:
    """Total cost per step across runs, in pipeline order."""
    totals: dict[str, float] = {}
    for step in STEP_NAMES:
        values = [float((r.get("step_costs") or {}).get(step, 0.0)) for r in records]
        if any(values):
            totals[step] = sum(values)
    return totals


def cost_markdown(records: list[Json]) -> str:
    """The cost table for the README: per property, per step, and the total."""
    n = len(records)
    lines = [
        "| Property | Frames read | Lines in the pack | Claims refused | Cost of the pack |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {r['property']} | {r.get('frames', '')} | {sum(len(v) for v in r['docs'].values())} | "
        f"{r.get('refusals', 0)} | ${float(r['cost_usd']):.4f} |"
        for r in records
    ]
    total = sum(float(r["cost_usd"]) for r in records)
    lines += [
        f"| **Total for {n}** | | | | **${total:.4f}** |",
        "",
        "| Step | Average per property | Total |",
        "|---|---|---|",
    ]
    lines += [f"| {STEP_NAMES[k]} | ${v / n:.4f} | ${v:.4f} |" for k, v in step_totals(records).items()]
    return "\n".join([*lines, "", COST_NOTE, ""])


def portfolio_page(records: list[tuple[str, Json]]) -> str:
    """A table of several runs: the cost per property story. records: (link to the run's page, docs.json)."""
    rows, total = [], 0.0
    for link, r in records:
        total += float(r["cost_usd"])
        rows.append(
            f'<tr><td><a href="{esc(link)}">{esc(r["property"])}</a></td><td>{r.get("frames", "")}</td>'
            f"<td>{sum(len(v) for v in r['docs'].values())}</td><td>{r.get('refusals', 0)}</td>"
            f"<td>${float(r['cost_usd']):.4f}</td></tr>"
        )
    average = total / len(records) if records else 0.0
    n = max(len(records), 1)
    steps_rows = "".join(
        f"<tr><td>{esc(STEP_NAMES[k])}</td><td>${v / n:.4f}</td><td>${v:.4f}</td></tr>"
        for k, v in step_totals([r for _, r in records]).items()
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>WalkProof: portfolio</title>
<style>{CSS}</style></head><body>
<header><h1>WalkProof</h1><span class="sub">{len(records)} properties, one walk-through each</span></header>
<main class="layout single"><div class="stats">
{_stat(f"${average:.4f}", "average Muse Ember cost per property", "money wide")}
{_stat(f"${average * 1000:.2f}", "projected for 1,000 properties", "money")}
{_stat(f"${total:.4f}", f"total for these {len(records)} properties")}</div>
<div class="docs"><section><div class="table-wrap"><table>
<tr><th>Property</th><th title="frames read">Frames</th><th title="lines in the pack, each checked">Lines</th>\
<th title="claims the checks refused">Refused</th><th title="Muse Ember cost of the pack">Cost</th></tr>
{"".join(rows)}</table></div></section>
<section><h2>Cost by step</h2><div class="table-wrap"><table>
<tr><th>Step</th><th>Average per property</th><th>Total for {len(records)}</th></tr>{steps_rows}
<tr><th>All steps</th><th>${average:.4f}</th><th>${total:.4f}</th></tr></table></div>
<p class="rule">{esc(COST_NOTE)}</p></section></div></main></body></html>"""


def write_run_page(run: Path, rules: list[Json], back: str | None = None) -> Path:
    record = json.loads((run / "docs.json").read_text())
    manifest = json.loads((run / "manifest.json").read_text())
    page = run / "index.html"
    page.write_text(run_page(run, record, manifest, {r["id"]: r for r in rules}, back))
    return page


def write_portfolio(runs: list[Path], out: Path) -> Path:
    """The portfolio page, and each run page rewritten with a link back to it."""
    records = []
    for r in runs:
        records.append((os.path.relpath(r / "index.html", out.parent), json.loads((r / "docs.json").read_text())))
        if (r / "rules.json").is_file():
            write_run_page(r, json.loads((r / "rules.json").read_text()), os.path.relpath(out, r))
    out.write_text(portfolio_page(records))
    (out.parent / "costs.md").write_text(cost_markdown([r for _, r in records]))  # for the README
    return out
