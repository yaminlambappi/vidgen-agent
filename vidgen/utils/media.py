"""FFmpeg and ffprobe primitives shared by the audio engine and the renderer."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

_MEAN_VOLUME = re.compile(r"mean_volume:\s*(-?(?:\d+(?:\.\d+)?)|inf) dB")
_MAX_VOLUME = re.compile(r"max_volume:\s*(-?(?:\d+(?:\.\d+)?)|inf) dB")

# FFmpeg encoding profile for H.264 with standard color space
ENCODE = ("-c:v", "libx264", "-threads", "3", "-pix_fmt", "yuv420p",
          "-color_primaries", "bt709", "-colorspace", "bt709", "-color_trc", "bt709")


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


def probe(path: str) -> dict[str, Any]:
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
    def seconds(stream: dict[str, Any] | None, key: str, fallback: float = 0) -> float:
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
        "audio_codec": (audio or {}).get("codec_name") or "",
        "has_audio": audio is not None,
        "sample_rate": int((audio or {}).get("sample_rate") or 0),
        "channels": int((audio or {}).get("channels") or 0),
        "bytes": Path(path).stat().st_size,
    }


def duration(path: str) -> float:
    return float(probe(path)["duration"])


def volume_levels(path: str, start: float = 0, length: float | None = None) -> tuple[float, float]:
    """Mean and peak dBFS of a window. Silence reads as -99."""
    cmd = [ffmpeg(), "-hide_banner", "-ss", f"{start:.3f}"]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-i", path, "-af", "volumedetect", "-f", "null", "-"]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=300)
    err = (proc.stderr or b"").decode("utf-8", "replace")

    def _parse(match: re.Match[str] | None) -> float:
        if not match or match.group(1) == "inf":
            return -99.0
        return float(match.group(1))

    return _parse(_MEAN_VOLUME.search(err)), _parse(_MAX_VOLUME.search(err))


def filter_path(path: str) -> str:
    return path.replace("\\", "\\\\").replace(":", "\\:").replace("'", r"\'")


def _signalstats_series(path: Path) -> tuple[list[float], list[float], bool, int]:
    """Run ffmpeg signalstats + blackdetect once and return (ydif, yavg, has_black, returncode)."""
    command = [
        ffmpeg(), "-hide_banner", "-nostats", "-threads", "2", "-filter_threads", "1",
        "-i", str(path), "-an", "-vf",
        "scale=256:-2:flags=area,blackdetect=d=0:pix_th=0.06:pic_th=0.99,"
        "signalstats,metadata=mode=print:file=-",
        "-f", "null", "-",
    ]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode != 0:
        return [], [], False, proc.returncode
    ydifs = [float(v) for v in re.findall(r"lavfi\.signalstats\.YDIF=([0-9.]+)", proc.stdout)]
    yavgs = [float(v) for v in re.findall(r"lavfi\.signalstats\.YAVG=([0-9.]+)", proc.stdout)]
    has_black = "black_start:" in proc.stderr
    return ydifs, yavgs, has_black, 0


NEAR_FROZEN_YDIF_THRESHOLD = 0.5


def measure_frozen_frames(path: Path, threshold: float = NEAR_FROZEN_YDIF_THRESHOLD) -> dict[str, float]:
    """Measure near-frozen frame percentage using frame-to-frame luma change (ffmpeg signalstats YDIF)."""
    ydifs, _yavgs, _has_black, rc = _signalstats_series(path)
    if rc != 0 or len(ydifs) < 2:
        return {"total_frames": len(ydifs), "frozen_frames": len(ydifs), "frozen_frame_pct": 100.0, "mean_ydif": 0.0}
    # Frame 0 always has YDIF=0 because there is no preceding frame.
    deltas = ydifs[1:]
    frozen = sum(1 for d in deltas if d < threshold)
    pct = round(100.0 * frozen / len(deltas), 2)
    mean_ydif = round(sum(deltas) / len(deltas), 3)
    return {"total_frames": len(deltas), "frozen_frames": frozen, "frozen_frame_pct": pct, "mean_ydif": mean_ydif}


def temporal_faults(path: Path) -> list[str]:
    """Decode every frame and audio packet. Flag sustained freezes and blackouts."""
    proc = subprocess.run(
        base("-loglevel", "info", "-xerror", "-nostats", "-threads", "2", "-i", str(path),
             "-vf", "freezedetect=n=-54dB:d=0.50,blackdetect=d=0.04:pix_th=0.06",
             "-f", "null", "-"),
        capture_output=True, check=True, text=True, timeout=3600,
    )
    return [f"{kind} at {when}s" for kind, when in
            re.findall(r"(freeze_start|black_start):\s*([0-9.]+)", proc.stderr)]
