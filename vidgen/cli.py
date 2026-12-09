"""The one path: premise -> plan -> voice -> pictures -> visual QA -> mix -> master -> GCS.

python cli.py --premise "..." [--duration 30] [--seed 2049]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

from pydantic import BaseModel, Field

from vidgen.config import settings
from vidgen.scifi import scifi_engine as engine
from vidgen.scifi import scifi_render as render
from vidgen.scifi.scifi_planner import (
    FilmPlan,
    PlanError,
    Shot,
    check_duration,
    critic_system_prompt,
    critic_user_prompt,
    extract_json,
    narration_seconds,
    offline_plan,
    parse_critic,
    parse_plan,
    system_prompt,
    user_prompt,
)
from vidgen.utils.media import QualityError
from vidgen.utils.retry import call_with_retry

PIPELINE_VERSION = "scifi-1"
VISION_CODES = {
    "text_or_watermark",
    "cartoon_or_cgi_look",
    "broken_anatomy",
    "continuity_break",
    "warped_frame",
    "flicker",
    "static_opening",
}


class CostGuardTripped(RuntimeError):
    """Raised before a paid call that would pass the ceiling."""


class Ledger(BaseModel):
    veo: int = 0
    tts: int = 0
    gemini: int = 0
    events: list[str] = Field(default_factory=list)

    def charge(self, kind: str) -> None:
        limits = {
            "veo": settings.MAX_VEO_CALLS,
            "tts": settings.MAX_TTS_CALLS,
            "gemini": settings.MAX_GEMINI_CALLS,
        }
        if kind not in limits:
            raise CostGuardTripped(f"unknown cost kind {kind}")
        if getattr(self, kind) >= limits[kind]:
            raise CostGuardTripped(f"{kind} budget exhausted ({limits[kind]})")
        setattr(self, kind, getattr(self, kind) + 1)
        self.events.append(kind)


class FilmResult(BaseModel):
    job_id: str
    premise: str
    seed: int
    duration_seconds: int
    frame: str
    resolution: str
    title: str
    logline: str
    plan: dict
    plan_source: str
    voice_source: str
    visual_qa: str
    narration_windows: list[list[float]] = Field(default_factory=list)
    sfx_sheet: list[dict] = Field(default_factory=list)
    shots: list[dict] = Field(default_factory=list)
    video_path: str
    master_mix_path: str
    gcs: dict = Field(default_factory=dict)
    ledger: dict = Field(default_factory=dict)
    probe: dict = Field(default_factory=dict)


def job_id_for(premise: str, duration: int, seed: int) -> str:
    """Same premise, length, seed, and picture settings: same job, same cache."""
    key = "|".join([
        PIPELINE_VERSION, premise, str(duration), str(seed), settings.SCIFI_FRAME,
        settings.SCIFI_RESOLUTION, settings.VEO_MODEL, settings.GEMINI_MODEL,
    ])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _client():
    from google import genai
    return genai.Client(vertexai=True, project=settings.GOOGLE_CLOUD_PROJECT, location=settings.GOOGLE_CLOUD_LOCATION)


def _gemini(contents, system: str | None, temperature: float, seed: int, operation: str, tokens: int = 8192) -> str:
    from google.genai import types

    client = _client()

    def _call() -> str:
        response = client.models.generate_content(
            model=settings.GEMINI_MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=system,
                temperature=temperature,
                seed=seed,
                max_output_tokens=tokens,
                response_mime_type="application/json",
            ),
        )
        text = response.text or ""
        if not text.strip():
            raise RuntimeError("Gemini returned an empty response")
        return text

    return call_with_retry(_call, provider="gemini", model=settings.GEMINI_MODEL, operation=operation)


def _draft_plan(premise: str, duration: int, seed: int, ledger: Ledger, llm, note: str = "") -> FilmPlan:
    if llm is not None:
        ledger.charge("gemini")
        return parse_plan(llm(premise, duration, note), duration)
    ask = user_prompt(premise, duration) + (f"\n\n{note}" if note else "")
    ledger.charge("gemini")
    raw = _gemini(ask, system_prompt(duration), 0.2 if note else 0.6, seed, "scifi_plan")
    try:
        return parse_plan(raw, duration)
    except PlanError as first:
        ledger.charge("gemini")
        raw = _gemini(
            ask + f"\n\nThe previous JSON was rejected: {first}\nReturn corrected JSON only.",
            system_prompt(duration), 0.2, seed, "scifi_plan_fix",
        )
        return parse_plan(raw, duration)


def _review_plan(plan: FilmPlan, seed: int, ledger: Ledger, critic) -> dict:
    if critic is not None:
        verdict = critic(plan)
        return parse_critic(verdict)
    if not settings.is_production:
        return {"pass": True, "reasons": []}
    ledger.charge("gemini")
    return parse_critic(_gemini(critic_user_prompt(plan), critic_system_prompt(), 0.1, seed, "scifi_critic", 2048))


def _write_plan(premise: str, duration: int, seed: int, ledger: Ledger, llm, critic) -> tuple[FilmPlan, str]:
    if llm is None and not settings.is_production:
        plan, source = offline_plan(premise, duration), "offline"
    else:
        plan, source = _draft_plan(premise, duration, seed, ledger, llm), "llm" if llm else "gemini"
    verdict = _review_plan(plan, seed, ledger, critic)
    if verdict["pass"]:
        return plan, source
    reasons = "; ".join(verdict["reasons"]) or "the shots do not cut together as one film"
    if llm is None and not settings.is_production:
        raise PlanError(reasons)
    note = f"The director's review rejected the plan: {reasons}\nReturn one corrected film."
    return _draft_plan(premise, duration, seed, ledger, llm, note), source + "+regen"


def _voice(plan: FilmPlan, root: Path, ledger: Ledger, tts_fn) -> tuple[Path, list[tuple[float, float]], str]:
    """Voice comes before pictures: a line that cannot fit its shot stops the job before Veo is paid."""
    source = "simulated"
    lines: list[tuple[float, float, str | None]] = []
    for shot in plan.shots:
        if not shot.narration_en:
            lines.append((shot.start_sec, shot.duration_sec, None))
            continue
        raw = root / f"line_{shot.shot_id}_raw.wav"
        line = root / f"line_{shot.shot_id}.wav"
        if tts_fn is not None:
            tts_fn(shot.narration_en, str(raw))
            source = "injected"
        elif settings.is_production:
            ledger.charge("tts")
            engine.cloud_tts(shot.narration_en, str(raw))
            source = "cloud_tts"
        else:
            engine.write_sim_voice(str(raw), narration_seconds(shot.narration_en))
        engine.trim_silence(str(raw), str(line))
        lines.append((shot.start_sec, shot.duration_sec, str(line)))
    voice = root / "voice.wav"
    windows = engine.render_voice_stem(lines, plan.duration_seconds, str(voice))
    return voice, windows, source


def _take(shot: Shot, prompt: str, job_id: str, seed: int, dest: Path, video_gen, storage, attempt: int) -> str:
    seconds = render.veo_seconds(shot.duration_sec)
    generator = video_gen
    if generator is None and settings.is_production:
        from vidgen.providers import get_video_generator
        generator = get_video_generator()
    if generator is None:
        render.write_plate(str(dest), seconds, shot.shot_id)
        return "plate"
    takes = render.gcs_paths(job_id, shot.shot_id)["takes"][shot.shot_id - 1]
    job = generator.generate_shot(
        prompt=prompt,
        output_uri=render.gcs_uri(takes),
        duration=seconds,
        project_id=job_id,
        shot_id=f"shot_{shot.shot_id}",
        reference_assets=[],
        aspect_ratio="16:9",
        generate_audio=False,
        negative_prompt=shot.negative_prompt,
        seed=seed + 1000 * attempt + shot.shot_id,
        resolution=settings.VEO_RESOLUTION,
    )
    if not settings.is_production:
        if not dest.exists():
            render.write_plate(str(dest), seconds, shot.shot_id)
        return "injected"
    if getattr(job, "status", "") != "completed" or not getattr(job, "artifact_uri", ""):
        raise RuntimeError(getattr(job, "error", "") or f"Veo failed on shot {shot.shot_id}")
    storage.download(job.artifact_uri, str(dest))
    return "veo"


def _film_shot(shot: Shot, prompt: str, job_id: str, seed: int, root: Path, video_gen, storage, ledger: Ledger,
               attempt: int, remote: str) -> dict:
    ledger.charge("veo")
    take = root / f"shot_{shot.shot_id}_take{attempt}.mp4"
    fitted = root / f"shot_{shot.shot_id}.mp4"
    origin = _take(shot, prompt, job_id, seed, take, video_gen, storage, attempt)
    timing = render.conform_shot(str(take), str(fitted), shot.duration_sec)
    render.assert_shot(str(fitted), shot.duration_sec)
    uri = storage.upload(str(fitted), remote)
    return {"source": origin, "gcs_uri": uri, "prompt": prompt, **timing}


def _gemini_visual_review(paths: list[str], plan: dict, work: Path, seed: int) -> list[dict]:
    from google.genai import types

    parts = [types.Part.from_text(text=(
        "You are checking takes for a widescreen sci-fi short against its shot list. "
        "Fail a shot only for: text_or_watermark, cartoon_or_cgi_look, broken_anatomy, "
        "continuity_break (characters, costumes, or world disagree with other shots), "
        "warped_frame, flicker, static_opening. "
        "Return JSON {\"shots\": [{\"index\": 1, \"codes\": []}]}. index is 1-based; codes is empty "
        "when the shot holds.\n" + json.dumps(plan, ensure_ascii=False)
    ))]
    for index, path in enumerate(paths, start=1):
        length = render.probe(path)["duration"]
        for label, moment in (("open", 0.2), ("mid", length / 2), ("close", max(0.3, length - 0.4))):
            dest = work / f"qa_{index}_{label}.jpg"
            render.extract_jpg(path, moment, str(dest))
            parts.append(types.Part.from_text(text=f"shot {index} {label}"))
            parts.append(types.Part.from_bytes(data=dest.read_bytes(), mime_type="image/jpeg"))
    data = extract_json(_gemini(parts, None, 0.1, seed, "scifi_visual_qa", 2048))
    if "shots" not in data:
        raise QualityError("visual review did not return shot findings")
    findings = []
    for item in data.get("shots") or []:
        codes = [code for code in (item.get("codes") or []) if code in VISION_CODES]
        if codes:
            findings.append({"index": int(item.get("index", 1)) - 1, "codes": codes})
    return findings


def _qa(paths: list[str], plan: FilmPlan, reviewer, ledger: Ledger, root: Path, seed: int) -> tuple[list[dict], str]:
    if reviewer is not None:
        return render.inspect_shots(paths, reviewer=reviewer, plan=plan.schema_dict()), "reviewed"
    if not settings.is_production:
        return render.inspect_shots(paths), "local_only"
    ledger.charge("gemini")
    return render.inspect_shots(
        paths,
        reviewer=lambda shot_paths, schema: _gemini_visual_review(shot_paths, schema, root, seed),
        plan=plan.schema_dict(),
    ), "gemini"


def generate(
    premise: str,
    *,
    duration: int | None = None,
    seed: int | None = None,
    llm=None,
    critic=None,
    video_gen=None,
    tts_fn=None,
    reviewer=None,
) -> FilmResult:
    from vidgen.providers import get_storage_provider

    text = " ".join((premise or "").split())
    if len(text) < 3:
        raise PlanError("premise is required")
    seconds = check_duration(duration if duration is not None else settings.SCIFI_DURATION)
    seed = settings.SCIFI_SEED if seed is None else int(seed)
    job_id = job_id_for(text, seconds, seed)
    root = settings.VIDGEN_WORK_ROOT / "scifi" / job_id
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    ledger = Ledger()
    storage = get_storage_provider()

    plan_file = root / "plan.json"
    plan_remote = render.gcs_paths(job_id, 0)["plan"]
    if llm is None and render.fetch_cached(storage, plan_remote, str(plan_file)):
        plan, plan_source = parse_plan(json.loads(plan_file.read_text(encoding="utf-8")), seconds), "cache"
        plan_uri = render.gcs_uri(plan_remote)
    else:
        plan, plan_source = _write_plan(text, seconds, seed, ledger, llm, critic)
        plan_file.write_text(json.dumps(plan.schema_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        plan_uri = storage.upload(str(plan_file), plan_remote)
    paths = render.gcs_paths(job_id, len(plan.shots))

    voice, windows, voice_source = _voice(plan, root, ledger, tts_fn)

    shots: list[dict] = []
    for shot, remote in zip(plan.shots, paths["shots"]):
        fitted = root / f"shot_{shot.shot_id}.mp4"
        record = {"shot_id": shot.shot_id, "seconds": shot.duration_sec, "veo_seconds": render.veo_seconds(shot.duration_sec)}
        if render.fetch_cached(storage, remote, str(fitted)):
            render.assert_shot(str(fitted), shot.duration_sec)
            record.update(source="cache", gcs_uri=render.gcs_uri(remote), prompt=shot.veo_prompt)
        else:
            record.update(_film_shot(shot, shot.veo_prompt, job_id, seed, root, video_gen, storage, ledger, 0, remote))
        record["path"] = str(fitted)
        shots.append(record)

    shot_paths = [record["path"] for record in shots]
    findings, visual_qa = _qa(shot_paths, plan, reviewer, ledger, root, seed)
    if findings:
        for item in findings:
            shot = plan.shots[item["index"]]
            reason = ", ".join(item["codes"])
            prompt = f"{shot.veo_prompt} Previous take failed review for {reason}; keep everything else and fix only that."
            shots[item["index"]].update(
                _film_shot(shot, prompt, job_id, seed, root, video_gen, storage, ledger, 1, paths["shots"][item["index"]])
            )
        findings, visual_qa = _qa(shot_paths, plan, reviewer, ledger, root, seed)
        if findings:
            summary = "; ".join(f"shot {item['index'] + 1}: {', '.join(item['codes'])}" for item in findings)
            raise QualityError(f"visual QA failed after one reshoot: {summary}")

    score, sfx, master_mix = root / "score.wav", root / "sfx.wav", root / "master_mix.wav"
    engine.write_score(str(score), seconds, plan.soundscape_theme, seed)
    sheet = engine.write_sfx(str(sfx), plan, seed)
    engine.mix_master(str(voice), str(score), str(sfx), str(master_mix), seconds, windows)

    captions = root / "captions.ass"
    cues = render.caption_cues([shot.narration_en for shot in plan.shots], windows)
    render.write_captions(cues, str(captions))
    final = root / "final_film.mp4"
    render.assemble(shot_paths, str(master_mix), str(captions), str(final), seconds)
    info = render.assert_master(
        str(final),
        seconds=seconds,
        shots=[(record["path"], record["seconds"]) for record in shots],
        voice_path=str(voice),
        windows=windows,
        captions_path=str(captions),
        cues=cues,
    )
    uris = render.persist(
        storage, job_id,
        stems={"voice": str(voice), "score": str(score), "sfx": str(sfx)},
        master_mix=str(master_mix), final=str(final), shot_count=len(plan.shots),
    )
    uris["plan"] = plan_uri
    uris["shots"] = [record["gcs_uri"] for record in shots]
    for record in shots:
        record.pop("path", None)

    result = FilmResult(
        job_id=job_id,
        premise=text,
        seed=seed,
        duration_seconds=seconds,
        frame=plan.frame,
        resolution=f"{settings.WIDTH}x{settings.HEIGHT}",
        title=plan.title,
        logline=plan.logline,
        plan=plan.schema_dict(),
        plan_source=plan_source,
        voice_source=voice_source,
        visual_qa=visual_qa,
        narration_windows=[list(window) for window in windows],
        sfx_sheet=sheet,
        shots=shots,
        video_path=str(final),
        master_mix_path=str(master_mix),
        gcs=uris,
        ledger=ledger.model_dump(),
        probe=info,
    )
    (root / "job.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


def result_json(result: FilmResult) -> str:
    return json.dumps(result.model_dump(), indent=2, ensure_ascii=False)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "ad":
        from vidgen.ads.cli import main as ad_main
        return ad_main(argv[1:])
    if argv and argv[0] == "cinematic":
        from vidgen.cinematic.cli import main as cinematic_main
        return cinematic_main(argv[1:])
    if not argv or argv[0] in ("promo", "--help", "-h"):
        from vidgen.promo.cli import main as promo_main
        return promo_main(argv[1:] if argv and argv[0] == "promo" else argv or ["--help"])
    parser = argparse.ArgumentParser(description="Sci-fi short film agent: one premise in, one widescreen film out")
    parser.add_argument("--premise", required=True, help="The high-concept premise for the film")
    parser.add_argument("--duration", type=int, default=settings.SCIFI_DURATION, help="30 to 60 seconds, in 5-second steps")
    parser.add_argument("--seed", type=int, default=settings.SCIFI_SEED, help="Same seed and premise reproduce the same film")
    args = parser.parse_args(argv)
    print(result_json(generate(args.premise, duration=args.duration, seed=args.seed)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
