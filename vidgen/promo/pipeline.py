"""Paid-editor promo pipeline: animatic approval gate, Veo I2V / client footage, motion QA, and quality bar."""
from __future__ import annotations

from google.genai import types
import hashlib
import json

import logging
import math
import shutil
import sys
from typing import Any

from vidgen.utils.retry import call_with_retry
from vidgen.utils.evidence import digest, export_evidence, write_json, subject_motion
from .direction import direct
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont, ImageOps

from vidgen.config import settings
from vidgen.providers.storage import CloudStorageProvider
from vidgen.utils.media import base, probe, run, volume_levels

from . import compositor
from .brief import CANVASES, Assets, Brief, prepare_assets
from .budget import Budget, BudgetExhausted
from .cloud import MOTION, Cloud
from .qa import QualityBarError, Rubric, evaluate_quality_bar, motion_quality_check
from .storyboard import Storyboard, offline_plan
from .voice import FPS, captions, choose_music, loudness, mix, plan_voice, schedule, write_srt

PIPELINE_VERSION = "promo-3"
log = logging.getLogger(__name__)


class Cache:
    def __init__(self, storage, key: str):
        self.storage = storage
        self.prefix = f"promo/cache/{PIPELINE_VERSION}/{key}"

    def fetch(self, name: str, dest: Path) -> bool:
        if self.storage is None:
            return False
        remote = f"gs://{settings.GCS_BUCKET}/{self.prefix}/{name}"
        try:
            if self.storage.exists(remote):
                self.storage.download(remote, str(dest), max_bytes=120 * 1024 * 1024)
                return True
        except Exception:
            log.warning("Cache read failed for %s", name)
        return False

    def save(self, name: str, src: Path) -> None:
        if self.storage is not None:
            try:
                self.storage.upload(str(src), f"{self.prefix}/{name}")
            except Exception:
                log.warning("Cache write failed for %s", name)


@dataclass
class ReviewLog:
    selected: str
    window: dict | None = None
    notes: list[str] = field(default_factory=list)
    grades: list[tuple[str, Rubric]] = field(default_factory=list)
    renditions: dict[str, str] = field(default_factory=dict)


def _json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _cache_key(brief: Brief, assets: Assets) -> str:
    data = brief.model_dump(exclude={"logo", "images", "clips"})
    return hashlib.sha256(json.dumps([
        PIPELINE_VERSION, data, assets.digest, settings.PROMO_GEMINI_MODEL,
        settings.PROMO_GEMINI_LOCATION, settings.PROMO_VEO_MODEL, settings.PROMO_QA_THRESHOLD,
    ], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def _plan(brief: Brief, assets: Assets, cache: Cache, cloud: Cloud | None, root: Path, bpm: float,
          brand_context: dict | None = None,
          creative_concept: Any | None = None,
          visual_plan: Any | None = None,
          disable_cache: bool = False):
    dest = root / "storyboard-cache.json"
    if not disable_cache and cache.fetch("storyboard.json", dest):
        try:
            return Storyboard.model_validate_json(dest.read_text()).for_brief(brief), "cache"
        except ValueError:
            log.warning("Cached storyboard failed validation")
    
    if cloud:
        try:
            plan = cloud.plan(
                brief, assets.images, assets.posters,
                brand_context=brand_context,
                creative_concept=creative_concept,
                visual_plan=visual_plan,
            )
            _json(dest, plan.model_dump())
            cache.save("storyboard.json", dest)
            return plan, "gemini"
        except Exception as exc:
            raise RuntimeError("Gemini storyboard failed after bounded retries") from exc

    return offline_plan(brief, bpm=bpm), "local"


def _sheet(pictures: dict[int, compositor.Picture], root: Path, shots) -> None:
    """Render a multi-row contact sheet of all keyframes for review before any Veo call."""
    cols = 5
    rows = math.ceil(len(shots) / cols)
    tile_w, tile_h = 280, 260
    pad_x, pad_y = 18, 64
    sheet = Image.new("RGB", (cols * (tile_w + pad_x) + pad_x, rows * (tile_h + pad_y) + 20), "#101722")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(str(settings.PROMO_ASSETS / "fonts" / "Inter-Bold.otf"), 18)
    for index, shot in enumerate(shots, 1):
        picture = pictures[index]
        r, c = divmod(index - 1, cols)
        x = pad_x + c * (tile_w + pad_x)
        y = 16 + r * (tile_h + pad_y)
        with Image.open(picture.still) as image:
            sheet.paste(ImageOps.fit(image.convert("RGB"), (tile_w, tile_h)), (x, y))
        draw.text((x, y + tile_h + 6), f"#{index} {shot.beat.upper()} ({shot.duration:.2f}s)", fill="#ffffff", font=font)
        draw.text((x, y + tile_h + 30), f"{picture.source} · {shot.edit_technique}", fill="#a8c6e0", font_size=13)
    sheet.save(root / "contact_sheet.jpg", quality=90)


def _scores(cloud, frames, brief, stage, records) -> dict[int, Rubric]:
    if not cloud or not frames:
        return {}
    try:
        context = (f"Business: {brief.business_name}. Product or service: {brief.product_or_service}. "
                   f"Source by shot: " + ", ".join(f"{i}={records[i].selected}" for i in frames))
        results = cloud.review(frames, context, stage=stage)
    except Exception as exc:
        for i in frames:
            records[i].notes.append(f"{stage} review unavailable ({type(exc).__name__})")
        return {}
    for i in frames:
        if i in results:
            records[i].grades.append((stage, results[i]))
        else:
            records[i].notes.append(f"{stage} review returned no valid score")
    return results


def _frames(path: Path, root: Path, index: int) -> list[Path]:
    length = probe(str(path))["video_duration"]
    if length < 0.5:
        raise ValueError("video is shorter than 0.5s")
    frames = []
    for label, fraction in enumerate((.08, .30, .52, .74, .92)):
        dest = root / f"review-{index}-{label}.jpg"
        run(base("-ss", f"{length * fraction:.3f}", "-i", str(path), "-frames:v", "1",
                 "-vf", "scale=640:-2", "-threads", "1", str(dest)))
        frames.append(dest)
    return frames


def _initial_pictures(plan: Storyboard, brief: Brief, assets: Assets, root: Path) -> tuple[dict[int, compositor.Picture], dict[int, ReviewLog]]:
    pictures: dict[int, compositor.Picture] = {}
    records: dict[int, ReviewLog] = {}
    end_preview = root / "end-card.jpg"
    
    # We create a dummy image to serve as a placeholder for missing assets
    from PIL import Image
    dummy_path = root / "dummy_placeholder.jpg"
    if not dummy_path.exists():
        Image.new("RGB", (720, 720), (128, 128, 128)).save(dummy_path)
    
    try:
        compositor.end_card(brief, assets, CANVASES[brief.aspect_ratios[0]], end_preview)
    except Exception as e:
        Image.new("RGB", CANVASES[brief.aspect_ratios[0]], (0, 0, 0)).save(end_preview)

    for i, shot in enumerate(plan.shots, 1):
        if shot.source == "end_card":
            pic = compositor.Picture(end_preview, "end_card")
        elif shot.source == "client_video":
            idx = (shot.asset_index or 1) - 1
            poster = assets.posters[idx] if idx < len(assets.posters) else dummy_path
            clip = assets.clips[idx] if idx < len(assets.clips) else dummy_path
            pic = compositor.Picture(poster, "client_video", clip, crop_variant=shot.crop_variant)
        else:
            idx = (shot.asset_index or 1) - 1
            img = assets.images[idx] if idx < len(assets.images) else dummy_path
            pic = compositor.Picture(img, shot.source, crop_variant=shot.crop_variant)
        pictures[i] = pic
        records[i] = ReviewLog(pic.source)
    return pictures, records


_MOTION_FAMILY = {
    "push_in": "zoom",
    "pull_back": "zoom",
    "pan_left": "pan",
    "pan_right": "pan",
    "whip_pan": "pan",
    "steam": "ambient",
    "light_sweep": "ambient",
    "static": "ambient",
}
_CONTRASTING_MOTION = {
    "push_in": ("pan_right", "pan_left", "pull_back"),
    "pull_back": ("pan_left", "pan_right", "push_in"),
    "pan_left": ("push_in", "pull_back", "pan_right"),
    "pan_right": ("push_in", "pull_back", "pan_left"),
    "whip_pan": ("push_in", "pull_back", "pan_left"),
    "steam": ("pan_right", "push_in", "pan_left"),
    "light_sweep": ("push_in", "pan_right", "pull_back"),
    "static": ("pan_right", "push_in", "pull_back"),
}


def _select_veo_targets(
    plan: Storyboard,
    max_veo_clips: int,
    *,
    clips_per_photo: int = 2,
) -> tuple[list[int], dict[int, int], dict[int, str]]:
    """Choose up to max_veo_clips image_to_video shots, prioritizing up to 2 distinct-motion clips per photo.

    Returns (target_shot_indices, reuse_map, target_motions) where:
    - target_shot_indices: sorted 1-based shot indices that get fresh Veo clips.
    - reuse_map[shot_idx] = donor_shot_idx, balanced so no clip appears > 2 times when 2 clips/photo fit.
    - target_motions[shot_idx] = distinct Veo motion key for each targeted clip.
    """
    i2v_shots = [i for i, shot in enumerate(plan.shots, 1) if shot.source == "image_to_video"]
    if max_veo_clips <= 0 or not i2v_shots:
        return [], {}, {}

    shots_by_asset: dict[int, list[int]] = {}
    for i in i2v_shots:
        asset = plan.shots[i - 1].asset_index or 1
        shots_by_asset.setdefault(asset, []).append(i)

    targets: list[int] = []
    by_asset_targets: dict[int, list[int]] = {asset: [] for asset in shots_by_asset}
    target_motions: dict[int, str] = {}

    def _pick_motion(asset: int, base_motion: str) -> str:
        used = {target_motions[t] for t in by_asset_targets[asset]}
        if base_motion not in used:
            return base_motion
        for alt in _CONTRASTING_MOTION.get(base_motion, ("pan_right", "push_in", "pull_back", "pan_left")):
            if alt not in used:
                return alt
        return base_motion

    # Pass 1: 1st clip per distinct source photo.
    for asset, asset_shots in shots_by_asset.items():
        if len(targets) >= max_veo_clips:
            break
        first = asset_shots[0]
        targets.append(first)
        by_asset_targets[asset].append(first)
        target_motions[first] = plan.shots[first - 1].motion

    # Pass 2: up to clips_per_photo (default 2) per distinct photo, preferring contrasting motion families.
    for _round in range(1, max(1, clips_per_photo)):
        for asset, asset_shots in shots_by_asset.items():
            if len(targets) >= max_veo_clips:
                break
            remaining = [i for i in asset_shots if i not in by_asset_targets[asset]]
            if not remaining:
                continue
            used_motions = {target_motions[t] for t in by_asset_targets[asset]}
            used_families = {_MOTION_FAMILY.get(m, m) for m in used_motions}

            def _contrast_rank(shot_idx: int) -> tuple[int, int]:
                m = plan.shots[shot_idx - 1].motion
                fam = _MOTION_FAMILY.get(m, m)
                if m not in used_motions and fam not in used_families:
                    if ("zoom" in used_families and fam == "pan") or ("pan" in used_families and fam == "zoom"):
                        return (0, shot_idx)
                    return (1, shot_idx)
                if m not in used_motions:
                    return (2, shot_idx)
                return (3, shot_idx)

            chosen = min(remaining, key=_contrast_rank)
            chosen_motion = _pick_motion(asset, plan.shots[chosen - 1].motion)
            targets.append(chosen)
            by_asset_targets[asset].append(chosen)
            target_motions[chosen] = chosen_motion

    # Pass 3: fill any leftover budget if max_veo_clips exceeds clips_per_photo * distinct photos.
    for i in i2v_shots:
        if len(targets) >= max_veo_clips:
            break
        if i not in targets:
            asset = plan.shots[i - 1].asset_index or 1
            chosen_motion = _pick_motion(asset, plan.shots[i - 1].motion)
            targets.append(i)
            by_asset_targets[asset].append(i)
            target_motions[i] = chosen_motion

    # Balance reuse across donors of the same photo (least-used first, then widest separation in the edit).
    uses: dict[int, int] = {t: 1 for t in targets}
    reuse_map: dict[int, int] = {}
    for i in i2v_shots:
        if i in targets:
            continue
        asset = plan.shots[i - 1].asset_index or 1
        donors = by_asset_targets.get(asset, [])
        if donors:
            donor = min(donors, key=lambda d: (uses[d], -abs(i - d), d))
            reuse_map[i] = donor
            uses[donor] += 1

    return sorted(targets), reuse_map, target_motions


def _populate_clips(
    plan: Storyboard,
    pictures: dict[int, compositor.Picture],
    records: dict[int, ReviewLog],
    brief: Brief,
    assets: Assets,
    root: Path,
    cache: Cache,
    cloud: Cloud | None,
    windows,
    *,
    real: bool,
    max_veo_clips: int | None = None,
) -> tuple[dict[int, compositor.Picture], dict[int, ReviewLog]]:
    """Populate real Veo I2V clips (in approved production) or motion-rich simulation clips, with motion QA & fallback crop."""
    threshold = settings.PROMO_QA_THRESHOLD
    aspect = "9:16" if brief.aspect_ratios[0] == "9:16" else "16:9"
    primary_size = CANVASES[brief.aspect_ratios[0]]

    # 1. Validate client_video shots with motion_quality_check; fallback to alternate crop if needed.
    for i, shot in enumerate(plan.shots, 1):
        pic = pictures[i]
        if pic.source != "client_video" or pic.video is None:
            continue
        check = motion_quality_check(pic.video)
        if not check["passed"]:
            records[i].notes.append(f"client_video motion check flagged ({', '.join(check['faults'])}); switching to fallback crop")
            pictures[i] = compositor.Picture(pic.still, "fallback", pic.video,
                                             reason="motion_fallback_crop",
                                             crop_variant=(shot.crop_variant + 2) % 6)
            records[i].selected = "fallback"

    # 2. Image-to-video shots
    i2v_shots = [i for i, shot in enumerate(plan.shots, 1) if shot.source == "image_to_video"]
    if not real:
        # Simulation mode: synthesize motion-rich 4s clips from each client photo so quality checks are real.
        sim_cache: dict[tuple[int, str], Path] = {}
        for i in i2v_shots:
            shot = plan.shots[i - 1]
            pic = pictures[i]
            key = (shot.asset_index or 1, shot.motion)
            if key not in sim_cache:
                clip_path = root / f"sim-i2v-img{key[0]}-{key[1]}.mp4"
                compositor.simulate_i2v_clip(pic.still, shot.motion, primary_size, 4.0, root, clip_path,
                                             variant=shot.crop_variant)
                sim_cache[key] = clip_path
            clip_path = sim_cache[key]
            check = motion_quality_check(clip_path)
            if not check["passed"]:
                # Retry once with alternate framing, then fallback to a different crop of the same source clip.
                alt_variant = (shot.crop_variant + 2) % 6
                retry_path = root / f"sim-i2v-retry-{i}.mp4"
                compositor.simulate_i2v_clip(pic.still, "pan_right" if shot.motion == "push_in" else "push_in",
                                             primary_size, 4.0, root, retry_path, variant=alt_variant)
                retry_check = motion_quality_check(retry_path)
                if retry_check["passed"]:
                    pictures[i] = compositor.Picture(pic.still, "image_to_video", retry_path, crop_variant=alt_variant)
                    records[i].notes.append(f"motion check failed ({', '.join(check['faults'])}); retried shot {i} succeeded")
                else:
                    pictures[i] = compositor.Picture(pic.still, "fallback", clip_path,
                                                     reason="fallback_crop", crop_variant=(alt_variant + 1) % 6)
                    records[i].notes.append("motion check failed after retry; fell back to alternate crop of source clip")
                    records[i].selected = "fallback"
            else:
                pictures[i] = compositor.Picture(pic.still, "image_to_video", clip_path, crop_variant=shot.crop_variant)
        return pictures, records

    # Production mode (approved=True): call Veo I2V (4s per clip) up to max_veo_clips,
    # generating up to 2 distinct-motion clips per source photo so no clip appears more than twice.
    if cloud is None:
        raise RuntimeError("Cloud provider unavailable in production mode")

    veo_cap = settings.MAX_VEO_CLIPS if max_veo_clips is None else int(max_veo_clips)
    targets, reuse_map, target_motions = _select_veo_targets(plan, veo_cap)

    corrections: dict[int, str] = {}
    pending = set(targets)
    for attempt in range(3):
        takes, review_frames = {}, {}
        for i in sorted(pending):
            shot = plan.shots[i - 1]
            effective_motion = target_motions.get(i, shot.motion)
            effective_shot = shot if effective_motion == shot.motion else shot.model_copy(update={"motion": effective_motion})
            pic = pictures[i]
            video = root / f"take-{i}-{attempt}.mp4"
            remote = f"gs://{settings.GCS_BUCKET}/{cache.prefix}/takes/{i}/{uuid4().hex}/"
            cache_name = f"take-{i}-{effective_motion}.mp4"
            cached = attempt == 0 and cache.fetch(cache_name, video)
            try:
                if not cached:
                    cloud.take(effective_shot, i, pic.still, video, remote, aspect, 4, attempt, corrections.get(i, ""))
                check = motion_quality_check(video)
                if not check["passed"]:
                    corrections[i] = ", ".join(check["faults"])
                    records[i].notes.append(f"take {attempt + 1} failed motion check: {corrections[i]}")
                    continue
                review_frames[i] = [video] if isinstance(cloud, Cloud) else _frames(video, root, i)
                takes[i] = (video, cached)
            except BudgetExhausted as exc:
                records[i].notes.append(str(exc))
                pending.discard(i)
            except Exception as exc:
                records[i].notes.append(f"take {attempt + 1} unavailable ({type(exc).__name__})")
                pending.discard(i)
        grades = _scores(cloud, review_frames, brief, f"video take {attempt + 1}", records)
        for i, (video, cached) in takes.items():
            grade = grades.get(i)
            if grade is not None and grade.passes(threshold):
                pictures[i] = compositor.Picture(pictures[i].still, "image_to_video", video,
                                                 crop_variant=plan.shots[i - 1].crop_variant)
                if not cached:
                    effective_motion = target_motions.get(i, plan.shots[i - 1].motion)
                    cache.save(f"take-{i}-{effective_motion}.mp4", video)
                pending.discard(i)
            else:
                corrections[i] = grade.notes(threshold) if grade else "required review unavailable"
                records[i].notes.append(f"take {attempt + 1} rejected by visual review")
        if not pending:
            break

    # Assign reused Veo clips to shots sharing the same source photo (balanced so no clip appears > 2 times).
    clip_uses: dict[int, int] = {t: 1 for t in targets if pictures[t].video is not None}
    for i, donor in reuse_map.items():
        chosen = donor if pictures[donor].video is not None else None
        if chosen is None:
            asset = plan.shots[i - 1].asset_index or 1
            alternatives = [
                t for t in targets
                if (plan.shots[t - 1].asset_index or 1) == asset
                and pictures[t].video is not None
                and clip_uses.get(t, 0) < 2
            ]
            if alternatives:
                chosen = min(alternatives, key=lambda d: (clip_uses.get(d, 0), -abs(i - d), d))
        if chosen is not None and pictures[chosen].video is not None:
            pictures[i] = compositor.Picture(
                pictures[i].still, "image_to_video", pictures[chosen].video,
                reason=f"reused_from_shot_{chosen}",
                crop_variant=plan.shots[i - 1].crop_variant,
            )
            clip_uses[chosen] = clip_uses.get(chosen, 1) + 1
            records[i].notes.append(f"reused Veo clip from shot {chosen} with distinct edit/crop (--max-veo-clips={veo_cap})")
        else:
            pending.add(i)

    # Fallback for any shot whose Veo retries still failed or had no Veo clip within cap.
    unfilled = pending | {i for i in i2v_shots if pictures[i].video is None}
    for i in sorted(unfilled):
        pic = pictures[i]
        alt_variant = (plan.shots[i-1].crop_variant + 2) % 6
        # A diagnostic placeholder carries no video and cannot be composited.
        pictures[i] = compositor.Picture(pic.still, "fallback", None, reason="rejected", crop_variant=alt_variant)
        records[i].selected = "fallback"
        records[i].notes.append("fallback blocked after retries. No accepted moving source")

    return pictures, records


def require_eligible(pictures):
    used = set()
    for i, pic in pictures.items():
        if pic.source == "end_card":
            continue
        if pic.source not in ("image_to_video", "client_video") or not pic.video or pic.reason:
            raise QualityBarError(f"shot {i} lacks an approved moving take")
        key = digest(pic.video)
        if key in used:
            raise QualityBarError(f"shot {i} duplicates a previous take")
        used.add(key)


def _copy_to_out(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=".promo-", dir=dest.parent, delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        shutil.copyfile(src, staged)
        staged.replace(dest)
    finally:
        staged.unlink(missing_ok=True)


def _report(records, versions, voice_sources, plan_source, track, notes, quality_report, dest):
    lines = [
        "# Promotional video QA",
        "",
        f"- Storyboard source: {plan_source}",
        f"- Music: {track['title']} ({track['license']}, {track['bpm']} BPM)",
        f"- Music source: {track['source']}",
        f"- Quality bar passed: {quality_report.get('passed')}",
        f"- Cuts: {quality_report.get('cut_count')} ({quality_report.get('cuts_per_30s')}/30s), "
        f"longest hold: {quality_report.get('longest_hold_sec')}s, hook: {quality_report.get('hook_duration_sec')}s",
        f"- Frozen frames: {quality_report.get('frozen_frame_pct')}%",
        f"- Audio: {quality_report.get('audio_loudness_lufs')} LUFS, "
        f"TP {quality_report.get('audio_true_peak_dbtp')} dBTP, LRA {quality_report.get('audio_lra_lu')} LU",
        "",
        "## Per shot",
        "",
    ]
    for i, record in records.items():
        lines += [f"### Shot {i} — {record.selected}", "", f"- Voice: {voice_sources[i - 1]}"]
        lines += [f"- {ratio}: {source}" for ratio, source in record.renditions.items()]
        lines += [f"- {note}" for note in record.notes]
        for stage, grade in record.grades:
            lines.append(f"- {stage}")
            for key, value in grade.model_dump(exclude={"index"}).items():
                lines.append(f"  - {key}: {value['score']}/5 — {value['reason']}")
        lines.append("")
    lines += ["## Output checks", ""]
    for ratio, result in versions.items():
        lines.append(f"- {ratio}: " + ("; ".join(result) if result else "passed"))
    lines.extend(f"- {note}" for note in notes)
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate(
    brief: Brief,
    *,
    out: Path,
    base_dir: Path | None = None,
    simulation: bool = False,
    approved: bool = False,
    stop_for_approval: bool = False,
    max_veo_clips: int | None = None,
    publish_prefix: str | None = None,
    disable_cache: bool = False,
    resume: bool = False,
    autonomous: bool = False,
) -> dict:
    """Render a paid-editor promo.

    In production (real=True), stops after generating keyframes + low-res animatic + voice_options/
    until approved=True, guaranteeing zero Veo calls before preview approval.
    """
    import time
    _start_time = time.time()
    
    def log_timing(stage: str):
        elapsed = time.time() - _start_time
        msg = f"[TIMING] {stage}: {elapsed:.2f}s since start"
        log.info(msg)
        print(msg, file=sys.stderr, flush=True)  # Force stdout flush
    
    simulation = simulation or brief.simulation
    autonomous = autonomous or brief.autonomous
    stop_for_approval = stop_for_approval or brief.stop_for_approval
    if simulation and any(v.startswith("gs://") for v in (brief.logo, *brief.images, *brief.clips)):
        raise ValueError("explicit simulation requires local or inline assets")
    log_timing("Pipeline start")
    
    log.info("=" * 80)
    log.info(f"STARTING PROMO PIPELINE v{PIPELINE_VERSION}")
    log.info(f"Mode: {'PRODUCTION' if settings.is_production and not simulation else 'SIMULATION'}")
    log.info(f"Brief: {brief.business_name} - {brief.duration}s")
    log.info(f"Output: {out}")
    log.info("=" * 80)
    
    log_timing("After imports and logging setup")
    
    real = settings.is_production and not simulation
    effective_veo_cap = settings.MAX_VEO_CLIPS if max_veo_clips is None else int(max_veo_clips)
    # With production flags but no owner grant the manual preview stays entirely local.
    if real and not (settings.OWNER_RUN_ID and settings.OWNER_BUDGET_USD):
        if approved or autonomous:
            raise BudgetExhausted("missing owner grant and budget")
        stop_for_approval, real = True, False
    limit = min(float(settings.JOB_BUDGET_USD), brief.budget_usd or float("inf"))
    budget = Budget(real, max_veo_clips=effective_veo_cap, budget_usd=limit)
    
    log.info(f"Budget: real={real}, max_veo_clips={effective_veo_cap}")
    log_timing("Budget initialized")
    
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    settings.VIDGEN_WORK_ROOT.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="promo-", dir=settings.VIDGEN_WORK_ROOT))
    notes = []
    
    log.info(f"Work directory: {root}")
    
    try:
        storage = None
        cloud = None
        if real or publish_prefix or any(value.startswith("gs://") for value in (brief.logo, *brief.images, *brief.clips)):
            try:
                storage = CloudStorageProvider()
            except Exception as exc:
                notes.append(f"Cloud Storage unavailable ({type(exc).__name__})")
        if real:
            budget.bind_owner(storage)
            try:
                cloud = Cloud(budget, storage)
                log_timing("Cloud client (Gemini/Veo) initialized")
            except Exception as exc:
                raise RuntimeError("production provider unavailable") from exc

        if brief.story and not brief.business_name:
            if cloud:
                log.info(f"Expanding story into brief: {brief.story}")
                prompt = (f"The user provided a short story/topic: '{brief.story}'\n"
                          "Expand this into a structured 15s commercial brief.\n"
                          "Provide: business_name, product_or_service, offer, target_audience, tone, cta_text.\n"
                          "Return JSON only.")
                
                try:
                    response = call_with_retry(
                        lambda: cloud.client.models.generate_content(
                            model=settings.PROMO_GEMINI_MODEL,
                            contents=prompt,
                            config=types.GenerateContentConfig(response_mime_type="application/json")
                        ),
                        "gemini", settings.PROMO_GEMINI_MODEL, "expand_brief", max_attempts=2,
                        before_attempt=lambda: budget.reserve("gemini", "expand_brief")
                    )
                    import json

                    expanded = json.loads(response.text)
                    brief_dict = brief.model_dump()
                    brief_dict.update({k: v for k, v in expanded.items() if k in brief_dict and v})
                    brief = Brief.model_validate(brief_dict)
                    log.info(f"Expanded brief: {brief.business_name}")
                except Exception as e:
                    log.warning(f"Failed to expand brief: {e}")
            else:
                log.info("Simulation mode: using dummy brief fields for story.")
                brief_dict = brief.model_dump()
                brief_dict.update({
                    "business_name": "Simulated Brand",
                    "product_or_service": "Simulated Product",
                    "offer": "Simulated Offer",
                    "target_audience": "Simulated Audience",
                    "tone": "Simulated Tone",
                    "cta_text": "Simulated CTA"
                })
                brief = Brief.model_validate(brief_dict)

        assets = prepare_assets(brief, root, base_dir, storage)
        cache_key = _cache_key(brief, assets)
        mode = "production" if real else "simulation"
        state_path = out / "job_state.json"
        run_key = f"{mode}/{cache_key}/{autonomous}"
        if resume:
            state = json.loads(state_path.read_text())
            if state["key"] != run_key:
                raise ValueError("inputs, mode or configuration changed. Use a fresh output directory")
            if state["status"] == "verified_export" and all(
                (out / name).is_file() and digest(out / name) == sha for name, sha in state["files"].items()
            ):
                return {"status": "resumed", "mode": mode, "files": {k: str(out / k) for k in state["files"]},
                        "quality_report": json.loads((out / "quality_report.json").read_text()),
                        "cost_report": json.loads((out / "cost_report.json").read_text())}
        elif autonomous and (state_path.exists() or any(out.glob("final_*.mp4"))):
            raise ValueError("use --resume or a fresh output directory")
        state = {"key": run_key, "status": "planning", "mode": mode, "autonomous": autonomous}
        write_json(state_path, state)
        cache = Cache(storage if real and not disable_cache else None, cache_key)
        track = choose_music(brief.tone)

        # === PHASE 1: BRAND VALIDATION ===
        # Validate brand assets BEFORE any paid generation
        from vidgen.promo.brand_validator import BrandValidator, BrandValidationError
        
        validator = BrandValidator(strict=(real))
        
        # For filename validation, use original paths from brief (before normalization)
        # Normalized paths are always logo.png, image-N.jpg, clip-N.mp4
        original_logo_path = "inline" if brief.logo.startswith("data:") else Path(brief.logo).name
        
        validation = validator.validate(
            company_name=brief.business_name,
            logo_path=assets.logo if assets.logo else None,
            original_logo_filename=original_logo_path,
            image_paths=list(assets.images),
            video_paths=list(assets.clips),
            cta_url=brief.cta_url if hasattr(brief, 'cta_url') else None,
            production_mode=(real),
        )
        
        if not validation.passed:
            if real:
                log.error(f"Brand validation failed: {validation.failures}")
                raise BrandValidationError(validation)
            else:
                # Simulation mode: log warnings but continue
                for warning in validation.warnings:
                    notes.append(f"[Brand Validation] {warning}")
                for failure in validation.failures:
                    notes.append(f"[Brand Validation WOULD BLOCK] {failure}")
        else:
            if validation.warnings:
                for warning in validation.warnings:
                    notes.append(f"[Brand Validation] {warning}")

        # === PHASE 2: BRAND INTELLIGENCE ===
        # Build brand profile from brief using the intelligence layer.
        # This enriches planning and is stored in plan.json for transparency.
        brand_profile_data: dict = {}
        try:
            from vidgen.cinematic.intelligence import BrandAnalyst
            brief_dict = {
                "business_name": brief.business_name,
                "cta_text": brief.cta_text,
                "cta_url": brief.cta_url,
                "cta_phone": brief.cta_phone,
                "product_or_service": brief.product_or_service,
                "offer": brief.offer,
                "target_audience": brief.target_audience,
                "tone": brief.tone,
                "brand_colors": brief.brand_colors.model_dump(),
                "language": brief.language,
                "marketing_objective": f"Create a {brief.duration}s commercial for {brief.business_name}",
            }
            brand_profile_data = BrandAnalyst()(brief_dict).model_dump()
        except Exception as exc:
            notes.append(f"BrandAnalyst unavailable ({type(exc).__name__})")
        
        # === PHASE 3: CREATIVE DIRECTION ===
        # Generate multiple commercial concepts and select the strongest
        from vidgen.promo.creative_intel import CommercialCreativeDirector, VisualDeveloper
        from vidgen.cinematic.intelligence.models import BrandProfile, CommercialConcept, VisualDevelopment
        
        concept_set = None
        brand_profile = None
        selected_concept: CommercialConcept | None = None
        visual_plan: VisualDevelopment | None = None
        
        try:
            creative_director = CommercialCreativeDirector(
                cloud.client if cloud else None,
                budget
            )
            
            brand_profile = BrandProfile.model_validate(brand_profile_data) if brand_profile_data else None
            
            if brand_profile:
                concept_set = creative_director(
                    brief=brief_dict,
                    brand_profile=brand_profile,
                    duration=brief.duration,
                    voice_enabled=brief.uses_voiceover,
                    num_concepts=3,
                )
                
                if brief.concept_id:
                    concept_set.selected_index = brief.concept_id - 1
                    concept_set.selection_rationale = "Locked by the caller"
                selected_concept = concept_set.selected_concept
                notes.append(f"Creative Director selected: '{selected_concept.title}' (score: {concept_set.selected_score.total_score}/70)")
                
                # Generate visual development plan for selected concept
                visual_developer = VisualDeveloper(
                    cloud.client if cloud else None,
                    budget
                )
                
                visual_plan = visual_developer(
                    concept=selected_concept,
                    brand_profile=brand_profile,
                    duration=brief.duration,
                    storyboard=None,  # Will be created next
                )
                
                notes.append(f"Visual Developer created {len(visual_plan.shots)} unique shot prompts")
            else:
                notes.append("Skipping Creative Director (no brand profile)")
        except Exception as exc:
            if real or autonomous:
                raise
            log.warning("Creative intelligence unavailable", exc_info=True)
            notes.append(f"Creative intelligence unavailable ({type(exc).__name__})")
            selected_concept = None
            visual_plan = None

        # === PHASE 4: STORYBOARD GENERATION ===
        plan, plan_source = _plan(
            brief, assets, cache, cloud, root, bpm=track["bpm"],
            brand_context=brand_profile_data or None,
            creative_concept=selected_concept,
            visual_plan=visual_plan,
            disable_cache=disable_cache,
        )
        
        if autonomous:
            if not concept_set:
                raise ValueError("no validated concept available")
            plan = direct(plan, brief, concept_set.selected_index + 1, local=not real)
        # Save any repairs that were applied
        from vidgen.utils.gemini_schema import get_repairs_log
        repairs = get_repairs_log()
        if repairs:
            _json(root / "plan_repairs.json", repairs)
            log.info(f"Logged {len(repairs)} structural repairs to plan_repairs.json")
        
        plan_key = hashlib.sha256(plan.model_dump_json().encode()).hexdigest()[:24]
        cache = Cache(cache.storage, f"{cache_key}/{plan_key}")

        lines, voice_options = plan_voice(plan, brief, budget, root)
        windows = schedule(plan, lines, brief.duration, track["bpm"])
        if autonomous and any(w.speed > 1.18 for w in windows):
            raise ValueError("narration cannot fit this edit at intelligible speed")
        cues = captions(plan, lines, windows)
        voice_sources = [line.source if line is not None else "none" for line in lines]
        write_srt(cues, root / "captions.srt")
        master_mix, sfx_events = mix(plan, lines, windows, track, brief.duration, root)
        if any(line is not None and volume_levels(str(line.path))[0] < -50 for line in lines):
            raise ValueError("narration is silent")

        # Always generate keyframes (contact_sheet.jpg) + low-res animatic BEFORE any Veo call.
        pictures, records = _initial_pictures(plan, brief, assets, root)
        
        # === PHASE 5: IMAGEN KEYFRAME GENERATION ===
        # Generate unique keyframes for each shot using VisualDeveloper prompts
        # This replaces placeholder/repeated client images with narrative-specific scenes
        if cloud and visual_plan and hasattr(visual_plan, 'shots'):
            imagen_generated = 0
            for i, shot in enumerate(plan.shots, 1):
                # Only generate for image_to_video and ken_burns shots (not end_card or client_video)
                if shot.source in ("image_to_video", "ken_burns_accent") and i <= len(visual_plan.shots):
                    visual_prompt = visual_plan.shots[i - 1]
                    keyframe_path = root / f"keyframe_shot_{i}.jpg"
                    
                    try:
                        # Use VisualDeveloper's full_prompt for Imagen generation
                        cloud.keyframe(
                            shot=shot,
                            brief=brief,
                            dest=keyframe_path,
                            aspect=brief.aspect_ratios[0],
                            index=i,
                            notes=visual_prompt.full_prompt,  # Shot-specific visual description
                        )
                        
                        if keyframe_path.exists():
                            # Replace placeholder/client image with generated keyframe
                            pictures[i] = compositor.Picture(
                                keyframe_path,
                                "image_to_video",
                                crop_variant=shot.crop_variant
                            )
                            records[i].selected = "imagen_generated"
                            records[i].notes.append(f"Imagen keyframe generated: {visual_prompt.subject}")
                            imagen_generated += 1
                            log.info(f"Generated keyframe {i}: {visual_prompt.subject}")
                    
                    except Exception as exc:
                        log.warning(f"Imagen keyframe {i} generation failed: {exc}")
                        records[i].notes.append(f"Imagen generation failed ({type(exc).__name__}), using client asset")
                        # Keep original picture from _initial_pictures
            
            if imagen_generated > 0:
                notes.append(f"Generated {imagen_generated} unique Imagen keyframes")
        
        _sheet(pictures, root, plan.shots)
        compositor.render_animatic(
            plan, pictures, windows, master_mix, brief, assets,
            CANVASES[brief.aspect_ratios[0]], root, root / "animatic.mp4",
        )

        # Compute Veo budget preview so the user sees exact Veo spend before approval.
        # Calculate effective max clips from REMAINING DOLLAR BUDGET, not hardcoded count
        spent_so_far = float(budget.total)
        remaining_budget_usd = float(budget.limit) - spent_so_far
        veo_rate = float(settings.PROMO_VEO_USD_PER_SECOND)
        holdback = round((6 + math.ceil(len(plan.shots)/4)) * float(settings.PROMO_GEMINI_MAX_USD)
                         + 4 * veo_rate, 4) if real else 0
        max_clips_by_budget = max(0, int((remaining_budget_usd - holdback) / (4 * veo_rate))) if veo_rate > 0 else 0
        effective_veo_cap_dynamic = min(effective_veo_cap, max_clips_by_budget)
        
        if effective_veo_cap_dynamic < effective_veo_cap:
            notes.append(
                f"Veo clips limited by remaining budget: {effective_veo_cap_dynamic} clips "
                f"(${remaining_budget_usd:.2f} remaining / ${4 * veo_rate:.2f} per 4s clip)"
            )
        
        veo_targets, veo_reuse, veo_motions = _select_veo_targets(plan, effective_veo_cap_dynamic)
        distinct_photos = sorted({s.asset_index for s in plan.shots if s.source in ("image_to_video", "ken_burns_accent") and s.asset_index is not None})
        veo_rate = float(settings.PROMO_VEO_USD_PER_SECOND)
        veo_clips_schedule = [
            {
                "clip_index": clip_idx,
                "target_shot": shot_i,
                "asset_index": plan.shots[shot_i - 1].asset_index,
                "motion": veo_motions[shot_i],
                "motion_prompt": MOTION.get(veo_motions[shot_i], "smooth camera motion"),
                "used_by_shots": [shot_i] + sorted(s for s, donor in veo_reuse.items() if donor == shot_i),
                "appearances": 1 + sum(1 for donor in veo_reuse.values() if donor == shot_i),
            }
            for clip_idx, shot_i in enumerate(veo_targets, 1)
        ]
        veo_plan = {
            "veo_model": settings.PROMO_VEO_MODEL,
            "max_veo_clips": effective_veo_cap,
            "clips_per_photo_target": 2,
            "job_budget_usd": float(budget.limit),
            "distinct_source_photos": len(distinct_photos),
            "i2v_shot_count": sum(1 for s in plan.shots if s.source == "image_to_video"),
            "planned_veo_clips": len(veo_targets),
            "reused_i2v_shots": len(veo_reuse),
            "max_appearances_per_veo_clip": max((c["appearances"] for c in veo_clips_schedule), default=0),
            "clip_seconds": 4,
            "usd_per_second": veo_rate,
            "estimated_veo_usd": round(len(veo_targets) * 4 * veo_rate, 2),
            "reserved_review_and_repair_room_usd": holdback,
            "clips": veo_clips_schedule,
        }

        # Write plan & cost report for preview review.
        _json(root / "plan.json", {
            "pipeline_version": PIPELINE_VERSION,
            "concept_id": concept_set.selected_index + 1 if concept_set else None,
            "concepts": concept_set.model_dump() if concept_set else None,
            "decision_source": "locked" if brief.concept_id else "automatic" if autonomous else "manual workflow",
            "assets": validation.asset_hashes,
            "claims": {"offer": brief.offer, "product": brief.product_or_service, "source": "brief"},
            "source": plan_source,
            "duration": brief.duration,
            "voiceover_enabled": brief.uses_voiceover,
            "aspect_ratios": brief.aspect_ratios,
            "music": {k: v for k, v in track.items() if k != "path"},
            "sfx_events": sfx_events,
            "voice_options": voice_options,
            "veo_plan": veo_plan,
            "brand_profile": brand_profile_data or None,
            "shots": [
                {
                    **shot.model_dump(),
                    "index": i,
                    "start": round(w.start, 3),
                    "end": round(w.end, 3),
                    "frames": w.frames,
                    "voice_start": round(w.voice_start, 3),
                    "voice_speed": round(w.speed, 4),
                    "resolved_source": records[i].selected,
                    "voice_words": [asdict(word) for word in line.words] if line is not None else [],
                }
                for i, (shot, w, line) in enumerate(zip(plan.shots, windows, lines), 1)
            ],
        })
        _json(root / "cost_report.json", budget.report())

        # Copy voice_options/ into delivery dir whenever voiceover was rendered.
        delivered_voice_options: dict[str, str] = {}
        vo_dir = root / "voice_options"
        if vo_dir.is_dir():
            for item in sorted(vo_dir.iterdir()):
                rel = f"voice_options/{item.name}"
                _copy_to_out(item, out / rel)
                delivered_voice_options[rel] = str(out / rel)

        # APPROVAL GATE: Never run any Veo call until keyframe/animatic preview is approved.
        if (real and not approved and not autonomous) or stop_for_approval:
            state["status"] = "awaiting_approval"
            write_json(state_path, state)
            preview_files = ["contact_sheet.jpg", "animatic.mp4", "captions.srt", "plan.json", "cost_report.json"]
            for name in preview_files:
                _copy_to_out(root / name, out / name)
            return {
                "status": "awaiting_approval",
                "mode": "production" if real else "simulation",
                "message": "Review contact_sheet.jpg, animatic.mp4, and voice_options/, then re-run with --approve to run Veo.",
                "files": {**{name: str(out / name) for name in preview_files}, **delivered_voice_options},
                "voice_options": voice_options,
                "veo_plan": veo_plan,
                "cost_report": budget.report(),
            }

        state["status"] = "producing"
        write_json(state_path, state)
        if real:
            refs = {i: [p.still] for i, p in pictures.items() if p.source != "end_card"}
            grades = _scores(cloud, refs, brief, "keyframes", records)
            if any(i not in grades or not grades[i].passes(settings.PROMO_QA_THRESHOLD) for i in refs):
                raise QualityBarError("required reference review missing or failed")
            if len(veo_targets) < veo_plan["i2v_shot_count"] or any(s.source == "ken_burns_accent" for s in plan.shots):
                raise QualityBarError("insufficient distinct moving coverage. Replan before Veo")
        # Populate clips (Veo I2V in approved production, motion-rich placeholders in simulation).
        pictures, records = _populate_clips(
            plan, pictures, records, brief, assets, root, cache, cloud, windows,
            real=real, max_veo_clips=effective_veo_cap_dynamic,
        )

        if real:
            require_eligible(pictures)
            sequences = {i: [pic.video] for i, pic in pictures.items() if pic.video}
            for i, (path,) in sequences.items():
                result = subject_motion(path)
                records[i].notes.append(f"Motion after camera compensation: {result}")
                if not result["passed"]:
                    raise QualityBarError(f"shot {i} lacks independently moving content")
            # One ordered multimodal pass includes adjacent clips, independently of planner scores.
            for offset in range(0, len(sequences), 4):
                batch = dict(list(sequences.items())[max(0, offset - 1):offset + 4])
                grades = _scores(cloud, batch, brief, "sequence continuity", records)
                if any(i not in grades or not grades[i].passes(settings.PROMO_QA_THRESHOLD) for i in batch):
                    raise QualityBarError("sequence review missing or critical")
        # Render all requested aspect ratios and collect per-shot motion metrics on the primary ratio.
        checks: dict[str, list[str]] = {}
        filenames: list[str] = []
        primary_shot_reports: list[dict] = []
        text_overlap_violations = 0

        for ratio_idx, ratio in enumerate(brief.aspect_ratios):
            slug = ratio.replace(":", "x")
            work = root / slug
            work.mkdir()
            size = CANVASES[ratio]
            paths: list[Path] = []
            for i, (shot, window) in enumerate(zip(plan.shots, windows), 1):
                path = work / f"shot-{i}.mp4"
                picture = pictures[i]
                records[i].renditions[ratio] = picture.source
                used_technique = shot.edit_technique
                used_source = picture.source
                try:
                    compositor.render_shot(picture, shot, window, brief, assets, size, work, path)
                    if ratio_idx == 0:
                        records[i].window = compositor.source_window(picture, shot, window)
                    mcheck = motion_quality_check(path)
                    if not mcheck["passed"]:
                        raise ValueError(", ".join(mcheck["faults"]))
                except (OSError, RuntimeError, ValueError) as exc:
                    if real:
                        raise QualityBarError(f"shot {i} failed after composition: {exc}") from exc
                    # Fallback to a different crop of the same source clip (never a static slideshow).
                    records[i].notes.append(f"{ratio} shot {i} fallback crop ({exc})")
                    alt_variant = (picture.crop_variant + 2) % 6
                    fallback_vid = picture.video
                    if fallback_vid is None and shot.source != "end_card":
                        fallback_vid = work / f"fallback-src-{i}.mp4"
                        compositor.simulate_i2v_clip(picture.still, "pan_right", size, 3.0, work, fallback_vid, variant=alt_variant)
                    safe_pic = compositor.Picture(picture.still, "fallback" if shot.source != "end_card" else "end_card",
                                                  fallback_vid, crop_variant=alt_variant)
                    used_source = safe_pic.source
                    used_technique = "fallback_crop" if shot.source != "end_card" else "end_card"
                    records[i].renditions[ratio] = used_source
                    compositor.render_shot(safe_pic, shot, window, brief, assets, size, work, path, emergency=True)
                    mcheck = motion_quality_check(path)

                if ratio_idx == 0:
                    has_headline = shot.text_layer == "headline" and bool(shot.headline)
                    has_captions = shot.text_layer == "captions" and lines[i - 1] is not None
                    if has_headline and has_captions:
                        text_overlap_violations += 1
                    primary_shot_reports.append({
                        "index": i,
                        "beat": shot.beat,
                        "duration": round(window.frames / FPS, 3),
                        "source_type": used_source,
                        "edit_technique": used_technique,
                        "text_layer": shot.text_layer,
                        "sfx": shot.sfx,
                        "frozen_frame_pct": mcheck["frozen_frame_pct"],
                        "motion_check_passed": mcheck["passed"],
                    })
                paths.append(path)

            filename = f"final_{slug}.mp4"
            checks[ratio] = compositor.master(paths, master_mix, cues, size, brief.duration, work, root / filename)
            filenames.append(filename)

        # Evaluate automated paid-editor quality bar on primary output.
        primary_video = root / filenames[0]
        audio_stats = loudness(primary_video)
        brand_lc = brief.business_name.casefold()
        end_card_repeats_brand = brand_lc in brief.cta_text.casefold()
        quality_report = evaluate_quality_bar(
            primary_video,
            duration=brief.duration,
            shot_reports=primary_shot_reports,
            audio_stats=audio_stats,
            text_overlap_violations=text_overlap_violations,
            end_card_repeats_brand=end_card_repeats_brand,
            sfx_count=len(sfx_events), narrated=brief.uses_voiceover,
        )
        if brief.uses_voiceover:
            from .qa import voice_evidence
            speech = voice_evidence(primary_video, lines, windows)
            quality_report["speech"] = speech
            if not speech or not all(row["passed"] for row in speech):
                quality_report["failures"].append("missing, rushed or misaligned narration")
        timeline = []
        for i, (shot, w) in enumerate(zip(plan.shots, windows), 1):
            pic = pictures[i]
            source = pic.video or pic.still
            info = probe(str(source)) if pic.video else {}
            timeline.append({"first": w.first, "end": w.first + w.frames, "shot": i,
                             "source": pic.source, "asset_index": shot.asset_index, "take": source.name,
                             "source_sha256": digest(source), "resolution": [info.get("width"), info.get("height")],
                             "source_seconds": info.get("video_duration"), "source_range": records[i].window,
                             "overlay": shot.headline or shot.text_layer, "action": shot.visual,
                             "notes": records[i].notes, "origin": mode, "motion_model": settings.PROMO_VEO_MODEL
                             if real and pic.source == "image_to_video" else None})
        evidence = {}
        for ratio, name in zip(brief.aspect_ratios, filenames.copy()):
            sheet = f"decoded_{ratio.replace(':','x')}.jpg"
            evidence[ratio] = export_evidence(root / name, timeline, brief.duration * FPS, root / sheet)
            filenames.append(sheet)
            quality_report["failures"].extend(checks[ratio] + evidence[ratio]["failures"])
        quality_report["passed"] = not quality_report["failures"]
        quality_report.update(mode=mode, creative_review="unverified", release_eligible=False)
        _json(root / "timeline.json", evidence)
        filenames.append("timeline.json")
        _json(root / "quality_report.json", quality_report)

        # === PHASE 6: COMMERCIAL QUALITY EVALUATION ===
        # Evaluate complete commercial for commercial viability (not just technical quality)
        from vidgen.promo.commercial_critic import CommercialCritic, CommercialQualityError
        
        commercial_evaluation = None
        if cloud and selected_concept and visual_plan and brand_profile:
            try:
                commercial_critic = CommercialCritic(cloud.client, budget)
                commercial_evaluation = commercial_critic(
                    video_path=primary_video,
                    brief=brief_dict,
                    brand_profile=brand_profile,
                    concept=selected_concept,
                    visual_plan=visual_plan,
                    keyframes=[assets.logo],
                )
                
                _json(root / "commercial_evaluation.json", {
                    "passed": commercial_evaluation.passed,
                    "score": commercial_evaluation.score,
                    "dimensions": commercial_evaluation.dimensions,
                    "failures": commercial_evaluation.failures,
                    "warnings": commercial_evaluation.warnings,
                    "recommendations": commercial_evaluation.recommendations,
                    "rationale": commercial_evaluation.rationale,
                })
                
                notes.append(f"Commercial Critic score: {commercial_evaluation.score}/100")
                
                # Log critical failures
                if not commercial_evaluation.passed:
                    for failure in commercial_evaluation.failures:
                        log.error(f"Commercial quality failure: {failure}")
                        notes.append(f"[CRITICAL] {failure}")
            
            except Exception as exc:
                log.warning(f"Commercial Critic evaluation failed: {exc}")
                notes.append(f"Commercial Critic unavailable ({type(exc).__name__})")
        else:
            notes.append("Commercial Critic skipped (missing creative intelligence)")

        run(base("-ss", "0.50", "-i", str(primary_video), "-frames:v", "1",
                 "-vf", "scale=900:-2", "-threads", "1", str(root / "thumbnail.jpg")))
        _json(root / "cost_report.json", budget.report())
        _report(records, checks, voice_sources, plan_source, track, notes, quality_report, root / "qa_report.md")

        filenames += [
            "thumbnail.jpg", "animatic.mp4", "captions.srt", "contact_sheet.jpg",
            "plan.json", "cost_report.json", "quality_report.json", "qa_report.md",
        ]
        
        if real:
            quality_report["creative_review"] = "passed" if commercial_evaluation and commercial_evaluation.passed else "unverified"
            quality_report["release_eligible"] = quality_report["passed"] and quality_report["creative_review"] == "passed"
            _json(root / "quality_report.json", quality_report)
        # Add commercial evaluation to deliverables if it exists
        if commercial_evaluation:
            filenames.append("commercial_evaluation.json")
        
        uploaded = {}
        if publish_prefix and storage and (not real or quality_report["release_eligible"]):
            for name in filenames:
                try:
                    uploaded[name] = storage.upload(str(root / name), f"{publish_prefix}/{name}")
                except Exception as exc:
                    notes.append(f"Could not publish {name} ({type(exc).__name__})")

        for name in filenames:
            _copy_to_out(root / name, out / name)

        # Enforce commercial quality FIRST (brand accuracy is critical)
        if commercial_evaluation and not commercial_evaluation.passed:
            # Check if any failures are CRITICAL brand errors
            critical_brand_errors = [f for f in commercial_evaluation.failures if '[CRITICAL]' in f]
            if critical_brand_errors:
                raise CommercialQualityError(commercial_evaluation)
            else:
                # Non-critical failures: log but don't block (let technical QA decide)
                log.warning(f"Commercial quality issues detected (score: {commercial_evaluation.score}/100)")

        # Enforce the quality bar: FAIL the job if any technical gate failed
        if not quality_report["passed"]:
            raise QualityBarError("Quality bar failed: " + "; ".join(quality_report["failures"]))

        if real and not quality_report["release_eligible"]:
            raise QualityBarError("required production review failed or unavailable")
        state.update(status="verified_export", release_eligible=quality_report["release_eligible"],
                     files={name: digest(out / name) for name in filenames})
        write_json(state_path, state)
        manifest = {
            "pipeline_version": PIPELINE_VERSION,
            "mode": "production" if real else "simulation",
            "models": {
                "reasoning_and_orchestration": settings.PROMO_GEMINI_MODEL,
                "image_generation": settings.PROMO_IMAGE_MODEL,
                "video_generation": settings.PROMO_VEO_MODEL,
                "voice_synthesis": settings.PROMO_CHIRP_VOICE or "Chirp3-HD",
            },
            "story": getattr(brief, "story", "") or brief.offer,
            "product_or_service": brief.product_or_service,
            "duration": brief.duration,
            "aspect_ratios": brief.aspect_ratios,
            "deliverables": [name for name in filenames],
            "quality_eligible": quality_report.get("release_eligible", False),
            "cost_report": budget.report(),
        }
        _json(out / "production_manifest.json", manifest)
        status = "completed_with_warnings" if (real and notes) or any(checks.values()) or (publish_prefix and len(uploaded) != len(filenames)) else "completed"
        return {
            "status": status,
            "mode": "production" if real else "simulation",
            "files": {**{name: str(out / name) for name in filenames}, **delivered_voice_options},
            "gcs": uploaded,
            "voice_options": voice_options,
            "quality_report": quality_report,
            "cost_report": budget.report(),
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)
