"""Plain-code pre-filter: turn a walk-through video into timestamped frames and audio chunks.

Ember only ever sees what this keeps, so it is where the cost is controlled:
- `mpdecimate` drops frames that barely differ from the last one kept (standing still);
- `select` keeps at most one frame every `every` seconds;
- `showinfo` reports each kept frame's real time, so every claim can cite it.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

from launch.models import AudioChunk, Frame, Manifest


class FramesError(RuntimeError):
    """ffmpeg could not read or sample the video."""


FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


def duration(video: str | Path) -> float:
    out = subprocess.run(
        [
            FFPROBE,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(video),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return float(out.strip())


def sample(
    video: str | Path, out_dir: str | Path, every: float = 2.0, width: int = 768, audio_chunk: float = 60.0
) -> Manifest:
    """Write frames and audio chunks into out_dir and return the manifest (also saved as manifest.json)."""
    out = Path(out_dir)
    (out / "frames").mkdir(parents=True, exist_ok=True)
    (out / "audio").mkdir(parents=True, exist_ok=True)
    vf = f"mpdecimate,select='isnan(prev_selected_t)+gte(t-prev_selected_t\\,{every})',showinfo,scale={width}:-2"
    run = subprocess.run(
        [
            FFMPEG,
            "-hide_banner",
            "-nostdin",
            "-y",
            "-i",
            str(video),
            "-vf",
            vf,
            "-fps_mode",
            "vfr",
            "-q:v",
            "4",
            str(out / "frames" / "f_%05d.jpg"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if run.returncode != 0:
        raise FramesError(f"ffmpeg could not sample the frames: {run.stderr[-800:]}")
    times = [float(t) for t in re.findall(r"Parsed_showinfo.*?pts_time:\s*([0-9.]+)", run.stderr)]
    files = sorted((out / "frames").glob("f_*.jpg"))
    if len(files) != len(times):
        raise FramesError(f"{len(files)} frames but {len(times)} timestamps")
    frames: list[Frame] = [{"file": f"frames/{f.name}", "t": round(t, 2)} for f, t in zip(files, times, strict=True)]

    audio: list[AudioChunk] = []
    if _has_audio(video):
        run = subprocess.run(
            [
                FFMPEG,
                "-hide_banner",
                "-nostdin",
                "-y",
                "-i",
                str(video),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "32k",
                "-f",
                "segment",
                "-segment_time",
                str(audio_chunk),
                "-reset_timestamps",
                "1",
                str(out / "audio" / "a_%03d.mp3"),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if run.returncode != 0:
            raise FramesError(f"ffmpeg could not extract the audio: {run.stderr[-800:]}")
        audio = [
            {"file": f"audio/{f.name}", "start": round(i * audio_chunk, 2)}
            for i, f in enumerate(sorted((out / "audio").glob("a_*.mp3")))
        ]

    manifest: Manifest = {
        "video": Path(video).name,
        "duration": round(duration(video), 2),
        "every": every,
        "frames": frames,
        "audio": audio,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def _has_audio(video: str | Path) -> bool:
    out = subprocess.run(
        [
            FFPROBE,
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            str(video),
        ],
        check=False,
        capture_output=True,
        text=True,
    ).stdout
    return bool(out.strip())
