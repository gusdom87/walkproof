"""Muse Ember client with a hard spend guard and a full prompt/token trace.

Every call goes through `respond()`. Before sending, it has Meta count the request's
input tokens (POST /v1/responses/input_tokens: free, includes media, tools and the
previous_response_id history), reserves the worst case (110% of that count plus the
max_output_tokens cap, which includes reasoning, at the right pricing tier) and refuses
if the ledger total plus that worst case would pass the cap. If counting fails, the
call is refused. The raw ledger
(`private/ledger.jsonl`, never committed) records every call: one line when a
call is reserved, one when it finishes. A reserved call with no finish line (a crash)
stays counted at its worst case.
"""

import base64
import fcntl
import hashlib
import json
import math
import os
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

Json = dict[str, Any]

MODEL = "muse-ember-1.0"
REAL_URL = "https://api.meta.ai/v1/responses"
DEFAULT_LEDGER = Path(__file__).resolve().parent.parent / "private" / "ledger.jsonl"
RECONCILE_MAX_AGE_H = 72  # live calls need a recent check of the ledger against Meta's usage page
MAX_CAP_USD = 8.00  # Gus's standing budget for the hackathon (ends 2026-12-02); can be lowered, never raised
URL = os.environ.get("EMBER_URL", REAL_URL)
# A different ledger is allowed only against a test server: real spend has one ledger.
LEDGER = Path(os.environ["EMBER_LEDGER"]) if URL != REAL_URL and os.environ.get("EMBER_LEDGER") else DEFAULT_LEDGER

# USD per token, Meta pricing page (2026-11-25). Over 200K input the whole request reprices.
IN, CACHED, OUT = 0.10e-6, 0.004e-6, 0.50e-6
LONG_IN, LONG_OUT = 0.30e-6, 1.50e-6
LONG_CONTEXT = 200_000
MAX_ATTEMPTS = 3  # transient failures (429, 5xx, no answer) are retried with backoff
BACKOFF_S = 2.0
MAX_BACKOFF_S = 30.0
_sleep = time.sleep  # replaced in tests
COUNT_MARGIN = 1.10  # the count is not a billing figure; reserve above it


class BudgetError(Exception):
    """A call was refused before it could spend: cap, ledger, reconciliation or count."""


class EmberError(RuntimeError):
    """Meta's API did not answer usefully after the allowed attempts."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def cap_usd() -> float:
    raw = os.environ.get("EMBER_CAP_USD", str(MAX_CAP_USD))
    try:
        cap = float(raw)
    except ValueError:
        raise BudgetError(f"EMBER_CAP_USD is not a number: {raw!r}") from None
    if not math.isfinite(cap) or cap < 0:
        raise BudgetError(f"EMBER_CAP_USD must be a finite amount of 0 or more, got {raw!r}")
    return min(cap, MAX_CAP_USD)


def cost(usage: Json) -> float:
    i = int(usage.get("input_tokens", 0))
    o = int(usage.get("output_tokens", 0))
    if i > LONG_CONTEXT:
        return i * LONG_IN + o * LONG_OUT
    c = int((usage.get("input_tokens_details") or {}).get("cached_tokens", 0) or 0)
    return (i - c) * IN + c * CACHED + o * OUT


def worst_case(input_tokens: int, max_output_tokens: int) -> float:
    """Most a request can cost: padded input count plus the full output cap, at its tier."""
    padded = int(input_tokens * COUNT_MARGIN) + 50
    if padded > LONG_CONTEXT:
        return padded * LONG_IN + max_output_tokens * LONG_OUT
    return padded * IN + max_output_tokens * OUT


def spent(entries: list[Json] | None = None) -> float:
    """Money counted against the cap: actual cost of finished calls, worst case of unfinished ones."""
    entries = _read() if entries is None else entries
    reserved, done = {}, {}
    for e in entries:
        if e["event"] in ("reserve", "done"):
            (done if e["event"] == "done" else reserved)[e["id"]] = e
    for e in entries:
        for k in ("cost_usd", "worst_case_usd"):
            if k in e and not _valid_amount(e[k]):
                raise BudgetError(f"ledger entry {e.get('id')} has an invalid {k}: {e[k]!r}")
    total = sum(e["cost_usd"] for e in done.values())
    total += sum(e["worst_case_usd"] for k, e in reserved.items() if k not in done)
    return total + sum(e["cost_usd"] for e in entries if e["event"] == "external")


def costs_by_step(entries: list[Json]) -> dict[str, float]:
    """Cost of the calls in a slice of the ledger, by step (the purpose before its first colon)."""
    purposes = {e["id"]: str(e.get("purpose", "")) for e in entries if e.get("event") == "reserve"}
    out: dict[str, float] = {}
    for e in entries:
        if e.get("event") == "done" and e["id"] in purposes:
            step = purposes[e["id"]].split(":", 1)[0]
            out[step] = round(out.get(step, 0.0) + float(e["cost_usd"]), 6)
    return out


def ledger_size() -> int:
    return len(_read())


def _valid_amount(v: object) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def add_external(usd: str | float, note: str) -> float:
    """Record spend on the same Meta account made outside this client (it counts toward the cap)."""
    try:
        amount = float(usd)
    except (TypeError, ValueError):
        raise BudgetError(f"amount is not a number: {usd!r}") from None
    if not math.isfinite(amount) or not 0 < amount <= 10:
        raise BudgetError(f"amount must be more than 0 and at most 10 USD, got {usd!r}")
    if not str(note).strip():
        raise BudgetError("a note saying where the spend came from is required")
    with _locked():
        _append(
            {
                "event": "external",
                "id": "external",
                "ts": _now(),
                "cost_usd": amount,
                "note": str(note).strip(),
            }
        )
    return amount


def add_reconcile(meta_usd: str | float, note: str) -> float:
    """Record that the ledger was checked against Meta's usage page. The ledger must cover what Meta shows."""
    try:
        amount = float(meta_usd)
    except (TypeError, ValueError):
        raise BudgetError(f"amount is not a number: {meta_usd!r}") from None
    if not math.isfinite(amount) or not 0 <= amount <= 10:
        raise BudgetError(f"Meta's figure must be from 0 to 10 USD, got {meta_usd!r}")
    if not str(note).strip():
        raise BudgetError("a note saying what Meta's usage page showed is required")
    with _locked():
        total = spent()
        if total + 1e-9 < amount:
            raise BudgetError(
                f"Meta shows ${amount:.4f} but the ledger totals ${total:.4f}: "
                "record the difference with 'external' first"
            )
        _append(
            {
                "event": "reconcile",
                "id": "reconcile",
                "ts": _now(),
                "epoch": time.time(),
                "meta_usd": amount,
                "ledger_usd": round(total, 6),
                "note": str(note).strip(),
            }
        )
    return total


def require_reconciled(entries: list[Json]) -> None:
    """Live calls only from a ledger with a recent reconciliation (a fresh clone or an empty ledger is refused)."""
    checks = [e for e in entries if e.get("event") == "reconcile"]
    if not checks:
        raise BudgetError(
            f"no reconciliation in {LEDGER}: compare Meta's usage page with 'spend', then run 'reconcile'"
        )
    age_h = (time.time() - float(checks[-1]["epoch"])) / 3600
    if age_h > RECONCILE_MAX_AGE_H:
        raise BudgetError(
            f"the last reconciliation is {age_h:.0f} h old (limit {RECONCILE_MAX_AGE_H} h): reconcile again"
        )


def image_part(path: str | Path) -> Json:
    data = Path(path).read_bytes()
    mime = "image/png" if str(path).lower().endswith(".png") else "image/jpeg"
    return {
        "type": "input_image",
        "image_url": f"data:{mime};base64,{base64.b64encode(data).decode()}",
    }


def call(content: list[Json], **kw: Any) -> tuple[str, Json]:
    """Send one user message to Muse Ember. Returns (output_text, response_json)."""
    resp = respond([{"type": "message", "role": "user", "content": content}], **kw)
    return output_text(resp), resp


def respond(
    items: list[Json], *, purpose: str, max_output_tokens: int = 2000, effort: str = "low", extra: Json | None = None
) -> Json:
    """Send Responses input items; extra holds tools, previous_response_id, text format.

    With EMBER_REPLAY set to a recording, answers come from it instead (no key, no network, no spend).
    With EMBER_RECORD set, every live answer is also appended to that recording.
    """
    body = {
        "model": MODEL,
        "input": items,
        "reasoning": {"effort": effort},
        "max_output_tokens": max_output_tokens,
        **(extra or {}),
    }
    if os.environ.get("EMBER_REPLAY"):
        return replay(Path(os.environ["EMBER_REPLAY"]), purpose, body)
    key = os.environ.get("MODEL_API_KEY")
    if not key:
        raise BudgetError("MODEL_API_KEY is not set")
    if URL == REAL_URL and Path(LEDGER).resolve() != DEFAULT_LEDGER.resolve():
        raise BudgetError(f"real calls must use the one ledger {DEFAULT_LEDGER}, not {LEDGER}")
    if URL == REAL_URL:
        require_reconciled(_read())
    counted = count_tokens(body, key)
    if counted > LONG_CONTEXT:
        raise BudgetError(f"{counted} input tokens is over {LONG_CONTEXT}; split the request")
    worst = worst_case(counted, max_output_tokens)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        status, resp, err, retry_after = _attempt(body, key, purpose, counted, worst, attempt)
        if resp is not None:
            if os.environ.get("EMBER_RECORD"):
                _record(Path(os.environ["EMBER_RECORD"]), purpose, body, resp)
            return resp
        if not _transient(status) or attempt == MAX_ATTEMPTS:
            raise EmberError(f"Ember call failed after {attempt} attempt(s) ({status}): {err}", status)
        _sleep(_backoff(attempt, retry_after))
    raise AssertionError("unreachable")


def request_digest(body: Json) -> str:
    """A stable fingerprint of a request (media by hash, as in the ledger)."""
    return hashlib.sha256(json.dumps(_redact(body), sort_keys=True).encode()).hexdigest()


def _record(path: Path, purpose: str, body: Json, resp: Json) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked(), path.open("a") as f:
        f.write(json.dumps({"purpose": purpose, "digest": request_digest(body), "response": resp}) + "\n")


_replays: dict[Path, dict[str, list[Json]]] = {}


def replay(path: Path, purpose: str, body: Json) -> Json:
    """The recorded answer to exactly this request. A request that was not recorded fails loudly."""
    if path not in _replays:
        if not path.is_file():
            raise EmberError(f"replay recording not found: {path}")
        answers: dict[str, list[Json]] = {}
        for line in path.read_text().splitlines():
            if line.strip():
                entry = json.loads(line)
                answers.setdefault(entry["digest"], []).append(entry["response"])
        _replays[path] = answers
    queue = _replays[path].get(request_digest(body))
    if not queue:
        raise EmberError(f"replay: no recorded answer for this {purpose} request (the inputs or code changed)")
    return queue.pop(0)


def _attempt(
    body: Json, key: str, purpose: str, counted: int, worst: float, attempt: int
) -> tuple[int | None, Json | None, str | None, float | None]:
    """One reserved, recorded try. Each try is reserved against the cap on its own."""
    call_id = uuid.uuid4().hex[:12]
    with _locked():
        total = spent()
        if total + worst > cap_usd():
            raise BudgetError(
                f"refused: spent ${total:.4f} + worst case ${worst:.4f} would pass the ${cap_usd():.2f} cap"
            )
        _append(
            {
                "event": "reserve",
                "id": call_id,
                "ts": _now(),
                "purpose": purpose,
                "attempt": attempt,
                "request": _redact(body),
                "counted_input_tokens": counted,
                "worst_case_usd": worst,
            }
        )
    status, resp, err, retry_after = _post(URL, body, key, timeout=300)
    usage = (resp or {}).get("usage") or {}
    if resp is not None and _complete(usage):
        c = cost(usage)
    elif resp is not None:
        c = worst  # answered but usage missing: keep the reservation
    elif status is not None and 400 <= status < 500:
        c = 0.0  # refused before any work
    else:
        c = worst  # unknown outcome (5xx, timeout): count the worst case
    text = output_text(resp) if resp else None
    with _locked():
        _append(
            {
                "event": "done",
                "id": call_id,
                "ts": _now(),
                "status": status,
                "usage": usage,
                "cost_usd": c,
                "output_text": text,
                "error": err,
                **({"overrun": True} if c > worst else {}),
            }
        )
    return status, resp, err, retry_after


def _transient(status: int | None) -> bool:
    """Worth another try: rate limit, server error, or no answer at all."""
    return status is None or status == 429 or status >= 500


def _backoff(attempt: int, retry_after: float | None) -> float:
    if retry_after is not None:
        return min(max(retry_after, 0.0), MAX_BACKOFF_S)
    return min(BACKOFF_S * 2 ** (attempt - 1), MAX_BACKOFF_S)


def count_tokens(body: Json, key: str) -> int:
    """Meta's preflight count for exactly this request (free). Retries transient failures, then fails closed."""
    fields = ("model", "input", "tools", "previous_response_id", "text", "instructions")
    payload = {k: body[k] for k in fields if k in body}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        status, resp, err, retry_after = _post(URL + "/input_tokens", payload, key, timeout=60)
        n = (resp or {}).get("input_tokens")
        if isinstance(n, int) and n >= 0:
            return n
        if not _transient(status) or attempt == MAX_ATTEMPTS:
            raise BudgetError(f"could not count input tokens ({status}): {err or resp}")
        _sleep(_backoff(attempt, retry_after))
    raise AssertionError("unreachable")


def _post(url: str, body: Json, key: str, timeout: int) -> tuple[int | None, Json | None, str | None, float | None]:
    """POST JSON. Returns (status, json, error text, Retry-After seconds)."""
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read()), None, None
    except urllib.error.HTTPError as e:
        return e.code, None, e.read()[:2000].decode("utf-8", "replace"), _retry_after(e.headers.get("Retry-After"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        return None, None, str(e), None


def _retry_after(value: str | None) -> float | None:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _complete(usage: Json) -> bool:
    return all(isinstance(usage.get(k), int) and usage[k] >= 0 for k in ("input_tokens", "output_tokens"))


def output_text(resp: Json) -> str:
    parts = []
    for item in resp.get("output", []):
        if item.get("type") == "message":
            parts += [c.get("text", "") for c in item.get("content", []) if c.get("type") == "output_text"]
    return "".join(parts)


def _redact(body: Json) -> Json:
    """Keep prompts readable in the trace: media becomes its hash and size."""

    def walk(v: Any) -> Any:
        if isinstance(v, dict) and isinstance(v.get("data"), str) and "format" in v:  # input_audio
            raw = base64.b64decode(v["data"])
            return {
                **v,
                "data": f"<{v['format']} {len(raw)} bytes sha256:{hashlib.sha256(raw).hexdigest()[:16]}>",
            }
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str) and v.startswith("data:") and ";base64," in v:
            raw = base64.b64decode(v.split(",", 1)[1])
            return f"<{v[5 : v.index(';')]} {len(raw)} bytes sha256:{hashlib.sha256(raw).hexdigest()[:16]}>"
        return v

    return walk(body)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _read() -> list[Json]:
    if not LEDGER.exists():
        return []
    return [json.loads(line) for line in LEDGER.read_text().splitlines() if line.strip()]


def _append(entry: Json) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a") as f:
        f.write(json.dumps(entry) + "\n")


@contextmanager
def _locked() -> Iterator[None]:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
