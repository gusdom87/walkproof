# Launch Agent. Needs Python 3.12 (via uv), ffmpeg, Node 22 and Chrome.
PY := "uv run --python 3.12 --no-project python"

# Offline tests (fake server, no key, no spend)
test:
    {{PY}} -m unittest discover -s tests -t . -v

# Example: just run spend
run *args:
    {{PY}} -m ember {{args}}

# Launch Agent pipeline, e.g. just run-launch walk walk.mp4 --rules rules/lockport.json --property "Unit" --out runs/unit
run-launch *args:
    {{PY}} -m launch {{args}}

# One-time setup: the PDF kit's packages (Node 22+)
setup:
    npm ci --prefix pdf --no-audit --no-fund
