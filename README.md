# WalkProof

**One walk-through of a rental, filmed on a phone, becomes four launch documents for a few cents, with proof for every line.**

A note on the footage: the walks in this project were filmed on a phone, not on glasses. The author's Ray-Ban Meta glasses, the ideal hands-free way to film a walk, failed before filming and are in for warranty replacement, so a phone did the job instead. WalkProof does not care which camera you carry: glasses when you have them, any phone when you don't.

Inspection apps find defects; WalkProof gets a property legally ready to rent.

The host walks the home and talks. Muse Ember reads the narration, looks at the frames, reads the city's rules and, working as an agent, fills:

1. **Permit and safety checklist**: every requirement from the city code and state law that applies to the home, marked *met*, *to do before inspection*, *not seen* or *paperwork*, each with the rule quoted word for word.
2. **Escape plan**: exits, extinguishers and alarms, room by room.
3. **Listing pack**: amenities and room-by-room facts, with a photo shot list.
4. **Cleaning quote**: beds, baths and kitchens counted, with time per turnover.

Every line cites the moments in the video that show it. Code refuses any line that cites a frame where nothing was observed, a rule that does not exist, or counts that do not match what was seen; Muse Ember then fixes the line or sends it to the host's review list. The output is a branded PDF with evidence grids and a demo page where every cited time jumps to that moment in the walk-through.

Entry for the Muse Ember Hackathon (Meta with Cerebral Valley). Demo city: Lockport, Illinois.

## Quick start

**Prerequisites:** Python 3.12 via [uv](https://docs.astral.sh/uv/), [just](https://just.systems/), ffmpeg, Node.js 22 or newer, and Google Chrome or Microsoft Edge (prints the PDF; without either, run `just setup-browser` after setup). Optional: poppler's `pdftotext` for one test.

```
just setup    # Python environment (uv sync) and the PDF step's packages (npm ci in pdf/)
just demo     # replay a recorded run end to end: no API key, no network, no spend
just test     # offline tests, including an end-to-end run against a fake Meta server that prints a real PDF
just ci       # what CI runs: lint, format check, type check (pyright), tests
```

`just demo` writes `runs/demo/pack.pdf` and `runs/demo/index.html`. Open the page from disk, or run `just serve` to host `runs/` at http://127.0.0.1:8765/ with video seeking (a plain static server without byte-range support cannot jump the video). It replays the recorded Muse Ember answers through the same pipeline a live run uses; a request that was not recorded fails rather than being guessed.

## Live run

Live runs call Muse Ember and need `MODEL_API_KEY` and a reconciled spend ledger (see [Cost and safety](#cost-and-safety)).

```
just walkproof rules rules/sources/lockport-code.txt rules/sources/illinois-alarms.txt --out rules/lockport.json
just walkproof walk walk.mp4 --rules rules/lockport.json --property "Unit 2" --out runs/unit-2
just walkproof portfolio runs/unit-* --out runs/index.html     # several properties: cost per property and per step, and the total
```

Each step is cached in the run folder, so a re-run pays only for what changed. With `EMBER_RECORD=<file>` set, a live run also records its answers; `just walkproof sample <run> --rules ... --recording ... --out samples/<name>` packages it for replay.

## How it works

```mermaid
flowchart LR
    V["Walk-through<br/>video + narration<br/>(phone or glasses)"] --> F["frames.py (ffmpeg)<br/>a frame every 2 s,<br/>still stretches dropped,<br/>audio in 60 s chunks"]
    F --> T["Muse Ember<br/>transcribe narration"]
    F --> S["Muse Ember<br/>survey frames"]
    T --> S
    L["City code and<br/>state law text"] --> R["Muse Ember<br/>rule cards"]
    R --> CR{"quote and section<br/>word for word<br/>in the law?"}
    S --> CS{"cited frame<br/>was in the batch?"}
    CR --> A["Muse Ember agent<br/>tool calls"]
    CS --> A
    A <--> K{"code checks each call:<br/>frame observed?<br/>real rule card?<br/>counts match?"}
    K --> P["Branded PDF<br/>with evidence grids"]
    K --> D["Demo page<br/>cost per step"]
```

- **Plain code first.** ffmpeg keeps at most one frame every 2 seconds and drops frames that barely change, so Muse Ember only reads what matters. Images go in at 768 px.
- **Schema-bound reading.** Narration, frame survey and rule extraction use structured output (JSON schema). Code then drops anything unproven: transcript lines outside the clip, observations citing a frame the model was not shown, rule cards whose quote or section number is not in the source text.
- **Agent with checked tools.** The agent works through `find_observations`, `find_rules`, `look_closer`, `add_item`, `clean_quote`, `send_to_review` and `finish` (Responses API tool calling, turns chained with `previous_response_id`). `look_closer` sends one frame back to Muse Ember at full size with the agent's question; items it confirms become observations the agent can cite. Each call is validated, and refusals go back with the reason so the agent can fix the line. Every call is recorded: the demo page shows "Caught by the checks" (what was refused, why, and what happened next) and "How Ember worked" (every tool call in order, with clickable frame times), and `trace.csv` holds one row per call.
- **Output.** `launch/render.py` writes the pack in Markdown for the PDF kit in `pdf/` (brand, fonts and print stylesheet), which prints it with the local Chrome. `launch/page.py` writes the demo page.

### How it uses Muse Ember

| Capability | Where |
|---|---|
| Audio input (narration transcript, timestamped) | `launch/stages.py` `transcribe` |
| Image input, 10 frames per request | `launch/stages.py` `survey` |
| Long-document extraction with structured output | `launch/stages.py` `rule_cards` |
| Tool calling over many turns | `launch/agent.py` |
| Agent-requested vision sub-calls (`look_closer`) | `launch/stages.py` `look_closer` |
| Token counting before every call | `ember/client.py` `count_tokens` |

All calls use `muse-ember-1.0` with reasoning effort `low` and a `max_output_tokens` cap. No other AI model is used at runtime.

## Sample output

Demo page for one walk-through (Lockport, Unit 2S), replayed offline from the recorded run:

- Demo page: `samples/demo/rendered/index.html`
- Screenshot (full page): `docs/shots/desktop.png`
- Sample launch pack (PDF): `samples/demo/rendered/pack.pdf`
- All five walks: the cost table below (each walk's full output stays private: it shows the apartments in detail)

Real Muse Ember cost, list price, from the spend ledger:

| Property | Frames | Lines in pack | Claims refused | Cost |
|---|---|---|---|---|
| Lockport, Unit 2S | 105 | 56 | 3 | $0.0403 |
| Lockport, Unit 2N (studio) | 103 | 54 | 0 | $0.0138 |
| Lockport, Unit 1N | 116 | 52 | 4 | $0.0399 |
| Lockport, Unit 1S | 142 | 53 | 2 | $0.0159 |
| **Four walks** | | | | **$0.1098** |
| Lockport building, shared hallway | 32 | 53 | 0 | $0.0203 |

Per step, average per property (five walks): narration $0.0009, frame survey $0.0098, agent $0.0144, closer looks $0.0010.

The shared-hallway walk of the building shows a ceiling smoke detector (0:02, 0:29) and a combined smoke/CO unit (0:29), so those lines read *met*, with R19 (smoke detectors on the ceiling) and R37 (combined smoke/CO unit) as the proof; the four unit walks show no alarm on camera, so their packs list the alarms as *to do before inspection* instead of guessing that they are there. A *met* line needs a cited frame that shows the item; that path is covered by the offline end-to-end test.

The spend ledger reads $0.2853 in total. The difference is earlier runs and cut-off attempts, which are not part of the five-property table.

## Cost and safety

- **Spend guard** (`ember/client.py`): before each call, Meta's token-count endpoint measures the exact request (media, tools and history included). The client reserves 110% of that count plus the full output cap at the right pricing tier, and refuses if the ledger total would pass `EMBER_CAP_USD` (at most $8.00). A failed count refuses the call. A response without usage keeps its full reservation.
- **Retries:** rate limits, server errors and timeouts are retried up to three times with backoff (or the server's Retry-After). Each try is reserved on its own, and a try with an unknown outcome stays counted at its worst case.
- **Reconciliation:** live calls need the ledger to have been checked against Meta's usage page within the last 72 hours: `just run spend`, then `just run reconcile <meta-usd> "<what the page showed>"`. Spend on the same account made elsewhere is added with `just run external <usd> "<note>"`.
- **Usage proof for the judges:** `trace/ember-trace.json` is the full prompt and token trace of every Muse Ember call made for this project (256 calls, 4,428,552 input and 207,662 output tokens, $0.2853 in total, all on `muse-ember-1.0`), exported with `just run export`, with one spoken first name redacted.
- **Trace:** every call is written to a private ledger (`private/ledger.jsonl`, never committed; images and audio appear as hash and size, the key never). `just run export` builds the prompt and token trace for review: each call's prompt, model, output, usage and cost, with totals. Strings listed in `private/redact.txt` become `[redacted]`, and emails, phone numbers and possible codes are flagged.

## Project layout

```
ember/     Muse Ember client: token-count preflight, spend guard, retries, record and replay, trace export
launch/    the pipeline: frames, reading steps, agent, PDF, demo page, command line
pdf/       PDF kit: Markdown to branded PDF via local Chrome (brand, OFL fonts, stylesheet)
rules/     law text (Lockport, Illinois) and the checked rule cards made from it
tests/     offline tests and a fake Meta server
```

Exit codes: 0 done; 2 input or video problem; 3 spend guard refused; 4 Muse Ember failed after retries; 5 PDF step failed; 6 the agent stopped before finishing. Messages start with `walkproof:` and say what to fix.

## Limits

- The checklist covers only the rules loaded into `rules/`. Lockport's rental inspection form is not public, so its items are not included. Whether Lockport's rental registry (chapter 151) applies to short-term rentals is not settled by the code text and should be confirmed with the city.
- It reports what the walk-through shows. Anything not filmed is marked *not seen*, and nothing is measured (door widths, distances).
- The documents are drafts for the host to review, not legal advice.
