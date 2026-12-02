"""The WalkProof agent loop: Muse Ember calls tools; code checks every claim before it lands in a document.

Inputs: the survey (observations Ember made from the frames, each tied to a frame time) and the
city's rule cards (each with a quote checked word for word against the ordinance text).
Ember fills four documents only through `add_item` and `clean_quote`. A claim without a frame
that shows it, or a requirement without a real rule card, is refused with the reason, so Ember
can fix it. Whatever Ember gives up on goes to the review list.
"""

import json
import time
from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any

from ember import client
from launch.models import CleanQuote, DocItem, Json, Observation, Respond, RuleCard, TraceEntry

DOCS = {
    "permit": "Permit and safety checklist",
    "escape": "Escape plan",
    "listing": "Listing pack",
}
STATUSES = ("met", "to_do", "not_seen", "paperwork")
MAX_STEPS = 40
TIME_SLACK = 0.6  # seconds between a cited time and a sampled frame
MAX_TEXT = 300
MAX_LOOKS = 8  # closer looks are paid Ember calls; bounded per run

# A "met" requirement must cite a frame where the kind of thing it requires was observed. First match wins:
# carbon monoxide comes before smoke because the CO law mentions combined smoke detectors.
RULE_EVIDENCE: tuple[tuple[tuple[str, ...], frozenset[str]], ...] = (
    (("carbon monoxide", "co alarm", "co detector"), frozenset({"co_detector"})),
    (("smoke",), frozenset({"smoke_detector"})),
    (("extinguisher",), frozenset({"extinguisher"})),
    (("exit", "egress", "escape"), frozenset({"exit", "stairs"})),
    (("sleeping room", "bedroom", "occupan"), frozenset({"bedroom", "bed"})),
)
# Rules about who must install, test, maintain or inform: a photo of a detector never proves them.
DUTY_TOPICS = ("responsib", "maintenance", "written information")
ESCAPE_KINDS = frozenset({"exit", "stairs", "extinguisher", "smoke_detector", "co_detector", "first_aid"})


def needed_kinds(rule: RuleCard) -> frozenset[str]:
    """Observation kinds that can prove a rule is met; empty when a walk cannot show it (taxes, filings)."""
    text = f"{rule['topic']} {rule['requirement']}".lower()
    if any(w in rule["topic"].lower() for w in DUTY_TOPICS):
        return frozenset()  # who installs, tests or tells the tenant is a duty, not something a frame shows
    return next((kinds for words, kinds in RULE_EVIDENCE if any(w in text for w in words)), frozenset())


# Clean-quote assumptions (minutes); printed on the quote so the host can adjust them.
CLEAN_MINUTES = {"base": 30, "bedroom": 20, "bathroom": 25, "kitchen": 25, "bed": 5}


def _tool(name: str, description: str, properties: Json, required: list[str] | None = None) -> Json:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties,
            **({"required": required} if required else {}),
            "additionalProperties": False,
        },
    }


TOOLS: list[Json] = [
    _tool(
        "find_observations",
        "Search what the walk-through showed. Returns observations with their frame time t (seconds).",
        {
            "kind": {"type": "string", "description": "Optional kind filter, e.g. smoke_detector, exit, bed"},
            "room": {"type": "string", "description": "Optional room filter"},
        },
    ),
    _tool(
        "find_rules",
        "Search the city's short-term-rental and safety rules. "
        "Returns rule cards with id, requirement and exact quote.",
        {"topic": {"type": "string", "description": "A word or two, e.g. smoke, occupancy, license"}},
        ["topic"],
    ),
    _tool(
        "add_item",
        "Add one line to a document. Every line needs evidence: frames (times t of observations that show it). "
        "A permit line needs rule_id and status: met (frames where the required item itself was observed, "
        "e.g. a smoke alarm for a smoke-alarm rule), to_do (rule needs something the walk "
        "shows is missing or wrong), not_seen (the walk does not show it either way; no frames needed) or "
        "paperwork (a filing, fee, tax or registration a walk cannot show; no frames needed).",
        {
            "doc": {"type": "string", "enum": list(DOCS)},
            "section": {"type": "string", "description": "Heading, e.g. a room name or 'Smoke alarms'"},
            "text": {"type": "string", "description": "The line, one sentence"},
            "frames": {"type": "array", "items": {"type": "number"}},
            "rule_id": {"type": "string"},
            "status": {"type": "string", "enum": list(STATUSES)},
        },
        ["doc", "section", "text", "frames"],
    ),
    _tool(
        "look_closer",
        "Look again at one frame at full size and ask a question about it (e.g. 'is the ceiling device a smoke "
        "alarm or a CO alarm?'). Items it confirms become observations at that time, which you can then cite. "
        "Use it when a frame is unclear, before claiming something; it costs a call, so use it only when needed.",
        {
            "t": {"type": "number", "description": "the frame time to look at"},
            "question": {"type": "string", "description": "one short question"},
        },
        ["t", "question"],
    ),
    _tool(
        "clean_quote",
        "Make the cleaning quote. Give the counts you saw; "
        "code checks them against the observations and does the maths.",
        {k: {"type": "integer"} for k in ("bedrooms", "beds", "bathrooms", "kitchens")},
        ["bedrooms", "beds", "bathrooms", "kitchens"],
    ),
    _tool(
        "send_to_review",
        "Use when something matters but you cannot prove it from the walk. The host checks these by hand.",
        {"text": {"type": "string"}},
        ["text"],
    ),
    _tool("finish", "Call once every document is complete.", {}),
]

INSTRUCTIONS = """You are WalkProof. A host walked a rental wearing camera glasses and talked.
From the observations and the city rules, fill four documents using the tools:
1. permit: go through the city rules (search them with find_rules). Add one line per requirement that applies \
to the host of this home, with its rule_id and status. Skip rules that are tenant duties, hotel front-desk rules \
or about how inspectors work. Put filings, fees, taxes and registrations under status paperwork.
2. escape: per room, the exits, then where the extinguisher and alarms are.
3. listing: amenities and room-by-room facts guests care about, plus a short photo shot list.
4. clean_quote: the counts of bedrooms, beds, bathrooms and kitchens. Count each physical bed, bathroom and kitchen \
once, even when many frames show it (a studio with one queen bed has beds=1).
If a frame is unclear (which device is on the ceiling, is that an exit), call look_closer before claiming it.
Only state what an observation shows, and cite its frame times. A met requirement must cite a frame where that very \
item was observed; escape lines must cite exits, stairs, extinguishers or alarms.
If a tool refuses a line, fix it or send it to review.
Never invent rules, quotes, measurements or prices. Call finish when done."""


class Session:
    """The documents being built, and the checks every tool call must pass."""

    def __init__(
        self,
        survey: list[Observation],
        rules: Iterable[RuleCard],
        frame_times: Iterable[float],
        looker: Callable[[float, str], tuple[str, list[Observation]]] | None = None,
    ) -> None:
        self.obs = list(survey)
        self.looker = looker
        self.looks = 0
        self.trace: list[TraceEntry] = []
        self.rules: dict[str, RuleCard] = {r["id"]: r for r in rules}
        self.frame_times = sorted(frame_times)
        self.docs: dict[str, list[DocItem]] = {d: [] for d in DOCS}
        self.review: list[str] = []
        self.quote: CleanQuote | None = None
        self.refusals = 0
        self.done = False

    # -- tools --------------------------------------------------------------
    def find_observations(self, kind: str | None = None, room: str | None = None) -> Json:
        hits = [
            o for o in self.obs if (not kind or o["kind"] == kind) and (not room or room.lower() in o["room"].lower())
        ]
        return {"observations": hits[:60], "total": len(hits)}

    def find_rules(self, topic: str) -> Json:
        words = topic.lower().split()
        hits = [r for r in self.rules.values() if any(w in f"{r['requirement']} {r['topic']}".lower() for w in words)]
        return {"rules": hits or list(self.rules.values())[:30]}

    def add_item(
        self,
        doc: str,
        section: str,
        text: str,
        frames: list[float],
        *,
        rule_id: str | None = None,
        status: str | None = None,
    ) -> Json:
        text, section = text.strip(), section.strip()
        problem, cited = self._check_item(doc, section, text, frames, rule_id, status)
        if problem:
            return self._refuse(problem)
        self.docs[doc].append({"section": section, "text": text, "frames": cited, "rule_id": rule_id, "status": status})
        return {"ok": True}

    def clean_quote(self, bedrooms: int, beds: int, bathrooms: int, kitchens: int) -> Json:
        # Count physical things, not sightings: the same bed seen in many frames is one bed. A count is accepted
        # between "most seen at once" (a bed in a single frame) and "every sighting"; rooms the same way, by room name.
        bounds: dict[str, tuple[int, int]] = {}
        for k in ("bedroom", "bathroom", "kitchen"):
            rooms = len({o["room"] for o in self.obs if o["kind"] == k})
            bounds[k] = (1 if rooms else 0, rooms)
        beds_seen = [o for o in self.obs if o["kind"] == "bed"]
        at_once = Counter(round(o["t"] / TIME_SLACK) for o in beds_seen)
        bounds["bed"] = (max(at_once.values(), default=0), len(beds_seen))
        given = {"bedroom": bedrooms, "bathroom": bathrooms, "kitchen": kitchens, "bed": beds}
        wrong = {
            k: {"given": v, "observed": bounds[k][1], "allowed": f"{bounds[k][0]} to {bounds[k][1]}"}
            for k, v in given.items()
            if not bounds[k][0] <= v <= bounds[k][1]
        }
        if wrong:
            return self._refuse(
                f"counts do not match the observations: {json.dumps(wrong)}. "
                "Count each physical bed, room and kitchen once, even when several frames show it."
            )
        minutes = CLEAN_MINUTES["base"] + sum(CLEAN_MINUTES[k] * v for k, v in given.items())
        self.quote = {"counts": given, "minutes": minutes, "assumptions": dict(CLEAN_MINUTES)}
        return {"ok": True, "minutes": minutes}

    def look_closer(self, t: float, question: str) -> Json:
        frame = self._frame(t)
        if frame is None:
            return self._refuse(f"no frame at t={t}; look at a time returned by find_observations")
        if self.looker is None:
            return self._refuse("closer looks are not available in this run")
        if self.looks >= MAX_LOOKS:
            return self._refuse(f"no closer looks left (limit {MAX_LOOKS} per run)")
        self.looks += 1
        answer, seen = self.looker(frame, question.strip())
        self.obs += seen
        return {"ok": True, "t": frame, "answer": answer, "added": [f"{o['kind']}: {o['label']}" for o in seen]}

    def send_to_review(self, text: str) -> Json:
        self.review.append(text.strip())
        return {"ok": True}

    def finish(self) -> Json:
        missing = [d for d, items in self.docs.items() if not items] + ([] if self.quote else ["clean_quote"])
        if missing:
            return self._refuse(f"not finished: nothing yet in {missing}")
        self.done = True
        return {"ok": True}

    # -- plumbing -----------------------------------------------------------
    def dispatch(self, name: str, args: dict[str, Any]) -> Json:
        if name not in {t["name"] for t in TOOLS}:
            return self._refuse(f"unknown tool {name}")
        try:
            return getattr(self, name)(**args)
        except TypeError as e:
            return self._refuse(f"bad arguments: {e}")

    def _check_item(
        self, doc: str, section: str, text: str, frames: list[float], rule_id: str | None, status: str | None
    ) -> tuple[str | None, list[float]]:
        """The reason a line is refused (or None), and the frame times it cites."""
        if doc not in DOCS:
            return f"doc must be one of {list(DOCS)}", []
        if not text or len(text) > MAX_TEXT or not section:
            return f"section and text are required; text at most {MAX_TEXT} characters", []
        if doc == "permit" and rule_id not in self.rules:
            return f"rule_id {rule_id!r} is not a city rule; use find_rules", []
        if doc == "permit" and status not in STATUSES:
            return f"status must be one of {list(STATUSES)}", []
        cited: list[float] = []
        for t in frames:
            frame = self._frame(t)
            if frame is None:
                return f"no frame at t={t}; cite times returned by find_observations", []
            if not any(abs(o["t"] - frame) <= TIME_SLACK for o in self.obs):
                return f"nothing was observed at t={t}", []
            cited.append(frame)
        needs_frames = doc != "permit" or status in ("met", "to_do")
        if needs_frames and not cited:
            return "this line needs at least one frame that shows it", []
        shown = {o["kind"] for o in self.obs if any(abs(o["t"] - f) <= TIME_SLACK for f in cited)}
        if doc == "permit" and status == "met":
            kinds = needed_kinds(self.rules[rule_id or ""])
            if not kinds:
                return f"rule {rule_id} is not something a walk can show; use status paperwork or not_seen", []
            if not kinds & shown:
                return (
                    f"the cited frames show no {sorted(kinds)} (they show {sorted(shown)}); "
                    "cite a frame where it was observed, or use not_seen"
                ), []
        if doc == "escape" and not ESCAPE_KINDS & shown:
            return (
                f"escape lines need a frame showing one of {sorted(ESCAPE_KINDS)} (cited frames show {sorted(shown)})",
                [],
            )
        if any(i["text"].lower() == text.lower() for i in self.docs[doc]):
            return "already added", []
        return None, cited

    def _frame(self, t: object) -> float | None:
        try:
            value = float(t)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        best = min(self.frame_times, key=lambda f: abs(f - value), default=None)
        return best if best is not None and abs(best - value) <= TIME_SLACK else None

    def _refuse(self, why: str) -> Json:
        self.refusals += 1
        return {"ok": False, "error": why}


def summarize_args(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """The arguments worth showing a reader, in a stable order."""
    if name == "clean_quote":
        return dict(args)
    keys = ("doc", "section", "status", "rule_id", "topic", "kind", "room", "t", "question", "text", "frames")
    return {k: args[k] for k in keys if args.get(k) not in (None, "", [])}


def result_note(name: str, result: Json) -> str | None:
    """The result in a few words, for accepted calls."""
    if not result.get("ok", True):
        return None
    if name in ("find_rules", "find_observations"):
        return f"{len(result.get('rules', result.get('observations', [])))} found"
    if name == "look_closer":
        added = ", ".join(result.get("added", [])) or "nothing new"
        return f"{result.get('answer', '')} (added: {added})"
    if name == "clean_quote":
        return f"{result.get('minutes')} minutes per turnover"
    return None


def describe_call(name: str, args: dict[str, Any], result: Json) -> str:
    """One readable line per tool call: what Ember asked for, and what the checks said."""
    shown = summarize_args(name, args)
    if "text" in shown:
        text = str(shown["text"])
        shown["text"] = text if len(text) <= 70 else text[:67] + "..."
    note = result_note(name, result)
    verdict = f"REFUSED: {result.get('error')}" if not result.get("ok", True) else (note or "accepted")
    inner = ", ".join(f"{k}={v!r}" for k, v in shown.items())
    return f"{name}({inner}) -> {verdict}"


def run(
    session: Session,
    *,
    respond: Respond = client.respond,
    max_steps: int = MAX_STEPS,
    log: Callable[[str], None] | None = None,
) -> Session:
    """Drive Ember through the tools until it calls finish (or runs out of steps). log gets one line per call."""
    context = json.dumps(
        {
            "rooms": sorted({o["room"] for o in session.obs}),
            "observation_count": len(session.obs),
            "rule_count": len(session.rules),
        }
    )
    items: list[Json] = [
        {"type": "message", "role": "system", "content": INSTRUCTIONS},
        {"type": "message", "role": "user", "content": f"Walk-through summary: {context}. Start."},
    ]
    started = time.monotonic()
    resp = respond(items, purpose="agent:start", extra={"tools": TOOLS}, max_output_tokens=4000)
    for step in range(max_steps):
        calls = [i for i in resp.get("output", []) if i.get("type") == "function_call"]
        if not calls or session.done:
            break
        outputs: list[Json] = []
        for c in calls:
            try:
                args = json.loads(c.get("arguments") or "{}")
            except json.JSONDecodeError:
                result = session._refuse("arguments were not valid JSON")
            else:
                args = args if isinstance(args, dict) else {}
                result = session.dispatch(c["name"], args)
                line = describe_call(c["name"], args, result)
                session.trace.append(
                    {
                        "step": step + 1,
                        "tool": c["name"],
                        "text": line,
                        "ok": bool(result.get("ok", True)),
                        "error": result.get("error"),
                        "args": summarize_args(c["name"], args),
                        "note": result_note(c["name"], result),
                        "elapsed": round(time.monotonic() - started, 1),
                    }
                )
                if log:
                    log(f"  agent step {step + 1}: {line}")
            outputs.append({"type": "function_call_output", "call_id": c["call_id"], "output": json.dumps(result)})
        if session.done:
            break
        resp = respond(
            outputs,
            purpose=f"agent:step{step + 1}",
            extra={"tools": TOOLS, "previous_response_id": resp["id"]},
            max_output_tokens=4000,
        )
    return session
