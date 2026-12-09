"""One entry point for CLI and HTTP workers."""
from __future__ import annotations

import hashlib
import json
import logging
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
from .brief import CANVASES, Assets, Brief, normalize_image, prepare_assets
from .budget import Budget, BudgetExhausted
from .cloud import Cloud
from .qa import Rubric, footage_faults
from .storyboard import Storyboard, offline_plan
from .voice import FPS, captions, choose_music, mix, plan_voice, schedule, write_srt

PIPELINE_VERSION = "promo-1"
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
        PIPELINE_VERSION, data, assets.digest, settings.PROMO_GEMINI_MODEL, settings.PROMO_GEMINI_LOCATION, settings.PROMO_IMAGE_MODEL,
        settings.VEO_MODEL, settings.PROMO_QA_THRESHOLD,
    ], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def _plan(brief: Brief, assets: Assets, cache: Cache, cloud: Cloud | None, root: Path):
    dest = root / "storyboard-cache.json"
    if cache.fetch("storyboard.json", dest):
        try:
            return Storyboard.model_validate_json(dest.read_text()).for_brief(brief), "cache"
        except ValueError:
            log.warning("Cached storyboard failed validation")
    if cloud:
        try:
            plan = cloud.plan(brief, assets.images, assets.posters)
            _json(dest, plan.model_dump())
            cache.save("storyboard.json", dest)
            return plan, "gemini"
        except Exception as exc:
            log.warning("Gemini storyboard fallback: %s", type(exc).__name__)
    return offline_plan(brief), "local"


def _sheet(pictures: dict[int, compositor.Picture], root: Path, shots) -> None:
    sheet = Image.new("RGB", (1500, 402), "#101722")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype(str(settings.PROMO_ASSETS / "fonts" / "Inter-Bold.otf"), 22)
    for index, picture in pictures.items():
        i = index - 1
        x = 18 + i * 296
        with Image.open(picture.still) as image:
            sheet.paste(ImageOps.fit(image.convert("RGB"), (280, 320)), (x, 16))
        draw.text((x, 352), shots[i].beat.upper().replace("_", " "), fill="#ffffff", font=font)
        draw.text((x, 379), picture.source.replace("_", " "), fill="#d0e0f0", font_size=15)
    sheet.save(root / "contact_sheet.jpg", quality=91)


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
    if length < 1:
        raise ValueError("video is shorter than one second")
    frames = []
    for label, fraction in enumerate((.08, .30, .52, .74, .92)):
        dest = root / f"review-{index}-{label}.jpg"
        run(base("-ss", f"{length*fraction:.3f}", "-i", str(path), "-frames:v", "1",
                 "-vf", "scale=640:-2", "-threads", "1", str(dest)))
        frames.append(dest)
    return frames


def _picture_plan(plan, brief, assets, root, cache, cloud, windows, *, allow_veo: bool):
    threshold = settings.PROMO_QA_THRESHOLD
    if not 1 <= threshold <= 5:
        raise ValueError("PROMO_QA_THRESHOLD must be between 1 and 5")
    aspect = "9:16" if brief.aspect_ratios[0] == "9:16" else "16:9"
    records = {}
    pictures = {}
    candidates = {}
    generated = set()
    for i, shot in enumerate(plan.shots, 1):
        fallback = assets.images[(i - 1) % len(assets.images)]
        picture = compositor.Picture(fallback, "client_photo_motion")
        if shot.source == "end_card":
            preview = root / "end-card.jpg"
            compositor.end_card(brief, assets, CANVASES[brief.aspect_ratios[0]], preview)
            picture = compositor.Picture(preview, "code_end_card")
        elif shot.source == "clip":
            picture = compositor.Picture(assets.posters[shot.asset_index-1], "client_video", assets.clips[shot.asset_index-1])
        elif shot.asset_index is not None:
            picture.still = assets.images[shot.asset_index-1]
        pictures[i] = picture
        records[i] = ReviewLog(picture.source)
        if shot.source in ("keyframe", "animate", "b_roll") and shot.asset_index is None and cloud:
            image = root / f"keyframe-{i}.jpg"
            raw = root / f"generated-{i}.img"
            try:
                if not cache.fetch(f"keyframe-{i}.jpg", raw):
                    cloud.keyframe(shot, brief, raw, aspect, i)
                normalize_image(raw, image)
                candidates[i] = compositor.Picture(image, "ai_keyframe_motion")
                generated.add(i)
                records[i].selected = "ai_keyframe"
            except Exception as exc:
                records[i].notes.append(f"keyframe unavailable ({type(exc).__name__})")
        elif shot.source != "end_card":
            candidates[i] = picture

    # Write the contact sheet before the first Veo request. Only locally usable, reviewed
    # first frames go to Veo. The final sheet shows the frames selected by the gate.
    _sheet({**pictures, **candidates}, root, plan.shots)
    grades = _scores(cloud, {i: [p.still] for i, p in candidates.items()}, brief, "keyframes", records)
    eligible = set()
    text_broll = set()
    for i, shot in enumerate(plan.shots, 1):
        grade = grades.get(i)
        if i in generated:
            if grade and grade.passes(threshold):
                pictures[i] = candidates[i]
                cache.save(f"keyframe-{i}.jpg", pictures[i].still)
            else:
                records[i].notes.append("generated keyframe rejected; using a client photo")
        if grade and grade.passes(threshold) and shot.source in ("animate", "b_roll"):
            eligible.add(i)
        if (shot.source == "b_roll" and i not in eligible and shot.beat in ("problem", "proof")
                and cloud and not pictures[i].video):
            # Gate the reference framing after a generated still failed, or when Imagen is unavailable.
            text_broll.add(i)
        records[i].selected = pictures[i].source
    if text_broll and allow_veo:
        fallback_grades = _scores(cloud, {i: [pictures[i].still] for i in text_broll}, brief, "b-roll references", records)
        text_broll = {i for i in text_broll if i in fallback_grades and fallback_grades[i].passes(threshold)}
        eligible.update(text_broll)
    else:
        text_broll.clear()
    _sheet(pictures, root, plan.shots)

    raw_client = {}
    for i, picture in list(pictures.items()):
        if picture.video is None:
            continue
        try:
            # Review the portion the edit will actually use.
            seconds = windows[i-1].frames / FPS
            trimmed = root / f"client-review-{i}.mp4"
            run(base("-threads", "2", "-i", str(picture.video), "-t", f"{seconds:.4f}",
                     "-map", "0:v:0", "-c:v", "copy", "-an", str(trimmed)))
            faults = footage_faults(trimmed)
            if faults:
                raise ValueError(", ".join(faults))
            if cloud:
                raw_client[i] = _frames(trimmed, root, i)
        except (RuntimeError, ValueError, OSError) as exc:
            records[i].notes.append(f"client clip fallback ({exc})")
            pictures[i] = compositor.Picture(picture.still, "client_clip_still_fallback")
    client_grades = _scores(cloud, raw_client, brief, "client footage", records)
    for i, grade in client_grades.items():
        if not grade.passes(threshold):
            pictures[i] = compositor.Picture(pictures[i].still, "client_clip_still_fallback")
            records[i].notes.append("client clip failed visual review")
    for i in pictures:
        records[i].selected = pictures[i].source

    if not allow_veo or not cloud:
        for i in eligible:
            records[i].notes.append("video generation held because timed cloud narration was unavailable")
        return pictures, records

    corrections: dict[int, str] = {}
    pending = set(eligible)
    for attempt in range(3):
        takes, review_frames = {}, {}
        for i in sorted(pending):
            shot = plan.shots[i-1]
            original = pictures[i]
            video = root / f"take-{i}-{attempt}.mp4"
            remote = f"gs://{settings.GCS_BUCKET}/{cache.prefix}/takes/{i}/{uuid4().hex}/"
            cache_name = f"take-{i}.mp4"
            cached = attempt == 0 and cache.fetch(cache_name, video)
            try:
                if not cached:
                    length = windows[i-1].frames / FPS
                    cloud.take(shot, i, None if i in text_broll else original.still, video, remote,
                               aspect, 4 if length <= 4 else 6, attempt, corrections.get(i, ""))
                if faults := footage_faults(video):
                    corrections[i] = ", ".join(faults)
                    records[i].notes.append(f"take {attempt + 1}: {corrections[i]}")
                    continue
                review_frames[i] = _frames(video, root, i)
                takes[i] = (video, cached)
                records[i].selected = "ai_text_b_roll" if i in text_broll else "ai_image_to_video"
            except BudgetExhausted as exc:
                records[i].notes.append(str(exc))
                pending.discard(i)
            except Exception as exc:
                records[i].notes.append(f"take {attempt + 1} unavailable ({type(exc).__name__})")
                pending.discard(i)
        grades = _scores(cloud, review_frames, brief, f"video take {attempt + 1}", records)
        for i, (video, cached) in takes.items():
            grade = grades.get(i)
            if grade and grade.passes(threshold):
                pictures[i] = compositor.Picture(pictures[i].still, records[i].selected, video)
                if not cached:
                    cache.save(f"take-{i}.mp4", video)
                pending.discard(i)
            elif grade:
                corrections[i] = grade.notes(threshold)
                records[i].notes.append(f"take {attempt + 1} rejected")
            else:
                # Without a review budget, do not spend on another generation.
                pending.discard(i)
        if not pending:
            break
    for i, picture in pictures.items():
        if i in eligible and picture.video is None:
            records[i].notes.append("fell back to deterministic still motion")
        records[i].selected = picture.source
    return pictures, records


def _report(records, versions, voice_sources, plan_source, track, notes, dest):
    lines = ["# Promotional video QA", "", f"- Storyboard source: {plan_source}",
             f"- Music: {track['title']} ({track['license']}, {track['bpm']} BPM)",
             f"- Music source: {track['source']}", "", "## Per shot", ""]
    for i, record in records.items():
        lines += [f"### Shot {i} — {record.selected}", "", f"- Voice: {voice_sources[i-1]}"]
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


def generate(brief: Brief, *, out: Path, base_dir: Path | None = None, simulation: bool = False,
             publish_prefix: str | None = None) -> dict:
    """Render a complete promo. Local job directories never share intermediates or cache keys."""
    real = settings.is_production and not simulation
    budget = Budget(real)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    settings.VIDGEN_WORK_ROOT.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="promo-", dir=settings.VIDGEN_WORK_ROOT))
    notes = []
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
        plan, plan_source = _plan(brief, assets, cache, cloud, root)
        plan_key = hashlib.sha256(plan.model_dump_json().encode()).hexdigest()[:24]
        cache = Cache(cache.storage, f"{cache_key}/{plan_key}")
        track = choose_music(brief.tone)
        lines = plan_voice(plan, brief, budget, root)
        windows = schedule(plan, lines, brief.duration, track["bpm"])
        cues = captions(lines, windows)
        voice_sources = [line.source for line in lines]
        write_srt(cues, root / "captions.srt")
        master_mix = mix(lines, windows, track, brief.duration, root)
        if any(volume_levels(str(line.path))[0] < -50 for line in lines):
            raise ValueError("narration is silent")
        pictures, records = _picture_plan(plan, brief, assets, root, cache, cloud, windows,
                                          allow_veo=all(not s.startswith("local") for s in voice_sources))
        checks, filenames = {}, []
        for ratio in brief.aspect_ratios:
            slug = ratio.replace(":", "x")
            work = root / slug
            work.mkdir()
            size = CANVASES[ratio]
            paths = []
            for i, (shot, window) in enumerate(zip(plan.shots, windows), 1):
                path = work / f"shot-{i}.mp4"
                picture = pictures[i]
                records[i].renditions[ratio] = picture.source
                try:
                    compositor.render_shot(picture, shot, window, brief, assets, size, work, path)
                    if shot.source != "end_card" and (faults := footage_faults(path)):
                        raise ValueError(", ".join(faults))
                except (OSError, RuntimeError, ValueError) as exc:
                    records[i].notes.append(f"{ratio} rendered with a safe still ({type(exc).__name__})")
                    safe = compositor.Picture(assets.images[(i-1) % len(assets.images)], "client_photo_motion")
                    if picture.video is not None:
                        safe.still = picture.still
                    records[i].renditions[ratio] = "code_end_card" if shot.source == "end_card" else "client_still_fallback"
                    compositor.render_shot(safe, shot, window, brief, assets, size, work, path, emergency=True)
                paths.append(path)
            filename = f"final_{slug}.mp4"
            checks[ratio] = compositor.master(paths, master_mix, cues, size, brief.duration, work, root / filename)
            filenames.append(filename)
        run(base("-ss", "0.70", "-i", str(root / filenames[0]), "-frames:v", "1",
                 "-vf", "scale=900:-2", "-threads", "1", str(root / "thumbnail.jpg")))
        _json(root / "plan.json", {
            "pipeline_version": PIPELINE_VERSION, "source": plan_source, "duration": brief.duration,
            "aspect_ratios": brief.aspect_ratios, "music": {k: v for k, v in track.items() if k != "path"},
            "shots": [{**shot.model_dump(), "index": i, "start": w.start, "end": w.end, "frames": w.frames,
                       "voice_start": w.voice_start, "voice_speed": w.speed, "resolved_source": records[i].selected,
                       "renditions": records[i].renditions,
                       "voice_words": [asdict(word) for word in line.words]}
                      for i, (shot, w, line) in enumerate(zip(plan.shots, windows, lines), 1)],
        })
        _json(root / "cost_report.json", budget.report())
        filenames += ["thumbnail.jpg", "captions.srt", "contact_sheet.jpg", "plan.json", "cost_report.json", "qa_report.md"]
        uploaded = {}
        if publish_prefix and storage:
            for name in filenames[:-1]:
                try:
                    uploaded[name] = storage.upload(str(root / name), f"{publish_prefix}/{name}")
                except Exception as exc:
                    notes.append(f"Could not publish {name} ({type(exc).__name__})")
        _report(records, checks, voice_sources, plan_source, track, notes, root / "qa_report.md")
        if publish_prefix and storage:
            try:
                uploaded["qa_report.md"] = storage.upload(str(root / "qa_report.md"), f"{publish_prefix}/qa_report.md")
            except Exception:
                log.warning("Could not publish the QA report")
        for name in filenames:
            # Move from a unique temporary path in the delivery directory, even across filesystems.
            with tempfile.NamedTemporaryFile(prefix=".promo-", dir=out, delete=False) as tmp:
                staged = Path(tmp.name)
            try:
                shutil.copyfile(root / name, staged)
                staged.replace(out / name)
            finally:
                staged.unlink(missing_ok=True)
        status = "completed_with_warnings" if notes or any(checks.values()) or (publish_prefix and len(uploaded) != len(filenames)) else "completed"
        return dict(status=status, mode="production" if real else "simulation",
                    files={name: str(out / name) for name in filenames}, gcs=uploaded,
                    cost_report=budget.report())
    finally:
        shutil.rmtree(root)
