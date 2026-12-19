"""Paid-editor quality bar, signalstats motion checks, and Gemini visual rubric."""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from vidgen.utils.media import ffmpeg, probe

from .storyboard import MAX_HOLD_SECONDS, MAX_HOOK_SECONDS, min_cuts_for_duration

DIMENSIONS = ("anatomy_artifacts", "flicker_warping", "relevance", "realism", "unwanted_text", "brand_safety")
NEAR_FROZEN_YDIF_THRESHOLD = 0.5
MAX_FROZEN_FRAME_PCT = 5.0
MIN_AUDIO_LRA_LU = 6.0


class QualityBarError(RuntimeError):
    """Raised when the rendered output fails the automated paid-editor quality bar."""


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


def measure_frozen_frames(path: Path, threshold: float = NEAR_FROZEN_YDIF_THRESHOLD) -> dict:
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


def motion_quality_check(path: Path, *, frozen_pct_limit: float = MAX_FROZEN_FRAME_PCT, final: bool = False) -> dict:
    """Reject frozen, warped, or flickering clips using ffmpeg signalstats."""
    ydifs, yavgs, has_black, rc = _signalstats_series(path)
    if rc != 0 or len(ydifs) < 2:
        return {"passed": False, "faults": ["could not decode footage"], "frozen_frame_pct": 100.0, "mean_ydif": 0.0}
    deltas = ydifs[1:]
    frozen = sum(1 for d in deltas if d < NEAR_FROZEN_YDIF_THRESHOLD)
    frozen_pct = round(100.0 * frozen / len(deltas), 2)
    mean_ydif = round(sum(deltas) / len(deltas), 3)

    faults: list[str] = []
    if has_black:
        faults.append("black frames")
    if frozen_pct >= frozen_pct_limit:
        faults.append(f"frozen footage ({frozen_pct:.1f}% near-frozen frames >= {frozen_pct_limit}%)")
    if not final:
        changes = [right - left for left, right in zip(yavgs, yavgs[1:])]
        if any(abs(a) > 32 and abs(b) > 32 and a * b < 0 for a, b in zip(changes, changes[1:])):
            faults.append("adjacent exposure flicker")
        # Detect severe single-frame warp/corruption inside a single continuous shot.
        if len(deltas) >= 5:
            sorted_d = sorted(deltas)
            median_d = sorted_d[len(sorted_d) // 2]
            if any(d > max(65.0, median_d * 18.0) for d in deltas):
                faults.append("warped or corrupted frame spike")
    return {
        "passed": not faults,
        "faults": faults,
        "frozen_frame_pct": frozen_pct,
        "mean_ydif": mean_ydif,
    }


def footage_faults(path: Path, *, final: bool = False) -> list[str]:
    """Compatibility helper returning a list of detected motion/footage faults."""
    return motion_quality_check(path, final=final)["faults"]


def audio_faults(lufs, true_peak, lra, duration, narrated):
    """LRA is descriptive on a short music excerpt. Loudness and headroom still apply."""
    if not all(math.isfinite(x) for x in (lufs, true_peak, lra)):
        return ["silent or unreadable audio measurements"]
    issues = []
    if duration > 15 and lra < MIN_AUDIO_LRA_LU:
        issues.append(f"audio_lra_lu {lra:.2f} < {MIN_AUDIO_LRA_LU} LU")
    if abs(lufs + 14.0) > 1.0:
        issues.append(f"audio_loudness_lufs {lufs:.2f} outside -14 +/- 1 LUFS")
    if true_peak >= -1.0:
        issues.append(f"audio_true_peak_dbtp {true_peak:.2f} >= -1.0 dBTP")
    return issues


def evaluate_quality_bar(
    video_path: Path,
    *,
    duration: int,
    shot_reports: list[dict],
    audio_stats: dict,
    text_overlap_violations: int,
    end_card_repeats_brand: bool,
    sfx_count: int,
    narrated: bool = True,
) -> dict:
    """Measure every paid-editor quality bar metric and return the quality_report.json structure."""
    info = probe(str(video_path))
    frozen = measure_frozen_frames(video_path)

    cut_count = max(0, len(shot_reports) - 1)
    required_cuts = min_cuts_for_duration(duration)
    cuts_per_30s = round(cut_count * (30.0 / duration), 2)
    holds = [float(s["duration"]) for s in shot_reports]
    longest_hold = round(max(holds) if holds else 0.0, 3)
    hook_duration = round(holds[0] if holds else 0.0, 3)

    lufs = float(audio_stats["input_i"])
    true_peak = float(audio_stats["input_tp"])
    lra = float(audio_stats["input_lra"])
    width, height = int(info["width"]), int(info["height"])
    fps = round(float(info["fps"]), 3)

    failures: list[str] = []
    if cut_count < required_cuts:
        failures.append(f"cut_count {cut_count} < required {required_cuts} ({required_cuts} per {duration}s)")
    if longest_hold > MAX_HOLD_SECONDS + 0.02:
        failures.append(f"longest_hold_sec {longest_hold}s > {MAX_HOLD_SECONDS}s")
    if hook_duration >= MAX_HOOK_SECONDS:
        failures.append(f"hook_duration_sec {hook_duration}s >= {MAX_HOOK_SECONDS}s")
    if frozen["frozen_frame_pct"] >= MAX_FROZEN_FRAME_PCT:
        failures.append(f"frozen_frame_pct {frozen['frozen_frame_pct']}% >= {MAX_FROZEN_FRAME_PCT}%")
    failures.extend(audio_faults(lufs, true_peak, lra, duration, narrated))
    if min(width, height) != 1080:
        failures.append(f"resolution {width}x{height} is not 1080p")
    if not (24.0 <= fps <= 30.0):
        failures.append(f"fps {fps} outside 24-30fps")
    if text_overlap_violations > 0:
        failures.append(f"{text_overlap_violations} shot(s) violated single on-screen text layer rule")
    if end_card_repeats_brand:
        failures.append("end card repeats the brand name")
    if sfx_count < 1:
        failures.append("no cut SFX placed in the audio mix")

    source_summary = {}
    for s in shot_reports:
        kind = s["source_type"]
        source_summary[kind] = source_summary.get(kind, 0) + 1

    return {
        "passed": not failures,
        "failures": failures,
        "duration_sec": duration,
        "cut_count": cut_count,
        "cuts_per_30s": cuts_per_30s,
        "longest_hold_sec": longest_hold,
        "hook_duration_sec": hook_duration,
        "frozen_frame_pct": frozen["frozen_frame_pct"],
        "mean_frame_luma_diff": frozen["mean_ydif"],
        "audio_lra_lu": round(lra, 2),
        "audio_loudness_lufs": round(lufs, 2),
        "audio_true_peak_dbtp": round(true_peak, 2),
        "resolution": f"{width}x{height}",
        "fps": fps,
        "single_text_layer_ok": text_overlap_violations == 0,
        "end_card_no_brand_repeat_ok": not end_card_repeats_brand,
        "sfx_count": sfx_count,
        "source_summary": source_summary,
        "shots": shot_reports,
    }


def voice_evidence(path, lines, windows):
    """Check the decoded mix against the time-stretched voice stem in 20ms blocks."""
    import numpy as np

    def envelope(source, speed=1):
        raw = subprocess.run([ffmpeg(), "-v", "error", "-i", str(source), "-vn", "-af",
                              f"atempo={speed}", "-ar", "8000", "-ac", "1", "-f", "f32le", "-"],
                             capture_output=True, timeout=90, check=True).stdout
        samples = np.frombuffer(raw, dtype="<f4")
        return np.sqrt(np.mean(samples[:len(samples)//160*160].reshape(-1, 160)**2, axis=1))

    mix = envelope(path)
    rows = []
    for i, (line, window) in enumerate(zip(lines, windows), 1):
        if not line:
            continue
        start = round(window.voice_start * 50)
        stem = envelope(line.path, window.speed)[:round(line.words[-1].end * 50 / window.speed)]
        scores = []
        for delta in range(-8, 9):
            pos = start + delta
            if pos < 0 or pos + len(stem) > len(mix) or len(stem) < 4:
                continue
            section = mix[pos:pos+len(stem)]
            if min(stem.std(), section.std()) > 1e-6:
                scores.append((float(np.corrcoef(stem, section)[0, 1]), delta))
        score, lag = max(scores, default=(0, 99))
        rows.append({"shot": i, "speed": window.speed, "offset_ms": lag * 20, "correlation": round(score, 3),
                     "passed": score >= .45 and abs(lag) <= 4 and window.speed <= 1.18})
    return rows
