"""Bounded analysis of actual source and exported frames, shared by both editors."""
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from .media import base, probe


def digest(path: Path | str) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def decoded(path, size, fps=None, gray=False):
    w, h = size
    vf = (f"fps={fps}," if fps else "") + f"scale={w}:{h}:flags=area"
    n = w * h * (1 if gray else 3)
    cmd = base("-xerror", "-threads", "2", "-i", str(path), "-an", "-filter_threads", "1",
               "-vf", vf, "-vsync", "0", "-pix_fmt", "gray" if gray else "rgb24", "-f", "rawvideo", "-")
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            while frame := proc.stdout.read(n):
                if len(frame) != n:
                    raise ValueError("partial decoded frame")
                yield frame
            if proc.wait(timeout=20):
                raise ValueError(f"decode failed for {path.name}")
        finally:
            if proc.poll() is None:
                proc.kill()


def subject_motion(path, quiet=False):
    """Estimate residual local changes after aligning adjacent 6 Hz proxies by translation."""
    import numpy as np

    previous = None
    residuals = []
    for raw in decoded(path, (96, 54), 6, gray=True):
        current = np.frombuffer(raw, dtype=np.uint8).reshape(54, 96).astype(np.int16)
        if previous is not None:
            center = current[6:-6, 8:-8]
            def error(x, y):
                diff = center - previous[6+y:48+y, 8+x:88+x]
                return np.abs(diff - int(diff.mean()))
            _, x, y = min((float(error(x, y)[::2, ::2].mean()), x, y)
                          for y in range(-5, 6) for x in range(-7, 8))
            residuals.append(float((error(x, y) > 16).mean()))
        previous = current
    ratio = float(np.median(residuals)) if residuals else 0
    return {"residual_fraction": round(ratio, 5), "pairs": len(residuals),
            "passed": bool(residuals) and (quiet or ratio >= .008),
            "limitation": "Translation compensation cannot establish anatomy or distinguish zoom from deformation."}


def export_evidence(path: Path, timeline: list[dict[str, Any]], expected_frames: int,
                    sheet: Path, fps: int = 24) -> dict[str, Any]:
    """Decode all frames; keep cut neighbors and midpoints only, in chronological order."""
    if not timeline or timeline[0]["first"] != 0 or timeline[-1]["end"] != expected_frames or any(
        a["end"] != b["first"] for a, b in zip(timeline, timeline[1:])
    ) or any(row["end"] <= row["first"] for row in timeline):
        raise ValueError("timeline has gaps, overlaps or empty shots")
    info = probe(str(path))
    w, h = (180, 320) if info["width"] < info["height"] else (320, 180)
    indices = sorted({n for row in timeline for n in
                      (row["first"], (row["first"] + row["end"]) // 2, row["end"] - 1)})
    sheet_image = Image.new("RGB", (w * 3, (h + 22) * math.ceil(len(indices) / 3)), "#151619")
    draw = ImageDraw.Draw(sheet_image)
    count = 0
    for index, raw in enumerate(decoded(path, (w, h))):
        count += 1
        if index in indices:
            i = indices.index(index)
            x, y = (i % 3) * w, (i // 3) * (h + 22)
            sheet_image.paste(Image.frombytes("RGB", (w, h), raw), (x, y))
            draw.text((x + 5, y + h + 3), f"{index/fps:.3f}s   frame {index}", fill="white", font_size=13)
    sheet_image.save(sheet, quality=93)
    audio = subprocess.run([*base(), "-loglevel", "info", "-xerror", "-i", str(path), "-vn",
                            "-af", "silencedetect=noise=-50dB:d=0.5", "-f", "null", "-"],
                           capture_output=True, text=True, check=True, timeout=180)
    silent = [float(s) for s in re.findall(r"silence_duration: ([0-9.]+)", audio.stderr)]
    failures = []
    if count != expected_frames or info["fps"] != fps:
        failures.append("unexpected decoded frame count or frame rate")
    if not info["has_audio"] or abs(info["video_start"] - info["audio_start"]) > .05 or abs(
        info["audio_duration"] - count / fps
    ) > .10:
        failures.append("audio/video stream sync")
    if sum(silent) >= count / fps * .95:
        failures.append("silent mix")
    return {"sha256": digest(path), "decoded_frames": count, "fps": info["fps"],
            "dimensions": [info["width"], info["height"]], "silence_seconds": silent,
            "av_start_offset": info["audio_start"] - info["video_start"],
            "audio_duration": info["audio_duration"], "failures": failures,
            "contact_sheet": sheet.name, "timeline": timeline}


def write_json(path: Path, data: object) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    tmp.replace(path)
