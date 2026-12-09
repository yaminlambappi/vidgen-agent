"""FFmpeg and ffprobe primitives shared by the audio engine and the renderer."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

_MEAN_VOLUME = re.compile(r"mean_volume:\s*(-?(?:\d+(?:\.\d+)?)|inf) dB")
_MAX_VOLUME = re.compile(r"max_volume:\s*(-?(?:\d+(?:\.\d+)?)|inf) dB")


class IntegrityError(RuntimeError):
    """A media file is missing, the wrong shape, or the wrong length."""


class QualityError(RuntimeError):
    """The pictures, the voice, or the master failed a gate."""


def ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        raise RuntimeError("ffmpeg is required")
    return binary


def run(cmd: list[str], timeout: int = 3600) -> None:
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    except subprocess.CalledProcessError as exc:
        tail = (exc.stderr or b"").decode("utf-8", "replace")[-800:]
        raise RuntimeError(f"ffmpeg failed: {tail}") from exc


def base(*args: str) -> list[str]:
    return [ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", *args]


def probe(path: str) -> dict:
    binary = shutil.which("ffprobe")
    if not binary:
        raise IntegrityError("ffprobe is required")
    if not Path(path).exists():
        raise IntegrityError(f"missing file {path}")
    proc = subprocess.run(
        [
            binary, "-v", "error", "-show_entries",
            "format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,"
            "sample_aspect_ratio,sample_rate,channels,start_time,duration",
            "-of", "json", path,
        ],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60, check=False,
    )
    if proc.returncode != 0:
        raise IntegrityError(proc.stderr[-400:] or "ffprobe failed")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None) or {}
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    rate = video.get("r_frame_rate") or "0/1"
    try:
        fps = float(Fraction(rate))
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    def seconds(stream, key, fallback=0):
        try:
            return float((stream or {}).get(key, fallback))
        except (TypeError, ValueError):
            return fallback

    whole = seconds(data.get("format"), "duration")
    return {
        "duration": whole,
        "video_duration": seconds(video, "duration", whole if video else 0),
        "audio_duration": seconds(audio, "duration", whole if audio else 0),
        "video_start": seconds(video, "start_time"),
        "audio_start": seconds(audio, "start_time"),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": fps,
        "sar": video.get("sample_aspect_ratio") or "1:1",
        "video_codec": video.get("codec_name") or "",
        "has_audio": audio is not None,
        "sample_rate": int((audio or {}).get("sample_rate") or 0),
        "channels": int((audio or {}).get("channels") or 0),
        "bytes": Path(path).stat().st_size,
    }


def duration(path: str) -> float:
    return probe(path)["duration"]


def volume_levels(path: str, start: float = 0, length: float | None = None) -> tuple[float, float]:
    """Mean and peak dBFS of a window. Silence reads as -99."""
    cmd = [ffmpeg(), "-hide_banner", "-ss", f"{start:.3f}"]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-i", path, "-af", "volumedetect", "-f", "null", "-"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=300)
    err = (proc.stderr or b"").decode("utf-8", "replace")

    def _parse(match: re.Match | None) -> float:
        if not match or match.group(1) == "inf":
            return -99.0
        return float(match.group(1))

    return _parse(_MEAN_VOLUME.search(err)), _parse(_MAX_VOLUME.search(err))


def filter_path(path: str) -> str:
    return path.replace("\\", "\\\\").replace(":", "\\:").replace("'", r"\'")
