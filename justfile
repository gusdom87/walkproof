# Launch Agent. Needs Python 3.12 (via uv), ffmpeg, Node 22 and Chrome or Edge.
set positional-arguments

PY := "uv run --python 3.12 --no-project python"

# One-time setup: the PDF step's packages
setup:
    npm ci --prefix pdf --no-audit --no-fund

# Only without Chrome or Edge: the Chromium build the bundled Playwright expects
setup-browser:
    pdf/node_modules/.bin/playwright-core install chromium --only-shell

# Offline tests (fake server, no key, no spend)
test:
    {{PY}} -m unittest discover -s tests -t . -v

# Spend ledger: just run spend | reconcile <meta-usd> "<note>" | external <usd> "<note>" | export
run *args:
    {{PY}} -m ember "$@"

# Pipeline: just run-launch walk walk.mp4 --rules rules/lockport.json --property "Unit 2: Upstairs" --out runs/unit-2
run-launch *args:
    {{PY}} -m launch "$@"
