"""The three reading steps before the agent: narration, frames, city rules.

Each step asks Muse Ember for schema-bound JSON, then code checks it:
- transcript lines get real times from the audio chunk offsets;
- an observation must cite a time that is one of the frames it was shown;
- a rule card's quote must appear word for word in the ordinance text.
Anything that fails a check is dropped and counted, never passed on.
"""

import base64
import json
import re
from pathlib import Path
from typing import Any

from ember import client
from launch.models import Frame, Json, Manifest, Observation, Respond, RuleCard, TranscriptLine

KINDS = [
    "bedroom",
    "bathroom",
    "kitchen",
    "living_area",
    "bed",
    "exit",
    "stairs",
    "smoke_detector",
    "co_detector",
    "extinguisher",
    "first_aid",
    "amenity",
    "appliance",
    "hazard",
    "other",
]
BATCH = 10
SLACK = 0.6


def _schema(name: str, schema: Json) -> Json:
    return {
        "text": {
            "format": {
                "type": "json_schema",
                "name": name,
                "schema": schema,
                "strict": True,
            }
        }
    }


def _json(resp: Json) -> Any:
    return json.loads(client.output_text(resp))


def transcribe(run_dir: str | Path, manifest: Manifest, *, respond: Respond = client.respond) -> list[TranscriptLine]:
    lines = []
    schema = {
        "type": "object",
        "properties": {
            "lines": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"t": {"type": "number"}, "text": {"type": "string"}},
                    "required": ["t", "text"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["lines"],
        "additionalProperties": False,
    }
    for chunk in manifest["audio"]:
        data = base64.b64encode((Path(run_dir) / chunk["file"]).read_bytes()).decode()
        seconds = min(60.0, manifest["duration"] - chunk["start"])
        content = [
            {
                "type": "input_text",
                "text": (
                    "Transcribe the speech. One line per sentence; t is seconds from the start of this clip. "
                    "Leave out silence and noise."
                ),
            },
            {"type": "input_audio", "input_audio": {"data": data, "format": "mp3"}},
        ]
        resp = respond(
            [{"type": "message", "role": "user", "content": content}],
            purpose=f"transcribe:{chunk['file']}",
            max_output_tokens=3000,
            extra=_schema("transcript", schema),
        )
        for line in _json(resp)["lines"]:
            if 0 <= line["t"] <= seconds + 1 and line["text"].strip():
                lines.append(
                    {
                        "t": round(chunk["start"] + line["t"], 1),
                        "text": line["text"].strip(),
                    }
                )
    return sorted(lines, key=lambda x: x["t"])


def survey(
    run_dir: str | Path, manifest: Manifest, transcript: list[TranscriptLine], *, respond: Respond = client.respond
) -> tuple[list[Observation], int]:
    """Ember looks at frames in batches and lists what is there. Returns (observations, dropped)."""
    schema = {
        "type": "object",
        "properties": {
            "observations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "t": {
                            "type": "number",
                            "description": "time label of the frame that shows it",
                        },
                        "room": {"type": "string"},
                        "kind": {"type": "string", "enum": KINDS},
                        "label": {
                            "type": "string",
                            "description": "what it is, a few words",
                        },
                    },
                    "required": ["t", "room", "kind", "label"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["observations"],
        "additionalProperties": False,
    }
    observations, dropped = [], 0
    frames = manifest["frames"]
    for i in range(0, len(frames), BATCH):
        batch = frames[i : i + BATCH]
        lo, hi = batch[0]["t"] - 5, batch[-1]["t"] + 5
        said = " ".join(f"[{x['t']}] {x['text']}" for x in transcript if lo <= x["t"] <= hi)
        content = [
            {
                "type": "input_text",
                "text": (
                    "Frames from a walk-through of a rental, each labelled with its time t. List what each frame shows "
                    "that matters for safety, permits, guests or cleaning: rooms, beds, exits, alarms, extinguishers, "
                    "amenities, appliances, hazards. Use the narration for room names. Only list what you can see. "
                    f"Narration: {said or '(none)'}"
                ),
            }
        ]
        for f in batch:
            content += [
                {"type": "input_text", "text": f"t={f['t']}"},
                client.image_part(Path(run_dir) / f["file"]),
            ]
        resp = respond(
            [{"type": "message", "role": "user", "content": content}],
            purpose=f"survey:{i // BATCH}",
            max_output_tokens=3000,
            extra=_schema("survey", schema),
        )
        times = [f["t"] for f in batch]
        for o in _json(resp)["observations"]:
            t = min(times, key=lambda x: abs(x - o["t"]))
            if abs(t - o["t"]) > SLACK or o["kind"] not in KINDS or not o["room"].strip() or not o["label"].strip():
                dropped += 1
                continue
            observations.append(
                {
                    "t": t,
                    "room": o["room"].strip(),
                    "kind": o["kind"],
                    "label": o["label"].strip(),
                }
            )
    return observations, dropped


def look_closer(
    run_dir: str | Path, frame: Frame, room_hint: str, question: str, *, respond: Respond = client.respond
) -> tuple[str, list[Observation]]:
    """Ember looks again at one frame at full size to answer the agent's question. Returns (answer, observations)."""
    schema = {
        "type": "object",
        "properties": {
            "answer": {"type": "string", "description": "a short, direct answer; say if the frame cannot tell"},
            "observations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "room": {"type": "string"},
                        "kind": {"type": "string", "enum": KINDS},
                        "label": {"type": "string"},
                    },
                    "required": ["room", "kind", "label"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["answer", "observations"],
        "additionalProperties": False,
    }
    content = [
        {
            "type": "input_text",
            "text": (
                f"One frame from a walk-through of a rental ({room_hint or 'room unknown'}). Question: {question}\n"
                "Answer only from what the frame shows. List any item the question is about that you can clearly see."
            ),
        },
        client.image_part(Path(run_dir) / frame["file"]),
    ]
    resp = respond(
        [{"type": "message", "role": "user", "content": content}],
        purpose=f"look:t={frame['t']}",
        max_output_tokens=1200,
        extra=_schema("look", schema),
    )
    data = _json(resp)
    seen = [
        Observation(t=frame["t"], room=str(o["room"]).strip(), kind=o["kind"], label=str(o["label"]).strip())
        for o in data["observations"]
        if o["kind"] in KINDS and str(o["room"]).strip() and str(o["label"]).strip()
    ]
    return str(data["answer"]).strip(), seen


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')).strip().lower()


# A section heading starts a line or a sentence: "§ 151.29", "Sec. 3.", "(425 ILCS 60/3)".
# A cross-reference inside a sentence ("as prescribed in § 151.36") does not.
HEADING = re.compile(
    r"(?:^|(?<=\n)|(?<=\.\s))[ \t]*(§\s*\d+(?:\.\d+)+|Sec\.\s*\d+(?:\.\d+)*\.|\(\d+\s+ILCS\s+\d+/\d+\))"
)
SECTION_NUMBER = re.compile(r"\d+(?:[./]\d+)+|\d+")


def sections(text: str) -> list[tuple[str, str]]:
    """(heading, section text) pairs. An ILCS heading and the "Sec." line right after it are one section."""
    marks = [(m.start(1), m.group(1)) for m in HEADING.finditer(text)]
    merged: list[tuple[int, str]] = []
    for start, heading in marks:
        if merged and "ILCS" in merged[-1][1] and start - merged[-1][0] < 80 and heading.startswith("Sec."):
            merged[-1] = (merged[-1][0], f"{merged[-1][1]} {heading}")
        else:
            merged.append((start, heading))
    ends = [start for start, _ in merged[1:]] + [len(text)]
    return [(heading, text[start:end]) for (start, heading), end in zip(merged, ends, strict=True)]


def quote_in_section(text: str, section: str, quote: str) -> bool:
    """True when the quote appears word for word inside the section the card names."""
    number = SECTION_NUMBER.search(section)
    if not number:
        return False
    wanted = _norm(quote)
    return any(
        re.search(rf"(?<![\d.]){re.escape(number.group())}(?![\d])", heading) and wanted in _norm(body)
        for heading, body in sections(text)
    )


def rule_cards(ordinance_text: str, source: str, *, respond: Respond = client.respond) -> tuple[list[RuleCard], int]:
    """Ember turns ordinance text into rule cards; code keeps only cards whose quote is word for word inside
    the section the card names."""
    schema = {
        "type": "object",
        "properties": {
            "rules": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "topic": {"type": "string"},
                        "section": {
                            "type": "string",
                            "description": "the section number as printed, e.g. § 151.29 or 425 ILCS 60/3",
                        },
                        "requirement": {
                            "type": "string",
                            "description": "what a host must do, one sentence",
                        },
                        "quote": {
                            "type": "string",
                            "description": "the exact words from the text, copied character for character",
                        },
                    },
                    "required": ["topic", "section", "requirement", "quote"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["rules"],
        "additionalProperties": False,
    }
    content = [
        {
            "type": "input_text",
            "text": (
                "From the legal text below, list every requirement that applies to someone renting out a home "
                "to guests: licences, registration, inspections, occupancy, smoke and carbon monoxide alarms, "
                "extinguishers, exits, parking, taxes. For each, copy the exact supporting words as the quote.\n\n"
                + ordinance_text
            ),
        }
    ]
    resp = respond(
        [{"type": "message", "role": "user", "content": content}],
        purpose=f"rules:{source}",
        max_output_tokens=6000,
        extra=_schema("rules", schema),
    )
    cards: list[RuleCard] = []
    dropped = 0
    for r in _json(resp)["rules"]:
        if len(r["quote"].strip()) < 15 or not quote_in_section(ordinance_text, r["section"], r["quote"]):
            dropped += 1
            continue
        cards.append(
            RuleCard(
                id=f"R{len(cards) + 1}",
                source=source,
                topic=str(r["topic"]).strip(),
                section=str(r["section"]).strip(),
                requirement=str(r["requirement"]).strip(),
                quote=str(r["quote"]).strip(),
            )
        )
    return cards, dropped
