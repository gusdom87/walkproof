"""A stand-in for api.meta.ai/v1/responses that answers like Ember would, for end-to-end tests."""

import json
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import ClassVar

LAW = (
    "Sec. 5.2. Every dwelling unit shall have an approved smoke detector installed in each sleeping room. "
    "Sec. 5.3. A carbon monoxide alarm shall be installed within fifteen feet of every room used for sleeping."
)


def text_reply(obj, rid):
    return {
        "id": rid,
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": json.dumps(obj)}],
            }
        ],
        "usage": {"input_tokens": 2000, "output_tokens": 300},
    }


class Handler(BaseHTTPRequestHandler):
    state: ClassVar[dict] = {"n": 0, "times": {}}

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/input_tokens"):
            return self._send(
                {
                    "object": "response.input_tokens",
                    "input_tokens": len(json.dumps(body)) // 4,
                }
            )
        st = Handler.state
        st["n"] += 1
        rid = f"resp{st['n']}"
        fmt = ((body.get("text") or {}).get("format") or {}).get("name")
        if fmt == "transcript":
            out = text_reply(
                {
                    "lines": [
                        {"t": 1, "text": "This is the bedroom."},
                        {"t": 12, "text": "Kitchen is here."},
                    ]
                },
                rid,
            )
        elif fmt == "rules":
            out = text_reply(
                {
                    "rules": [
                        {
                            "topic": "smoke",
                            "section": "Sec. 5.2",
                            "requirement": "A smoke alarm in every bedroom",
                            "quote": "an approved smoke detector installed in each sleeping room",
                        },
                        {
                            "topic": "carbon monoxide",
                            "section": "Sec. 5.3",
                            "requirement": "A CO alarm within 15 feet of bedrooms",
                            "quote": "A carbon monoxide alarm shall be installed within fifteen feet",
                        },
                    ]
                },
                rid,
            )
        elif fmt == "look":
            out = text_reply(
                {
                    "answer": "Yes, a ceiling smoke alarm.",
                    "observations": [{"room": "Bedroom", "kind": "smoke_detector", "label": "ceiling smoke alarm"}],
                },
                rid,
            )
        elif fmt == "survey":
            times = [
                float(x)
                for x in re.findall(
                    r"^t=([0-9.]+)$",
                    "\n".join(p.get("text", "") for p in body["input"][0]["content"]),
                    re.MULTILINE,
                )
            ]
            plan = [
                ("Bedroom", "bedroom", "bedroom"),
                ("Bedroom", "bed", "queen bed"),
                ("Bedroom", "smoke_detector", "ceiling smoke alarm"),
                ("Bedroom", "exit", "egress window"),
                ("Bathroom", "bathroom", "full bath"),
                ("Kitchen", "kitchen", "kitchen"),
                ("Kitchen", "extinguisher", "extinguisher by the stove"),
            ]
            obs = [
                {"t": times[i % len(times)], "room": r, "kind": k, "label": label}
                for i, (r, k, label) in enumerate(plan)
            ]
            st["times"] = {o["kind"]: o["t"] for o in obs}
            out = text_reply({"observations": obs}, rid)
        elif body.get("tools"):
            t = st["times"]
            if "previous_response_id" not in body:
                calls = [
                    (
                        "add_item",
                        {
                            "doc": "listing",
                            "section": "Kitchen",
                            "text": "Dishwasher.",
                            "frames": [],
                        },
                    ),  # refused
                    (
                        "add_item",
                        {
                            "doc": "permit",
                            "section": "Smoke alarms",
                            "text": "Smoke alarm on the bedroom ceiling.",
                            "frames": [t["smoke_detector"]],
                            "rule_id": "R1",
                            "status": "met",
                        },
                    ),
                    (
                        "add_item",
                        {
                            "doc": "permit",
                            "section": "CO alarms",
                            "text": "No CO alarm seen near the bedroom.",
                            "frames": [],
                            "rule_id": "R2",
                            "status": "not_seen",
                        },
                    ),
                    (
                        "add_item",
                        {
                            "doc": "escape",
                            "section": "Bedroom",
                            "text": "Egress window.",
                            "frames": [t["exit"]],
                        },
                    ),
                    (
                        "add_item",
                        {
                            "doc": "escape",
                            "section": "Kitchen",
                            "text": "Extinguisher by the stove.",
                            "frames": [t["extinguisher"]],
                        },
                    ),
                    (
                        "add_item",
                        {
                            "doc": "listing",
                            "section": "Bedroom",
                            "text": "Queen bed.",
                            "frames": [t["bed"]],
                        },
                    ),
                    (
                        "clean_quote",
                        {"bedrooms": 1, "beds": 1, "bathrooms": 1, "kitchens": 1},
                    ),
                    ("send_to_review", {"text": "Dishwasher mentioned but not seen."}),
                    ("look_closer", {"t": t["smoke_detector"], "question": "Is the ceiling device a smoke alarm?"}),
                ]
            else:
                calls = [("finish", {})]
            out = {
                "id": rid,
                "output": [
                    {
                        "type": "function_call",
                        "name": n,
                        "call_id": f"{rid}c{i}",
                        "arguments": json.dumps(a),
                    }
                    for i, (n, a) in enumerate(calls)
                ],
                "usage": {"input_tokens": 3000, "output_tokens": 400},
            }
        else:
            out = text_reply({}, rid)
        self._send(out)

    def _send(self, out):
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def serve():
    server = HTTPServer(("127.0.0.1", 0), Handler)
    return server
