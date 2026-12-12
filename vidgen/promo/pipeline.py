"""Paid-editor promo pipeline: animatic approval gate, Veo I2V / client footage, motion QA, and quality bar."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import shutil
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

PIPELINE_VERSION = "promo-2"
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
          visual_plan: Any | None = None):
    dest = root / "storyboard-cache.json"
    if cache.fetch("storyboard.json", dest):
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
            # Log FULL exception details for debugging
            log.error(f"Gemini storyboard failed: {exc}", exc_info=True)
            
            # In production mode, allow fallback to offline storyboard
            # Only after exhausting Gemini retries
            log.warning("Gemini storyboard failed after retries")
            if settings.FILM_MODE != "production":
                log.warning("Simulation mode: using offline fallback")
            else:
                log.error(f"Production mode: Gemini storyboard validation failed: {exc}")
                # In production, FAIL - require valid Gemini storyboard
                raise RuntimeError(
                    f"Gemini storyboard validation failed in production mode after {max_generation_attempts} attempts"
                ) from exc
    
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
    """Build keyframe/still assignments from client media only (no code-drawn illustrations)."""
    pictures: dict[int, compositor.Picture] = {}
    records: dict[int, ReviewLog] = {}
    end_preview = root / "end-card.jpg"
    compositor.end_card(brief, assets, CANVASES[brief.aspect_ratios[0]], end_preview)

    for i, shot in enumerate(plan.shots, 1):
        if shot.source == "end_card":
            pic = compositor.Picture(end_preview, "end_card")
        elif shot.source == "client_video":
            idx = (shot.asset_index or 1) - 1
            pic = compositor.Picture(assets.posters[idx], "client_video", assets.clips[idx], crop_variant=shot.crop_variant)
        elif shot.source == "ken_burns_accent":
            idx = (shot.asset_index or 1) - 1
            pic = compositor.Picture(assets.images[idx], "ken_burns_accent", crop_variant=shot.crop_variant)
        else:  # image_to_video
            idx = (shot.asset_index or 1) - 1
            pic = compositor.Picture(assets.images[idx], "image_to_video", crop_variant=shot.crop_variant)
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
    last_take: dict[int, Path] = {}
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
                last_take[i] = video
                check = motion_quality_check(video)
                if not check["passed"]:
                    corrections[i] = ", ".join(check["faults"])
                    records[i].notes.append(f"take {attempt + 1} failed motion check: {corrections[i]}")
                    continue
                review_frames[i] = _frames(video, root, i)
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
            if grade is None or grade.passes(threshold):
                pictures[i] = compositor.Picture(pictures[i].still, "image_to_video", video,
                                                 crop_variant=plan.shots[i - 1].crop_variant)
                if not cached:
                    effective_motion = target_motions.get(i, plan.shots[i - 1].motion)
                    cache.save(f"take-{i}-{effective_motion}.mp4", video)
                pending.discard(i)
            else:
                corrections[i] = grade.notes(threshold)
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
    valid_takes = [p.video for p in pictures.values() if p.video is not None]
    for i in sorted(unfilled):
        shot = plan.shots[i - 1]
        pic = pictures[i]
        alt_variant = (shot.crop_variant + 2) % 6
        fallback_video = last_take.get(i) or (valid_takes[0] if valid_takes else None)
        if fallback_video is None:
            fallback_video = root / f"fallback-i2v-{i}.mp4"
            compositor.simulate_i2v_clip(pic.still, shot.motion, primary_size, 4.0, root, fallback_video, variant=alt_variant)
        pictures[i] = compositor.Picture(pic.still, "fallback", fallback_video,
                                         reason="fallback_crop", crop_variant=alt_variant)
        records[i].selected = "fallback"
        records[i].notes.append("fell back to a different crop of the source clip after retries")

    return pictures, records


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
) -> dict:
    """Render a paid-editor promo.

    In production (real=True), stops after generating keyframes + low-res animatic + voice_options/
    until approved=True, guaranteeing zero Veo calls before preview approval.
    """
    log.info("=" * 80)
    log.info(f"STARTING PROMO PIPELINE v{PIPELINE_VERSION}")
    log.info(f"Mode: {'PRODUCTION' if settings.is_production and not simulation else 'SIMULATION'}")
    log.info(f"Brief: {brief.business_name} - {brief.duration}s")
    log.info(f"Output: {out}")
    log.info("=" * 80)
    
    real = settings.is_production and not simulation
    effective_veo_cap = settings.MAX_VEO_CLIPS if max_veo_clips is None else int(max_veo_clips)
    budget = Budget(real, max_veo_clips=effective_veo_cap)
    
    log.info(f"Budget: real={real}, max_veo_clips={effective_veo_cap}")
    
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
            try:
                cloud = Cloud(budget, storage)
            except Exception as exc:
                notes.append(f"AI providers unavailable ({type(exc).__name__})")

        assets = prepare_assets(brief, root, base_dir, storage)
        cache_key = _cache_key(brief, assets)
        cache = Cache(storage if real else None, cache_key)
        track = choose_music(brief.tone)

        # === PHASE 1: BRAND VALIDATION ===
        # Validate brand assets BEFORE any paid generation
        from vidgen.promo.brand_validator import BrandValidator, BrandValidationError
        
        validator = BrandValidator(strict=(settings.FILM_MODE == "production"))
        
        # For filename validation, use original paths from brief (before normalization)
        # Normalized paths are always logo.png, image-N.jpg, clip-N.mp4
        original_logo_path = Path(brief.logo).name if brief.logo else None
        
        validation = validator.validate(
            company_name=brief.business_name,
            logo_path=assets.logo if assets.logo else None,
            original_logo_filename=original_logo_path,
            image_paths=list(assets.images),
            video_paths=list(assets.clips),
            cta_url=brief.cta_url if hasattr(brief, 'cta_url') else None,
            production_mode=(settings.FILM_MODE == "production"),
        )
        
        if not validation.passed:
            if settings.FILM_MODE == "production":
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
            log.warning(f"Creative intelligence failed: {exc}", exc_info=True)
            notes.append(f"Creative intelligence unavailable ({type(exc).__name__})")
            selected_concept = None
            visual_plan = None

        # === PHASE 4: STORYBOARD GENERATION ===
        plan, plan_source = _plan(
            brief, assets, cache, cloud, root, bpm=track["bpm"],
            brand_context=brand_profile_data or None,
            creative_concept=selected_concept,
            visual_plan=visual_plan,
        )
        plan_key = hashlib.sha256(plan.model_dump_json().encode()).hexdigest()[:24]
        cache = Cache(cache.storage, f"{cache_key}/{plan_key}")

        lines, voice_options = plan_voice(plan, brief, budget, root)
        windows = schedule(plan, lines, brief.duration, track["bpm"])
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
        max_clips_by_budget = int(remaining_budget_usd / (4 * veo_rate)) if veo_rate > 0 else 0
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
            "clips": veo_clips_schedule,
        }

        # Write plan & cost report for preview review.
        _json(root / "plan.json", {
            "pipeline_version": PIPELINE_VERSION,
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
        if (real and not approved) or stop_for_approval:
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

        # Populate clips (Veo I2V in approved production, motion-rich placeholders in simulation).
        pictures, records = _populate_clips(
            plan, pictures, records, brief, assets, root, cache, cloud, windows,
            real=real, max_veo_clips=effective_veo_cap,
        )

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
                    mcheck = motion_quality_check(path)
                    if not mcheck["passed"]:
                        raise ValueError(", ".join(mcheck["faults"]))
                except (OSError, RuntimeError, ValueError) as exc:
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
            sfx_count=len(sfx_events),
        )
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
                    keyframes=None,  # Could pass generated keyframes if saved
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
        
        # Add commercial evaluation to deliverables if it exists
        if commercial_evaluation:
            filenames.append("commercial_evaluation.json")
        
        uploaded = {}
        if publish_prefix and storage:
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

        status = "completed_with_warnings" if notes or any(checks.values()) or (publish_prefix and len(uploaded) != len(filenames)) else "completed"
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
