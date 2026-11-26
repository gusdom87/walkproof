# Launch Agent

One walk-through of a rental, filmed on Ray-Ban Meta glasses, goes in. Muse Ember reads the narration, looks at the frames, reads the city's rules and, working as an agent, fills four documents: a permit and safety checklist, an escape plan, a listing pack and a cleaning quote. Every line cites the moment in the video that shows it, and every requirement quotes the rule it comes from. Code checks both before a line is accepted.

Entry for the Muse Ember Hackathon (Meta with Cerebral Valley). Nothing private (door codes, guest data, API keys) goes in this repo.

## Run it
```
just run-launch rules rules/sources/lockport-code.txt rules/sources/illinois-alarms.txt --out rules/lockport.json
just run-launch walk <walk.mp4> --rules rules/lockport.json --property "<unit>" --out runs/<unit>
```
`walk` samples the video (`launch/frames.py`), has Ember transcribe the narration and survey the frames (`launch/stages.py`), then runs the agent (`launch/agent.py`), where Ember fills the documents only through tools that check every claim against an observed frame or a real rule card. It renders one PDF (`launch/render.py`). Each step is cached in the run folder, so a re-run pays only for the agent.

`just test` runs everything offline, including an end-to-end run against a fake Meta server (`tests/fake_meta.py`) that builds a real PDF.

## Cost and trace
`ember/client.py` sends every Muse Ember call, with reasoning effort `low` and a `max_output_tokens` cap. Before each call it works out the worst case and refuses if the total would pass `EMBER_CAP_USD` (default $8.00). Every call is written to a private ledger (`private/ledger.jsonl`, never committed); images and audio appear there as hash and size, never as bytes, and the key never appears. `just run spend` shows the total; `just run external <usd> <note>` records spend on the same Meta account made outside this client.

`just run export` builds the prompt and token trace from the private ledger into `private/trace-export.json` for review: every call's prompt (media as hash and size), model, output, usage and cost, with totals. Strings listed in `private/redact.txt` become `[redacted]`, and emails, phone numbers and possible codes are listed to check before the reviewed trace is published.
