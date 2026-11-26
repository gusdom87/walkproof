# Muse Ember Hackathon. The idea is not chosen yet; this holds the shared Ember client.
PY := "/Users/gusopenclaw/OpenBot/Shared/fleet-tools/bin/fleet-python"

# Offline tests (fake server, no key, no spend)
test:
    {{PY}} -m unittest discover -s tests -t . -v

# Example: just run spend
run *args:
    {{PY}} -m ember {{args}}

# Launch Agent pipeline, e.g. just run-launch walk walk.mp4 --rules rules/lockport.json --property "Unit" --out runs/unit
run-launch *args:
    {{PY}} -m launch {{args}}
