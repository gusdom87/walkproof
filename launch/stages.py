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
from launch.models import Json, Manifest, Observation, Respond, RuleCard, TranscriptLine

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


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')).strip().lower()


def rule_cards(ordinance_text: str, source: str, *, respond: Respond = client.respond) -> tuple[list[RuleCard], int]:
    """Ember turns ordinance text into rule cards; code keeps only cards whose quote is really in the text."""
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
    text, cards, dropped = _norm(ordinance_text), [], 0
    for r in _json(resp)["rules"]:
        number = re.search(r"\d+(?:[./]\d+)+", r["section"])
        if (
            len(r["quote"].strip()) < 15
            or _norm(r["quote"]) not in text
            or not number
            or number.group() not in ordinance_text
        ):
            dropped += 1
            continue
        cards.append(
            {
                "id": f"R{len(cards) + 1}",
                "source": source,
                **{k: r[k].strip() for k in ("topic", "section", "requirement", "quote")},
            }
        )
    return cards, dropped
