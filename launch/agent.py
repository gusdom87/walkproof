"""The Launch Agent loop: Muse Ember calls tools; code checks every claim before it lands in a document.

Inputs: the survey (observations Ember made from the frames, each tied to a frame time) and the
city's rule cards (each with a quote checked word for word against the ordinance text).
Ember fills four documents only through `add_item` and `clean_quote`. A claim without a frame
that shows it, or a requirement without a real rule card, is refused with the reason, so Ember
can fix it. Whatever Ember gives up on goes to the review list.
"""

import json

from ember import client

DOCS = {
    "permit": "Permit and safety checklist",
    "escape": "Escape plan",
    "listing": "Listing pack",
}
STATUSES = ("met", "to_do", "not_seen", "paperwork")
MAX_STEPS = 40
TIME_SLACK = 0.6  # seconds between a cited time and a sampled frame

# Clean-quote assumptions (minutes); shown on the quote so Gus can change them.
CLEAN_MINUTES = {"base": 30, "bedroom": 20, "bathroom": 25, "kitchen": 25, "bed": 5}

TOOLS = [
    {
        "type": "function",
        "name": "find_observations",
        "description": "Search what the walk-through showed. Returns observations with their frame time t (seconds).",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "description": "Optional kind filter, e.g. smoke_detector, exit, bed",
                },
                "room": {"type": "string", "description": "Optional room filter"},
            },
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "find_rules",
        "description": "Search the city's short-term-rental and safety rules. Returns rule cards with id, requirement and exact quote.",
        "parameters": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "A word or two, e.g. smoke, occupancy, license",
                }
            },
            "required": ["topic"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "add_item",
        "description": (
            "Add one line to a document. Every line needs evidence: frames (times t of observations that show it). "
            "A permit line needs rule_id and status: met (frames show it), to_do (rule needs something the walk "
            "shows is missing or wrong), not_seen (the walk does not show it either way; no frames needed) or "
            "paperwork (a filing, fee, tax or registration a walk cannot show; no frames needed)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "doc": {"type": "string", "enum": list(DOCS)},
                "section": {
                    "type": "string",
                    "description": "Heading, e.g. a room name or 'Smoke alarms'",
                },
                "text": {"type": "string", "description": "The line, one sentence"},
                "frames": {"type": "array", "items": {"type": "number"}},
                "rule_id": {"type": "string"},
                "status": {"type": "string", "enum": list(STATUSES)},
            },
            "required": ["doc", "section", "text", "frames"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "clean_quote",
        "description": "Make the cleaning quote. Give the counts you saw; code checks them against the observations and does the maths.",
        "parameters": {
            "type": "object",
            "properties": {
                "bedrooms": {"type": "integer"},
                "beds": {"type": "integer"},
                "bathrooms": {"type": "integer"},
                "kitchens": {"type": "integer"},
            },
            "required": ["bedrooms", "beds", "bathrooms", "kitchens"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "send_to_review",
        "description": "Use when something matters but you cannot prove it from the walk. Gus checks these by hand.",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "finish",
        "description": "Call once every document is complete.",
        "parameters": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]

INSTRUCTIONS = """You are the Launch Agent. A host walked a rental wearing camera glasses and talked.
From the observations and the city rules, fill four documents using the tools:
1. permit: go through the city rules (search them with find_rules). Add one line per requirement that applies to the host of this home, with its rule_id and status. Skip rules that are tenant duties, hotel front-desk rules or about how inspectors work. Put filings, fees, taxes and registrations under status paperwork.
2. escape: per room, the exits, then where the extinguisher and alarms are.
3. listing: amenities and room-by-room facts guests care about, plus a short photo shot list.
4. clean_quote: the counts of bedrooms, beds, bathrooms and kitchens.
Only state what an observation shows, and cite its frame times. If a tool refuses a line, fix it or send it to review.
Never invent rules, quotes, measurements or prices. Call finish when done."""


class Session:
    def __init__(self, survey, rules, frame_times):
        self.obs = survey
        self.rules = {r["id"]: r for r in rules}
        self.frame_times = sorted(frame_times)
        self.docs = {d: [] for d in DOCS}
        self.review = []
        self.quote = None
        self.refusals = 0
        self.done = False

    # -- tools --------------------------------------------------------------
    def find_observations(self, kind=None, room=None):
        hits = [
            o
            for o in self.obs
            if (not kind or o["kind"] == kind)
            and (not room or room.lower() in o["room"].lower())
        ]
        return {"observations": hits[:60], "total": len(hits)}

    def find_rules(self, topic):
        words = topic.lower().split()
        hits = [
            r
            for r in self.rules.values()
            if any(w in (r["requirement"] + " " + r["topic"]).lower() for w in words)
        ]
        return {"rules": hits or list(self.rules.values())[:30]}

    def add_item(self, doc, section, text, frames, rule_id=None, status=None):
        text, section = text.strip(), section.strip()
        if doc not in DOCS:
            return self._refuse(f"doc must be one of {list(DOCS)}")
        if not text or len(text) > 300 or not section:
            return self._refuse(
                "section and text are required; text at most 300 characters"
            )
        if doc == "permit":
            if rule_id not in self.rules:
                return self._refuse(
                    f"rule_id {rule_id!r} is not a city rule; use find_rules"
                )
            if status not in STATUSES:
                return self._refuse(f"status must be one of {list(STATUSES)}")
        cited = []
        for t in frames:
            frame = self._frame(t)
            if frame is None:
                return self._refuse(
                    f"no frame at t={t}; cite times returned by find_observations"
                )
            if not any(abs(o["t"] - frame) <= TIME_SLACK for o in self.obs):
                return self._refuse(f"nothing was observed at t={t}")
            cited.append(frame)
        needs_frames = doc != "permit" or status in ("met", "to_do")
        if needs_frames and not cited:
            return self._refuse("this line needs at least one frame that shows it")
        if any(i["text"].lower() == text.lower() for i in self.docs[doc]):
            return self._refuse("already added")
        self.docs[doc].append(
            {
                "section": section,
                "text": text,
                "frames": cited,
                "rule_id": rule_id,
                "status": status,
            }
        )
        return {"ok": True}

    def clean_quote(self, bedrooms, beds, bathrooms, kitchens):
        seen = {
            k: len({o["room"] for o in self.obs if o["kind"] == k})
            for k in ("bedroom", "bathroom", "kitchen")
        }
        seen["bed"] = sum(1 for o in self.obs if o["kind"] == "bed")
        given = {
            "bedroom": bedrooms,
            "bathroom": bathrooms,
            "kitchen": kitchens,
            "bed": beds,
        }
        wrong = {
            k: {"given": v, "observed": seen[k]}
            for k, v in given.items()
            if v != seen[k]
        }
        if wrong:
            return self._refuse(
                f"counts do not match the observations: {json.dumps(wrong)}"
            )
        minutes = CLEAN_MINUTES["base"] + sum(
            CLEAN_MINUTES[k] * v for k, v in given.items()
        )
        self.quote = {
            "counts": given,
            "minutes": minutes,
            "assumptions": dict(CLEAN_MINUTES),
        }
        return {"ok": True, "minutes": minutes}

    def send_to_review(self, text):
        self.review.append(text.strip())
        return {"ok": True}

    def finish(self):
        missing = [d for d, items in self.docs.items() if not items] + (
            [] if self.quote else ["clean_quote"]
        )
        if missing:
            return self._refuse(f"not finished: nothing yet in {missing}")
        self.done = True
        return {"ok": True}

    # -- plumbing -----------------------------------------------------------
    def dispatch(self, name, args):
        if name not in {t["name"] for t in TOOLS}:
            return self._refuse(f"unknown tool {name}")
        try:
            return getattr(self, name)(**args)
        except TypeError as e:
            return self._refuse(f"bad arguments: {e}")

    def _frame(self, t):
        try:
            t = float(t)
        except (TypeError, ValueError):
            return None
        best = min(self.frame_times, key=lambda f: abs(f - t), default=None)
        return best if best is not None and abs(best - t) <= TIME_SLACK else None

    def _refuse(self, why):
        self.refusals += 1
        return {"ok": False, "error": why}


def run(session, *, respond=client.respond, max_steps=MAX_STEPS):
    """Drive Ember through the tools until it calls finish (or runs out of steps)."""
    context = json.dumps(
        {
            "rooms": sorted({o["room"] for o in session.obs}),
            "observation_count": len(session.obs),
            "rule_count": len(session.rules),
        }
    )
    items = [
        {"type": "message", "role": "system", "content": INSTRUCTIONS},
        {
            "type": "message",
            "role": "user",
            "content": f"Walk-through summary: {context}. Start.",
        },
    ]
    resp = respond(
        items, purpose="agent:start", extra={"tools": TOOLS}, max_output_tokens=4000
    )
    for step in range(max_steps):
        calls = [i for i in resp.get("output", []) if i.get("type") == "function_call"]
        if not calls or session.done:
            break
        outputs = []
        for c in calls:
            try:
                args = json.loads(c.get("arguments") or "{}")
            except json.JSONDecodeError:
                result = session._refuse("arguments were not valid JSON")
            else:
                result = session.dispatch(c["name"], args)
            outputs.append(
                {
                    "type": "function_call_output",
                    "call_id": c["call_id"],
                    "output": json.dumps(result),
                }
            )
        if session.done:
            break
        resp = respond(
            outputs,
            purpose=f"agent:step{step + 1}",
            extra={"tools": TOOLS, "previous_response_id": resp["id"]},
            max_output_tokens=4000,
        )
    return session
