"""Score the raw footage before the compositor adds branded graphics."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vidgen.utils.media import ffmpeg

DIMENSIONS = ("anatomy_artifacts", "flicker_warping", "relevance", "realism", "unwanted_text", "brand_safety")


class Score(BaseModel):
    model_config = ConfigDict(extra="forbid")
    score: int = Field(ge=1, le=5, strict=True)
    reason: str = Field(min_length=1, max_length=320)


class Rubric(BaseModel):
    model_config = ConfigDict(extra="forbid")
    index: int = Field(strict=True)
    anatomy_artifacts: Score
    flicker_warping: Score
    relevance: Score
    realism: Score
    unwanted_text: Score
    brand_safety: Score

    def passes(self, threshold: float) -> bool:
        values = [getattr(self, field).score for field in DIMENSIONS]
        return sum(values) / len(values) >= threshold and min(values) >= 3

    def notes(self, threshold: float) -> str:
        return " | ".join(f"{key} {getattr(self, key).score}/5: {getattr(self, key).reason}"
                          for key in DIMENSIONS if getattr(self, key).score < threshold)


class Review(BaseModel):
    shots: list[Rubric]


def valid_scores(payload: dict, expected: set[int]) -> dict[int, Rubric]:
    results = {}
    duplicates = set()
    rows = payload.get("shots") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return results
    for row in rows:
        try:
            rubric = Rubric.model_validate(row)
        except ValidationError:
            continue
        if rubric.index not in expected:
            continue
        if rubric.index in results:
            duplicates.add(rubric.index)
        results[rubric.index] = rubric
    return {i: grade for i, grade in results.items() if i not in duplicates}


def footage_faults(path: Path, *, final: bool = False) -> list[str]:
    """Check low-resolution luma for black intervals and repeated frames."""
    command = [ffmpeg(), "-hide_banner", "-nostats", "-threads", "2", "-filter_threads", "1",
               "-i", str(path), "-an", "-vf",
               "scale=256:-2:flags=area,blackdetect=d=0:pix_th=0.06:pic_th=0.99,"
               f"freezedetect=n=-58dB:d={1.0 if final else 0.65}"
               + ("" if final else ",signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG:file=-"),
               "-f", "null", "-"]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False)
    if proc.returncode:
        return ["could not decode footage"]
    faults = []
    if "black_start:" in proc.stderr:
        faults.append("black frames")
    if "freeze_start" in proc.stderr:
        faults.append("frozen footage")
    means = [float(value) for value in re.findall(r"lavfi.signalstats.YAVG=([0-9.]+)", proc.stdout)]
    changes = [right - left for left, right in zip(means, means[1:])]
    if any(abs(a) > 32 and abs(b) > 32 and a * b < 0 for a, b in zip(changes, changes[1:])):
        faults.append("adjacent exposure flicker")
    return faults
