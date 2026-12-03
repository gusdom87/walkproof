"""Build the prompt/token trace for the submission from the private ledger, for review.

Every call keeps its prompt (media as hash and size), model, output, usage and cost.
Strings listed in the redaction file (one per line, # for comments) become [redacted].
Emails, phone numbers and 4-8 digit numbers (possible door codes) are listed for a person
to check before anything is published. Rule-extraction calls are skipped by the scan: they
quote enacted law, full of section numbers and dates.
"""

import json
import re
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from . import client
from .client import Json

FLAGS = {
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "phone": re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b"),
    # 4-8 digits standing alone: not part of an id, hash, section number, money or a range
    "number": re.compile(r"(?<![\w$./-])\d{4,8}(?![\w%])(?![./-]\d)"),
}


def load_redactions(path: str | Path) -> list[str]:
    p = Path(path)
    if not p.exists():
        return []
    lines = [x.strip() for x in p.read_text().splitlines()]
    return sorted({x for x in lines if x and not x.startswith("#")}, key=len, reverse=True)


def _walk(v: Any, fn: Callable[[str], str]) -> Any:
    if isinstance(v, dict):
        return {k: _walk(x, fn) for k, x in v.items()}
    if isinstance(v, list):
        return [_walk(x, fn) for x in v]
    return fn(v) if isinstance(v, str) else v


def _strings(v: Any) -> list[str]:
    out = []
    _walk(v, lambda s: out.append(s) or s)
    return out


def build(entries: list[Json], redactions: Sequence[str] = ()) -> tuple[Json, list[Json]]:
    def redact(s: str) -> str:
        for r in redactions:
            s = s.replace(r, "[redacted]")
        return s

    reserves = {e["id"]: e for e in entries if e["event"] == "reserve"}
    done = {e["id"]: e for e in entries if e["event"] == "done"}
    calls, seen = [], {}
    for cid, r in reserves.items():
        d = done.get(cid, {})
        call = _walk(
            {
                "id": cid,
                "time": r.get("ts"),
                "purpose": r.get("purpose"),
                "model": r["request"].get("model"),
                "request": r["request"],
                "output_text": d.get("output_text"),
                "status": d.get("status"),
                "usage": d.get("usage"),
                "cost_usd": d.get("cost_usd", r["worst_case_usd"]),
                "finished": bool(d),
            },
            redact,
        )
        calls.append(call)
        if not str(call["purpose"]).startswith("rules:"):
            for text in _strings({"request": call["request"]["input"], "output": call["output_text"]}):
                if text.startswith("<") and "sha256:" in text:
                    continue  # media placeholder
                for kind, rx in FLAGS.items():
                    for m in rx.finditer(text):
                        key = (kind, m.group())
                        if key not in seen:
                            seen[key] = {
                                "call": cid,
                                "kind": kind,
                                "match": m.group(),
                                "times": 0,
                                "context": text[max(0, m.start() - 40) : m.end() + 40],
                            }
                        seen[key]["times"] += 1
    external = [
        _walk(
            {"time": e.get("ts"), "cost_usd": e["cost_usd"], "note": e.get("note")},
            redact,
        )
        for e in entries
        if e["event"] == "external"
    ]
    usage = [c["usage"] or {} for c in calls]
    summary = {
        "model": client.MODEL,
        "calls": len(calls),
        "input_tokens": sum(int(u.get("input_tokens", 0)) for u in usage),
        "output_tokens": sum(int(u.get("output_tokens", 0)) for u in usage),
        "api_cost_usd": round(sum(c["cost_usd"] for c in calls), 6),
        "external_cost_usd": round(sum(e["cost_usd"] for e in external), 6),
        "total_cost_usd": round(client.spent(entries), 6),
    }
    return {"summary": summary, "external_spend": external, "calls": calls}, list(seen.values())


def main(out: str | Path, redact_file: str | Path) -> list[Json]:
    trace, flags = build(client._read(), load_redactions(redact_file))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(trace, indent=2))
    s = trace["summary"]
    print(
        f"{s['calls']} calls, {s['input_tokens']} in / {s['output_tokens']} out tokens, "
        f"total ${s['total_cost_usd']:.4f} -> {out}"
    )
    print(f"{len(flags)} items to check before publishing" + (":" if flags else "."))
    for f in flags:
        print(f"  [{f['kind']}] {f['match']!r} x{f['times']}, first in call {f['call']}: ...{f['context']}...")
    return flags
