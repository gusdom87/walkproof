# WalkProof. Needs Python 3.12 (via uv), ffmpeg, Node 22 and Chrome or Edge.
set positional-arguments

PY := "uv run python"

# One-time setup: Python environment (with lint and type-check tools) and the PDF step's packages
setup:
    uv sync
    npm ci --prefix pdf --no-audit --no-fund

# Only without Chrome or Edge: the Chromium build the bundled Playwright expects
setup-browser:
    pdf/node_modules/.bin/playwright-core install chromium --only-shell

# Offline tests (fake server, no key, no spend)
test:
    {{PY}} -m unittest discover -s tests -t . -v

# Says whether the Model API key is set, without printing it
keycheck:
    @test -n "${MODEL_API_KEY:-}" && echo "key: set" || echo "key: missing"

# Everything CI runs: lint, format check, type check, tests
ci:
    uv run ruff check ember launch tests tools
    uv run ruff format --check ember launch tests tools
    uv run pyright
    {{PY}} -m unittest discover -s tests -t .

# Replay the bundled sample end to end (no key, no network, no spend); writes runs/demo/pack.pdf
demo:
    {{PY}} -m launch demo

# A live walk for one unit, always recorded for replay: just walk video.mp4 unit-2 "Unit 2"
walk video name property:
    EMBER_RECORD=private/recordings/{{name}}.jsonl {{PY}} -m launch walk "$1" --rules rules/lockport.json --property "$3" --out runs/{{name}}

# Sample demo pages from test data, served with video seeking: http://127.0.0.1:8765/
preview:
    {{PY}} tools/preview.py

# Host finished runs with video seeking (for the demo pages): http://127.0.0.1:8765/
serve dir="runs":
    {{PY}} tools/preview.py --serve "$1"

# Spend ledger: just run spend | reconcile <meta-usd> "<note>" | external <usd> "<note>" | export
run *args:
    {{PY}} -m ember "$@"

# Pipeline: just walkproof walk walk.mp4 --rules rules/lockport.json --property "Unit 2: Upstairs" --out runs/unit-2
walkproof *args:
    {{PY}} -m launch "$@"
