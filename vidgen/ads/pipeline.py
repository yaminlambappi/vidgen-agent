"""Text-to-video ad pipeline: research -> cinematic story -> approval gate -> Veo segments -> QA -> master.

Stage 1 (default) stops at the approval gate with research, story, and an exact cost estimate. No Veo call happens.
Stage 2 (`approved=True`) renders every 8-second Veo segment, reviews each one, and masters the final film.
"""
from __future__ import annotations

import json
import logging
import shutil
import tempfile
from pathlib import Path

from vidgen.config import settings
from vidgen.providers.storage import CloudStorageProvider
from vidgen.providers.video import VeoVideoGenerator
from vidgen.utils.media import base, probe, run

from ..promo.brief import CANVASES
from ..promo.budget import Budget, BudgetExhausted
from ..promo.cloud import Cloud
from ..promo.compositor import ENCODE, master
from ..promo.qa import motion_quality_check
from ..promo.voice import choose_music
from .research import Dossier, research
from .story import (
    NEGATIVE_PROMPT, SEGMENT_SECONDS, AdStory, check_story, offline_story, plan_prompt,
    segment_count, segment_seconds, validate_duration, veo_prompt_for,
)

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 2  # initial Veo take + one corrected retry per segment


class AdError(RuntimeError):
    pass


def _json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)


def estimate(duration: int, rate: float) -> dict:
    """Exact planned Veo spend (every segment once) and the worst case (every segment retried once)."""
    count = segment_count(duration)
    planned = count * SEGMENT_SECONDS * rate
    return {
        "duration_seconds": duration,
        "segments": count,
        "seconds_billed_per_segment": SEGMENT_SECONDS,
        "usd_per_second": rate,
        "planned_veo_usd": round(planned, 2),
        "worst_case_veo_usd": round(planned * MAX_ATTEMPTS, 2),
        "max_veo_calls": count * MAX_ATTEMPTS,
    }


def _frames(path: Path, root: Path, label: str) -> list[Path]:
    length = probe(str(path))["video_duration"]
    frames = []
    for n, fraction in enumerate((.1, .35, .6, .85)):
        dest = root / f"review-{label}-{n}.jpg"
        run(base("-ss", f"{length * fraction:.3f}", "-i", str(path), "-frames:v", "1",
                 "-vf", "scale=640:-2", "-threads", "1", str(dest)))
        frames.append(dest)
    return frames


def _simulate_clip(dest: Path, size: tuple[int, int]) -> None:
    """Local placeholder for simulation runs only. It never represents a paid Veo output."""
    w, h = size
    run(base("-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=24:duration={SEGMENT_SECONDS}",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(dest)))


def _conform(src: Path, dest: Path, seconds: int, size: tuple[int, int]) -> None:
    w, h = size
    run(base("-i", str(src), "-t", str(seconds),
             "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps=24,setsar=1",
             "-an", *ENCODE, "-preset", "fast" if settings.is_production else "ultrafast",
             "-crf", "18", str(dest)))


def _music_bed(track: dict, seconds: int, root: Path) -> Path:
    dest = root / "music-bed.wav"
    run(base("-stream_loop", "-1", "-i", str(track["path"]), "-t", str(seconds),
             "-af", (f"afade=t=in:st=0:d=1.5,afade=t=out:st={max(0, seconds - 2.5)}:d=2.5,"
                     "loudnorm=I=-14:TP=-1.5:LRA=11:linear=true"),
             "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(dest)))
    return dest


def _render_takes(story: AdStory, count: int, aspect: str, budget: Budget, cloud, storage,
                  root: Path, notes: dict[int, list[str]], *, simulation: bool) -> dict[int, Path]:
    """Return one accepted raw take per segment. Segments that fail every attempt abort the job."""
    accepted: dict[int, Path] = {}
    corrections: dict[int, str] = {}
    pending = set(range(1, count + 1))
    veo = None
    if not simulation:
        veo = VeoVideoGenerator()
        veo.model = settings.PROMO_VEO_MODEL
    size = CANVASES[aspect]
    threshold = settings.PROMO_QA_THRESHOLD

    for attempt in range(MAX_ATTEMPTS):
        takes: dict[int, Path] = {}
        for i in sorted(pending):
            segment = story.segments[i - 1]
            prompt = veo_prompt_for(story, segment)
            if corrections.get(i):
                prompt += f" Preserve the framing and fix these defects: {corrections[i][:400]}"
            raw = root / f"raw-{i}-{attempt}.mp4"
            operation = f"ads/segment/{i}/{attempt}"
            try:
                if simulation:
                    _simulate_clip(raw, size)
                else:
                    job = veo.generate_shot(
                        prompt=prompt, output_uri=f"gs://{settings.GCS_BUCKET}/ads/tmp/{root.name}/{i}-{attempt}/",
                        duration=SEGMENT_SECONDS, shot_id=f"ad-{i}-{attempt}", aspect_ratio=aspect,
                        generate_audio=False, negative_prompt=NEGATIVE_PROMPT, resolution="1080p",
                        timeout_seconds=settings.PROMO_VEO_TIMEOUT_SECONDS,
                        before_submit=lambda op=operation: budget.reserve("veo", op, SEGMENT_SECONDS),
                    )
                    if job.status != "completed" or not job.artifact_uri:
                        raise AdError(f"Veo {job.status}: {job.error}")
                    storage.download(job.artifact_uri, str(raw), max_bytes=120 * 1024 * 1024)
            except BudgetExhausted as exc:
                notes[i].append(str(exc))
                pending.discard(i)
                continue
            except Exception as exc:
                notes[i].append(f"take {attempt + 1} unavailable ({type(exc).__name__}: {exc})")
                continue

            check = motion_quality_check(raw)
            if not check["passed"]:
                corrections[i] = ", ".join(check["faults"])
                notes[i].append(f"take {attempt + 1} failed motion check: {corrections[i]}")
                continue
            takes[i] = raw

        grades = {}
        if cloud is not None and takes:
            frames = {i: _frames(path, root, f"{i}-{attempt}") for i, path in takes.items()}
            context = f"Business: {story.title}. Logline: {story.logline}. Style: {story.style_bible}"
            try:
                grades = cloud.review(frames, context, stage=f"ad segment take {attempt + 1}")
            except Exception as exc:
                notes[0].append(f"visual review unavailable ({type(exc).__name__})")
                grades = {}
        for i, path in takes.items():
            grade = grades.get(i)
            if grade is None or grade.passes(threshold):
                accepted[i] = path
                pending.discard(i)
            else:
                corrections[i] = grade.notes(threshold)
                notes[i].append(f"take {attempt + 1} rejected by visual review")
        if not pending:
            break

    if pending:
        missing = ", ".join(str(i) for i in sorted(pending))
        raise AdError(f"segments {missing} failed after {MAX_ATTEMPTS} attempts; no static fallback is used for text-to-video")
    return accepted


def generate_ad(
    business: str,
    user_brief: str,
    duration: int,
    *,
    out: Path,
    aspect: str = "16:9",
    budget_usd: float | None = None,
    approved: bool = False,
    simulation: bool = False,
) -> dict:
    duration = validate_duration(int(duration))
    if aspect not in CANVASES:
        raise AdError(f"aspect must be one of {sorted(CANVASES)}")
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    real = settings.is_production and not simulation

    rate = float(settings.PROMO_VEO_USD_PER_SECOND)
    plan_cost = estimate(duration, rate)
    limit = float(budget_usd) if budget_usd is not None else float(settings.JOB_BUDGET_USD)
    if plan_cost["planned_veo_usd"] > limit:
        raise AdError(
            f"planned Veo cost ${plan_cost['planned_veo_usd']:.2f} exceeds --budget-usd ${limit:.2f}; "
            f"rerun with --budget-usd {plan_cost['planned_veo_usd']:.2f} or more"
        )

    budget = Budget(real, max_veo_clips=plan_cost["max_veo_calls"], budget_usd=limit,
                    veo_guard=plan_cost["max_veo_calls"])
    settings.VIDGEN_WORK_ROOT.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="ads-", dir=settings.VIDGEN_WORK_ROOT))
    notes: dict[int, list[str]] = {0: []}
    try:
        storage = cloud = None
        if real:
            storage = CloudStorageProvider()
            cloud = Cloud(budget, storage)

        dossier: Dossier = research(business, user_brief, cloud, budget)
        if cloud is not None:
            try:
                story = check_story(AdStory.model_validate(
                    cloud._json([plan_prompt(dossier, duration)], AdStory, "ads/story")
                ), duration)
                story_source = "gemini"
            except Exception as exc:
                raise AdError(f"story planning failed in production ({type(exc).__name__}); nothing was rendered") from exc
        else:
            story = offline_story(dossier, duration)
            story_source = "offline"

        track = choose_music(f"{user_brief} {story.style_bible}")
        _json(root / "dossier.json", dossier.model_dump())
        _json(root / "story.json", story.model_dump())
        lines = [f"# {story.title}", "", story.logline, "", f"Style: {story.style_bible}", ""]
        for seg, seconds in zip(story.segments, segment_seconds(duration)):
            lines += [f"## Segment {seg.index} — {seg.beat} ({seconds}s)", f"Camera: {seg.camera}", "", seg.veo_prompt, ""]
        (root / "storyboard.md").write_text("\n".join(lines), encoding="utf-8")

        cost_report = {"estimate": plan_cost, "budget_usd": limit, "music": {k: v for k, v in track.items() if k != "path"}}
        _json(root / "cost_report.json", {**cost_report, **budget.report()})
        preview = ["dossier.json", "story.json", "storyboard.md", "cost_report.json"]

        if not approved:
            for name in preview:
                _copy(root / name, out / name)
            return {
                "status": "awaiting_approval",
                "mode": "production" if real else "simulation",
                "message": "Review storyboard.md and cost_report.json, then rerun with --approve to render Veo segments.",
                "files": {name: str(out / name) for name in preview},
                "estimate": plan_cost,
                "research_status": dossier.research_status,
                "story_source": story_source,
            }

        size = CANVASES[aspect]
        raw = _render_takes(story, plan_cost["segments"], aspect, budget, cloud, storage, root, notes,
                            simulation=not real)
        seconds = segment_seconds(duration)
        paths = []
        for i in range(1, plan_cost["segments"] + 1):
            dest = root / f"shot-{i}.mp4"
            _conform(raw[i], dest, seconds[i - 1], size)
            paths.append(dest)

        mix = _music_bed(track, duration, root)
        final_name = f"final_{aspect.replace(':', 'x')}.mp4"
        faults = master(paths, mix, [], size, duration, root, root / final_name)
        info = probe(str(root / final_name))
        quality = {
            "passed": not faults,
            "failures": faults,
            "duration_sec": round(info["video_duration"], 3),
            "resolution": f"{info['width']}x{info['height']}",
            "fps": info["fps"],
            "segments": plan_cost["segments"],
        }
        _json(root / "quality_report.json", quality)
        _json(root / "cost_report.json", {**cost_report, **budget.report(), "notes": notes})

        delivered = preview + ["quality_report.json", final_name]
        for name in delivered:
            _copy(root / name, out / name)
        if faults:
            raise AdError("Quality bar failed: " + "; ".join(faults))
        return {
            "status": "completed" if not any(notes.values()) else "completed_with_warnings",
            "mode": "production" if real else "simulation",
            "files": {name: str(out / name) for name in delivered},
            "quality": quality,
            "cost_report": {**cost_report, **budget.report()},
            "research_status": dossier.research_status,
            "story_source": story_source,
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)
