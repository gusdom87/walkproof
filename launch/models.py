"""Shapes of the data that flows through the pipeline (plain JSON, typed for the checker)."""

from typing import Any, NotRequired, Protocol, TypedDict

Json = dict[str, Any]


class Frame(TypedDict):
    file: str  # relative to the run folder
    t: float  # seconds into the walk-through


class AudioChunk(TypedDict):
    file: str
    start: float


class Manifest(TypedDict):
    video: str
    duration: float
    every: float
    frames: list[Frame]
    audio: list[AudioChunk]


class TranscriptLine(TypedDict):
    t: float
    text: str


class Observation(TypedDict):
    t: float
    room: str
    kind: str
    label: str


class Survey(TypedDict):
    observations: list[Observation]
    dropped: int


class RuleCard(TypedDict):
    id: str
    source: str
    topic: str
    section: str
    requirement: str
    quote: str


class DocItem(TypedDict):
    section: str
    text: str
    frames: list[float]
    rule_id: str | None
    status: str | None


class CleanQuote(TypedDict):
    counts: dict[str, int]
    minutes: int
    assumptions: dict[str, int]


class TraceEntry(TypedDict):
    step: int
    tool: str
    text: str  # one readable line: what Ember asked for and what the checks said
    ok: bool
    error: str | None
    args: dict[str, Any]  # the arguments that matter for reading (doc, text, frames, topic, t, question...)
    note: str | None  # the result in a few words: "3 found", the closer look's answer, "105 minutes"
    elapsed: float  # seconds since the agent started


class ToolResult(TypedDict):
    ok: NotRequired[bool]
    error: NotRequired[str]


class Respond(Protocol):
    """The Ember call the pipeline depends on (ember.client.respond, or a fake in tests)."""

    def __call__(
        self,
        items: list[Json],
        *,
        purpose: str,
        max_output_tokens: int = ...,
        effort: str = ...,
        extra: Json | None = ...,
    ) -> Json: ...
