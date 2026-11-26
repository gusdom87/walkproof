"""Build sample demo pages from test data and serve them locally (video seeking works).

    just preview            # http://127.0.0.1:8765/  (portfolio)  and  /unit-a/index.html, /unit-b/index.html

The runs use the offline fake Meta server and a synthetic test-pattern video, so the content is test data:
it shows the page's layout and behaviour, not real footage.
"""

import os
import re
import shutil
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests import fake_meta  # noqa: E402
from tests.test_frames import make_video  # noqa: E402

OUT = ROOT / ".tmp" / "preview"


class RangeHandler(SimpleHTTPRequestHandler):
    """Static files with HTTP Range support, so the browser can seek in the walk-through video."""

    def send_head(self):  # type: ignore[override]
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        path = Path(self.translate_path(self.path))
        if not match or not path.is_file():
            return super().send_head()
        size = path.stat().st_size
        start = int(match.group(1)) if match.group(1) else max(size - int(match.group(2) or 0), 0)
        end = min(int(match.group(2)), size - 1) if match.group(1) and match.group(2) else size - 1
        f = path.open("rb")
        f.seek(start)
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self._remaining = end - start + 1
        return f

    def copyfile(self, source, outputfile):  # type: ignore[override]
        remaining = getattr(self, "_remaining", None)
        if remaining is None:
            return super().copyfile(source, outputfile)
        while remaining > 0:
            chunk = source.read(min(65536, remaining))
            if not chunk:
                break
            outputfile.write(chunk)
            remaining -= len(chunk)
        self._remaining = None
        return None


def build() -> None:
    server = fake_meta.serve()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {
        **os.environ,
        "MODEL_API_KEY": "fake",
        "EMBER_LEDGER": str(OUT / "ledger.jsonl"),
        "EMBER_URL": f"http://127.0.0.1:{server.server_port}/v1/responses",
    }
    env.pop("EMBER_REPLAY", None)
    shutil.rmtree(OUT, ignore_errors=True)  # always a fresh build: run folders refuse mixed inputs
    OUT.mkdir(parents=True)
    make_video(OUT / "walk.mp4")
    (OUT / "law.txt").write_text("Test City Code: excerpts\n" + fake_meta.LAW)

    def launch(*args: str) -> None:
        run = subprocess.run(
            [sys.executable, "-m", "launch", *args], cwd=ROOT, env=env, capture_output=True, text=True, check=False
        )
        if run.returncode != 0:
            raise SystemExit(run.stderr)

    launch("rules", str(OUT / "law.txt"), "--out", str(OUT / "rules.json"))
    for unit, name in (("unit-a", "Sample Unit A (test data)"), ("unit-b", "Sample Unit B (test data)")):
        launch(
            "walk",
            str(OUT / "walk.mp4"),
            "--rules",
            str(OUT / "rules.json"),
            "--property",
            name,
            "--out",
            str(OUT / unit),
            "--quiet",
        )
    launch("portfolio", str(OUT / "unit-a"), str(OUT / "unit-b"), "--out", str(OUT / "index.html"))
    server.shutdown()


def main() -> None:
    port = int(os.environ.get("PREVIEW_PORT", "8765"))
    if sys.argv[1:2] == ["--serve"]:  # just serve: host finished runs as they are
        root = Path(sys.argv[2] if len(sys.argv) > 2 else "runs").resolve()
        print(f"serving {root} at http://127.0.0.1:{port}/ (video seeking supported)")
    else:
        build()
        root = OUT
        print(
            f"serving {OUT}\n  portfolio: http://127.0.0.1:{port}/\n  run page: http://127.0.0.1:{port}/unit-a/index.html"
        )
    ThreadingHTTPServer(("127.0.0.1", port), partial(RangeHandler, directory=str(root))).serve_forever()


if __name__ == "__main__":
    main()
