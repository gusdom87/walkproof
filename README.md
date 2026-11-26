# Launch Agent

One walk-through of a rental, filmed on Ray-Ban Meta glasses, goes in. Muse Ember reads the narration, looks at the frames, reads the city's rules and, working as an agent, fills four documents: a permit and safety checklist, an escape plan, a listing pack and a cleaning quote. Every line cites the moment in the video that shows it, and every requirement quotes the rule it comes from. Code checks both before a line is accepted.

Entry for the Muse Ember Hackathon (Meta with Cerebral Valley). Nothing private (door codes, guest data, API keys) goes in this repo.

## 1. Prerequisites
- Python 3.12, run through [uv](https://docs.astral.sh/uv/)
- [just](https://just.systems/), ffmpeg, Node.js 22 or newer
- Google Chrome or Microsoft Edge (prints the PDF). Without either, run `just setup-browser` after setup: it downloads the Chromium build that the bundled Playwright expects.
- Optional: poppler's `pdftotext`, for one test that reads the PDF back.

## 2. Setup
```
just setup            # Python environment (uv sync) and the PDF step's packages (npm ci in pdf/)
just setup-browser    # only without Chrome or Edge: the matching Chromium
```

## 3. Test
```
just test     # offline: unit tests plus an end-to-end run against a fake Meta server that builds a real PDF
just ci       # what CI runs: lint, format check, type check (pyright), tests
```

## 4. Run
Live runs call Muse Ember and need `MODEL_API_KEY` and a reconciled spend ledger (see Cost and trace).
```
just run-launch rules rules/sources/lockport-code.txt rules/sources/illinois-alarms.txt --out rules/lockport.json
just run-launch walk <walk.mp4> --rules rules/lockport.json --property "<unit>" --out runs/<unit>
```
`walk` samples the video (`launch/frames.py`), has Ember transcribe the narration and survey the frames (`launch/stages.py`), then runs the agent (`launch/agent.py`), where Ember fills the documents only through tools that check every claim against an observed frame or a real rule card. It renders one branded PDF (`launch/render.py`, kit in `pdf/`). Each step is cached in the run folder, so a re-run pays only for the agent.

Exit codes: 0 done; 2 input or video problem; 3 spend guard refused; 4 Muse Ember failed after retries; 5 PDF step failed; 6 the agent stopped before finishing. Messages start with `launch-agent:` and say what to fix.

## Cost and trace
`ember/client.py` sends every Muse Ember call, with reasoning effort `low` and a `max_output_tokens` cap. Before each call it has Meta count the request's input tokens, reserves the worst case and refuses if the total would pass `EMBER_CAP_USD` (at most $8.00). Rate limits, server errors and timeouts are retried up to three times with backoff, each try reserved on its own. Live calls also need a reconciliation less than 72 hours old: compare Meta's usage page with `just run spend`, then record it with `just run reconcile <meta-usd> "<what the page showed>"`. Every call is written to a private ledger (`private/ledger.jsonl`, never committed); images and audio appear there as hash and size, never as bytes, and the key never appears. `just run external <usd> "<note>"` records spend on the same Meta account made outside this client.

`just run export` builds the prompt and token trace from the private ledger into `private/trace-export.json` for review: every call's prompt (media as hash and size), model, output, usage and cost, with totals. Strings listed in `private/redact.txt` become `[redacted]`, and emails, phone numbers and possible codes are listed to check before the reviewed trace is published.
