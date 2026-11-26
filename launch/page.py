"""The demo page: the walk-through beside the four documents, every timestamp jumps to its moment.

One self-contained HTML file per run (inline CSS and JS, frames referenced relatively). Uses the real
video when the run folder has walk.mp4, else a frame viewer built from the sampled frames, so a
replayed sample works without shipping the video. A portfolio page compares several runs.
"""

import html
import json
from pathlib import Path
from typing import Any

from launch.models import Json, Manifest

BRAND = {"navy": "#101E3C", "amber": "#C7924B", "cream": "#F7F3EB", "text": "#1E2430", "muted": "#5B6475"}
STATUS = {
    "to_do": ("To do before inspection", "todo"),
    "not_seen": ("Not seen on the walk", "unseen"),
    "paperwork": ("Paperwork", "paper"),
    "met": ("Met", "met"),
}
STEP_NAMES = {"transcribe": "Narration", "survey": "Frame survey", "agent": "Agent", "rules": "Rule cards"}
VIDEO_NAME = "walk.mp4"


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def clock(t: float) -> str:
    t = round(t)
    return f"{t // 60}:{t % 60:02d}"


def script_json(value: Any) -> str:
    """JSON safe to place inside a <script> element."""
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


CSS = f"""
* {{ box-sizing: border-box; }}
body {{ margin: 0; font: 15px/1.5 -apple-system, "Segoe UI", Inter, Helvetica, Arial, sans-serif;
  color: {BRAND["text"]}; background: {BRAND["cream"]}; }}
header {{ background: {BRAND["navy"]}; color: #fff; padding: 18px 28px; display: flex; align-items: baseline; gap: 18px;
  flex-wrap: wrap; }}
header h1 {{ margin: 0; font-size: 22px; }} header .sub {{ opacity: .8; }}
.stats {{ display: flex; gap: 12px; padding: 16px 28px; flex-wrap: wrap; }}
.stat {{ background: #fff; border-radius: 10px; padding: 10px 16px; min-width: 130px; box-shadow: 0 1px 2px #0001; }}
.stat b {{ display: block; font-size: 22px; color: {BRAND["navy"]}; }} .stat span {{ color: {BRAND["muted"]};
  font-size: 13px; }}
.stat.money b {{ color: {BRAND["amber"]}; }}
main {{ display: grid; grid-template-columns: minmax(300px, 5fr) 7fr; gap: 20px; padding: 0 28px 28px; }}
.viewer {{ position: sticky; top: 12px; align-self: start; background: #000; border-radius: 12px; overflow: hidden; }}
.viewer video, .viewer img {{ width: 100%; display: block; max-height: 78vh; object-fit: contain; background: #000; }}
.viewer .time {{ color: #fff; padding: 8px 12px; font-variant-numeric: tabular-nums; background: {BRAND["navy"]}; }}
.docs section {{ background: #fff; border-radius: 12px; padding: 16px 20px; margin-bottom: 16px;
  box-shadow: 0 1px 2px #0001; }}
.docs h2 {{ margin: 0 0 8px; color: {BRAND["navy"]}; font-size: 18px; border-bottom: 2px solid {BRAND["amber"]};
  padding-bottom: 4px; }}
.docs h3 {{ margin: 12px 0 4px; font-size: 14px; color: {BRAND["navy"]}; }}
.item {{ padding: 6px 0; border-bottom: 1px solid #eee7da; }}
.rule {{ color: {BRAND["muted"]}; font-size: 13px; }}
.tag {{ font-size: 11px; font-weight: 600; padding: 1px 7px; border-radius: 9px; margin-right: 6px; }}
.tag.met {{ background: #e3f1e6; color: #22603a; }} .tag.todo {{ background: #fbe6dc; color: #a4461e; }}
.tag.unseen {{ background: #eceff4; color: #4a5568; }} .tag.paper {{ background: #f4ecdf; color: #7a5520; }}
button.t {{ border: 1px solid {BRAND["amber"]}; background: #fff; color: {BRAND["navy"]}; border-radius: 6px;
  padding: 0 6px; margin-left: 4px; cursor: pointer; font: inherit; font-size: 12px; }}
button.t:hover, button.t.on {{ background: {BRAND["amber"]}; color: #fff; }}
table {{ border-collapse: collapse; width: 100%; }} th, td {{ text-align: left; padding: 6px 8px;
  border-bottom: 1px solid #eee7da; }}
th {{ background: {BRAND["navy"]}; color: #fff; font-weight: 600; }}
footer {{ padding: 0 28px 28px; color: {BRAND["muted"]}; font-size: 13px; }}
@media (max-width: 900px) {{ main {{ grid-template-columns: 1fr; }} .viewer {{ position: static; }} }}
"""

JS = """
const frames = JSON.parse(document.getElementById('frames').textContent);
const video = document.querySelector('video');
const still = document.getElementById('still');
const label = document.getElementById('time');
function clock(t) { t = Math.round(t); return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0'); }
function show(t) {
  if (video) {
    const seek = () => { video.currentTime = t; video.play(); };
    if (video.readyState >= 1) seek(); else video.addEventListener('loadedmetadata', seek, { once: true });
  }
  else if (still) {
    let best = frames[0];
    for (const f of frames) if (Math.abs(f.t - t) < Math.abs(best.t - t)) best = f;
    still.src = best.file; still.alt = 'frame at ' + clock(best.t);
  }
  label.textContent = 'At ' + clock(t);
  document.querySelectorAll('button.t').forEach(b => b.classList.toggle('on', Number(b.dataset.t) === t));
}
document.querySelectorAll('button.t').forEach(b => b.addEventListener('click', () => show(Number(b.dataset.t))));
"""


def _times(frames: list[float]) -> str:
    return "".join(f'<button class="t" data-t="{t:g}" title="show this moment">{clock(t)}</button>' for t in frames)


def _rule(rule: Json | None) -> str:
    if not rule:
        return ""
    where = f"{rule['source']} {rule.get('section', '')}".strip()
    return f'<div class="rule">{esc(rule["requirement"])} &ldquo;{esc(rule["quote"])}&rdquo; ({esc(where)})</div>'


def _stat(value: str, label: str, css: str) -> str:
    return f'<div class="stat {css}"><b>{esc(value)}</b><span>{esc(label)}</span></div>'


def _sections(items: list[Json]) -> dict[str, list[Json]]:
    out: dict[str, list[Json]] = {}
    for i in items:
        out.setdefault(i["section"], []).append(i)
    return out


def run_page(run: Path, record: Json, manifest: Manifest, rules: dict[str, Json]) -> str:
    """The demo page for one finished run (record is the run's docs.json)."""
    docs, quote = record["docs"], record["quote"]
    steps = record.get("step_costs") or {}
    cost = float(record["cost_usd"])
    has_video = (run / VIDEO_NAME).is_file()
    first = manifest["frames"][0] if manifest["frames"] else None
    viewer = (
        f'<video src="{VIDEO_NAME}" controls playsinline preload="metadata"></video>'
        if has_video
        else f'<img id="still" src="{esc(first["file"]) if first else ""}" alt="walk-through frame">'
    )
    stats: list[tuple[str, str, str]] = [
        (f"${cost:.4f}", "Muse Ember cost of this pack", "money"),
        (f"{record.get('frames', len(manifest['frames']))}", f"frames from {clock(manifest['duration'])} of video", ""),
        (str(record.get("observations", "")), "things seen", ""),
        (str(sum(len(v) for v in docs.values())), "checked lines", ""),
        (str(record.get("refusals", 0)), "claims refused, then fixed", ""),
    ]
    stats += [(f"${float(v):.4f}", str(STEP_NAMES.get(str(k), k)), "") for k, v in steps.items()]
    spent_all = float(record.get("spent_all_runs_usd", cost))
    if spent_all > cost + 1e-9:
        stats.append((f"${spent_all:.4f}", "spent on this property across all runs", ""))
    permit = "".join(
        f'<h3><span class="tag {STATUS[st][1]}">{esc(STATUS[st][0])}</span></h3>'
        + "".join(
            f'<div class="item">{esc(i["text"])}'
            f"{_times(i['frames'])}" + _rule(rules.get(i.get("rule_id") or "")) + "</div>"
            for i in docs["permit"]
            if i["status"] == st
        )
        for st in STATUS
        if any(i["status"] == st for i in docs["permit"])
    )

    def plain(doc: str) -> str:
        return "".join(
            f"<h3>{esc(section)}</h3>"
            + "".join(f'<div class="item">{esc(i["text"])}{_times(i["frames"])}</div>' for i in items)
            for section, items in _sections(docs[doc]).items()
        )

    labels = {"bedroom": "Bedrooms", "bed": "Beds to make", "bathroom": "Bathrooms", "kitchen": "Kitchens"}
    rows = f"<tr><td>Base visit</td><td>1</td><td>{quote['assumptions']['base']}</td></tr>" + "".join(
        f"<tr><td>{labels[k]}</td><td>{quote['counts'][k]}</td><td>{quote['assumptions'][k]}</td></tr>" for k in labels
    )
    review = "".join(f'<div class="item">{esc(t)}</div>' for t in record.get("review", []))
    frame_list = [{"t": f["t"], "file": f["file"]} for f in manifest["frames"]]
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Launch Pack: {esc(record["property"])}</title><style>{CSS}</style></head><body>
<header><h1>Launch Pack</h1><span class="sub">{esc(record["property"])} &middot; one Ray-Ban Meta walk-through, \
Muse Ember as the agent</span></header>
<div class="stats">{"".join(_stat(*x) for x in stats)}</div>
<main><div class="viewer">{viewer}<div class="time" id="time">Click any time to see that moment</div></div>
<div class="docs">
<section><h2>Permit and safety checklist</h2>{permit}</section>
<section><h2>Escape plan</h2>{plain("escape")}</section>
<section><h2>Listing pack</h2>{plain("listing")}</section>
<section><h2>Cleaning quote</h2><table><tr><th>Item</th><th>Count</th><th>Minutes each</th></tr>{rows}</table>
<p>Estimated time per turnover: <b>{quote["minutes"]} minutes</b>.</p></section>
{f"<section><h2>For the host to check</h2>{review}</section>" if review else ""}
</div></main>
<footer>Every line was accepted only after code checked it against an observed frame or a word-for-word rule quote.\
 The PDF version is pack.pdf in this folder.</footer>
<script type="application/json" id="frames">{script_json(frame_list)}</script><script>{JS}</script>
</body></html>"""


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
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Launch Agent: portfolio</title>
<style>{CSS}</style></head><body>
<header><h1>Launch Agent</h1><span class="sub">{len(records)} properties, one walk-through each</span></header>
<div class="stats"><div class="stat money"><b>${average:.4f}</b><span>average Muse Ember cost per property</span></div>
<div class="stat money"><b>${average * 1000:.2f}</b><span>projected for 1,000 properties</span></div>
<div class="stat"><b>${total:.4f}</b><span>total for these runs</span></div></div>
<main style="grid-template-columns: 1fr"><div class="docs"><section><table>
<tr><th>Property</th><th>Frames</th><th>Checked lines</th><th>Refusals fixed</th><th>Cost</th></tr>{"".join(rows)}
</table></section></div></main></body></html>"""


def write_run_page(run: Path, rules: list[Json]) -> Path:
    record = json.loads((run / "docs.json").read_text())
    manifest = json.loads((run / "manifest.json").read_text())
    page = run / "index.html"
    page.write_text(run_page(run, record, manifest, {r["id"]: r for r in rules}))
    return page


def write_portfolio(runs: list[Path], out: Path) -> Path:
    records = [
        (str((r / "index.html").relative_to(out.parent)), json.loads((r / "docs.json").read_text())) for r in runs
    ]
    out.write_text(portfolio_page(records))
    return out
