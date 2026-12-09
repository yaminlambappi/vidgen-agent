"""Three approval gates, then one finished film. Scores never count as a pick."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from vidgen.config import settings
from vidgen.promo.budget import Budget, BudgetExhausted
from vidgen.utils.retry import RateLimitExhausted

from . import board, media
from .schema import (
    CANDIDATES_PER_SHOT,
    CinematicError,
    CinematicRequest,
    Concept,
    Treatment,
    accept_model_concepts,
    allocate_shots,
    bpm_for,
    build_treatment,
    concept_prompt,
    concepts_markdown,
    fits_budget,
    generation_mode,
    image_prompt,
    job_budget,
    motion_prompt,
    offline_concepts,
    plan_cost,
    seed_for,
    take_count,
    treatment_markdown,
    validate_request,
)


def generate(
    request: CinematicRequest | dict,
    out: Path,
    *,
    simulation: bool = False,
    concept: int | None = None,
    keyframes: dict | None = None,
    takes: dict | None = None,
) -> dict:
    request = request if isinstance(request, CinematicRequest) else validate_request(request)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    real = bool(settings.is_production and not simulation)
    limit = job_budget(request.budget_usd)
    state = _load_state(out, request, limit)
    if state["estimate"]["veo_takes"] > int(settings.CINEMATIC_MAX_VEO_CLIPS):
        raise CinematicError(
            f"this cut needs {state['estimate']['veo_takes']} Veo takes, above CINEMATIC_MAX_VEO_CLIPS"
        )
    budget = _budget(real, limit, state["estimate"]["veo_takes"])
    budget.restore(state.get("budget_events") or [])
    if not state.get("concepts"):
        _fill_concepts(state, request, real, budget)
    _write_concepts(out, state, limit, budget)
    if concept is None:
        _write_cost(out, state, budget, real)
        return _stop(out, state, real, budget, "awaiting_concept",
                     "Pick a concept. Passing --concept N is the approval. No concept was selected.")
    if not fits_budget(state["estimate"], limit):
        raise CinematicError(
            f"planned worst case ${state['estimate']['worst_case_usd']:.2f} exceeds the ${limit:.2f} hard cap"
        )
    _select_concept(out, state, int(concept))
    treatment = _ensure_treatment(state)
    (out / "treatment.md").write_text(treatment_markdown(treatment, _selected(state)), encoding="utf-8")
    _ensure_keyframes(out, state, real, budget)
    _write_cost(out, state, budget, real)
    if keyframes is not None:
        _set_picks(out, state, "keyframe_picks", _validate_picks(keyframes, state, "keyframes"), "takes")
    elif not state.get("keyframe_picks"):
        board.write_board(out / "review_board.html", board.keyframe_board(state["keyframes"], out_hint=str(out)))
        return _stop(out, state, real, budget, "awaiting_keyframes",
                     "Pick one still per shot. The preselected radio is a rank, not an approval.")
    _ensure_takes(out, state, real, budget)
    _write_cost(out, state, budget, real)
    board.write_board(out / "review_board.html", board.take_board(state["takes"], out_hint=str(out)))
    if takes is None:
        return _stop(out, state, real, budget, "awaiting_takes",
                     "Pick one take per shot. The preselected radio is the highest motion rank, not an approval.")
    state["take_picks"] = _validate_picks(takes, state, "takes")
    _finish(out, state, real, budget)
    return {
        "status": "measurements_ready",
        "mode": "production" if real else "simulation",
        "budget_usd": limit,
        "paid_calls": real,
        "files": _files(out),
        "quality_report": json.loads((out / "quality_report.json").read_text(encoding="utf-8")),
        "message": "Measurements are in quality_report.json and qa_report.md. They do not say whether the film works.",
    }


def _budget(real: bool, limit: float, veo_takes: int) -> Budget:
    return Budget(
        real, budget_usd=limit, max_veo_clips=veo_takes, veo_guard=int(settings.CINEMATIC_MAX_VEO_CLIPS),
        gemini_limit=int(settings.CINEMATIC_MAX_GEMINI_CALLS), image_limit=int(settings.CINEMATIC_MAX_IMAGE_CALLS),
        inclusive_cap=True,
        extra_providers={
            "lyria": (2, settings.CINEMATIC_LYRIA_USD),
            "upscale": (4, settings.CINEMATIC_UPSCALE_USD),
        },
    )


def _load_state(out: Path, request: CinematicRequest, limit: float) -> dict:
    path = out / "job_state.json"
    locked = request.locked()
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved.get("request") == locked and float(saved.get("budget_usd", -1)) == float(limit):
            return saved
    count = len(allocate_shots(request.duration, bpm_for(request.tone)))
    return {
        "version": 1,
        "request": locked,
        "budget_usd": limit,
        "estimate": plan_cost(count),
        "concepts": None,
        "concepts_source": None,
        "selected_concept": None,
        "treatment": None,
        "keyframes": None,
        "keyframe_picks": None,
        "takes": None,
        "take_picks": None,
        "research": {"research_status": "not_run"},
        "image_model": settings.CINEMATIC_IMAGE_MODEL.strip() or settings.PROMO_IMAGE_MODEL,
        "image_model_note": "When paid calls are on and CINEMATIC_IMAGE_MODEL is empty, the project model list is checked for a pro image model.",
        "music": {"source": "not_started"},
        "upscale": {"applied": False, "reason": "not_started"},
        "notes": [],
    }


def _fill_concepts(state: dict, request: CinematicRequest, real: bool, budget: Budget) -> None:
    if real:
        state["research"] = _research(request, budget)
        from .providers import client
        gemini = client(settings.PROMO_GEMINI_LOCATION)
        state["concepts"] = [item.model_dump() for item in _plan_concepts(request, True, budget, gemini, state["research"])]
        state["concepts_source"] = "gemini"
        return
    state["concepts"] = [item.model_dump() for item in offline_concepts(request)]
    state["concepts_source"] = "offline"
    state["research"] = {"research_status": "skipped", "reason": "simulation does not call search", "url": request.url}


def _plan_concepts(request, real: bool, budget, gemini, research: dict) -> list[Concept]:
    if not real:
        return offline_concepts(request)
    from .providers import gemini_json

    facts = research.get("verified_facts") or []
    prompt = concept_prompt(request)
    if facts:
        prompt += "\nVerified facts you may use and must not go beyond:\n" + json.dumps(facts, ensure_ascii=False)
    else:
        prompt += "\nNo verified research facts are available. Use only the client's words."
    return accept_model_concepts(gemini_json(gemini, budget, prompt, "cinematic/concepts"), request)


def _research(request: CinematicRequest, budget: Budget) -> dict:
    from vidgen.ads.research import research
    from vidgen.promo.cloud import Cloud

    try:
        dossier = research(request.company, f"{request.story}\nURL: {request.url}", Cloud(budget, None), budget)
    except Exception as exc:
        return {"research_status": "failed", "reason": type(exc).__name__, "verified_facts": [], "url": request.url}
    data = dossier.model_dump()
    data["url"] = request.url
    return data


def _write_concepts(out: Path, state: dict, limit: float, budget: Budget) -> None:
    hues = {
        "impossible_camera": 210, "match_cut": 32, "scale_shift": 155,
        "dream_transition": 278, "light_atmosphere": 40,
    }
    for concept in state["concepts"]:
        relative = f"swatches/{concept['device']}.jpg"
        media.paint_swatch(out / relative, hues.get(concept["device"], 20))
        concept["swatch"] = relative
    media.write_json(out / "concepts.json", state["concepts"])
    (out / "concepts.md").write_text(concepts_markdown(
        [Concept.model_validate(concept) for concept in state["concepts"]], state["estimate"], limit,
    ), encoding="utf-8")
    board.write_board(out / "review_board.html", board.concept_board(state["concepts"], out_hint=str(out)))
    _save(out, state, budget)


def _select_concept(out: Path, state: dict, concept: int) -> None:
    indexes = {item["index"] for item in state["concepts"]}
    if concept not in indexes:
        raise CinematicError(f"concept must be one of {sorted(indexes)}")
    if state.get("selected_concept") != concept:
        state["selected_concept"] = concept
        state["treatment"] = None
        state["keyframes"] = None
        state["keyframe_picks"] = None
        state["takes"] = None
        state["take_picks"] = None
        for folder in ("keyframes", "takes", "finish"):
            shutil.rmtree(out / folder, ignore_errors=True)


def _selected(state: dict) -> Concept:
    for concept in state["concepts"]:
        if concept["index"] == state["selected_concept"]:
            return Concept.model_validate(concept)
    raise CinematicError("selected concept is missing")


def _ensure_treatment(state: dict) -> Treatment:
    if state.get("treatment"):
        return Treatment.model_validate(state["treatment"])
    treatment = build_treatment(CinematicRequest.model_validate(state["request"]), _selected(state))
    state["treatment"] = treatment.model_dump()
    return treatment


_LAST_IMAGE_CALL_TIME = 0.0

def _paid_keyframe(gemini, budget: Budget, model: str, prompt: str, dest: Path, operation: str, sleep_fn=time.sleep) -> None:
    """Retry a still through a Vertex 429. Existing files are left untouched by the caller."""
    from .providers import generate_keyframe
    global _LAST_IMAGE_CALL_TIME

    print(f"[keyframe] {operation}", flush=True)
    last: RateLimitExhausted | None = None
    
    for attempt in range(1, 5):
        now = time.time()
        gap = max(35.0, float(settings.CINEMATIC_IMAGE_GAP_SECONDS))
        if last is not None and "429" in str(last):
            gap = max(60.0, gap)
            
        elapsed = now - _LAST_IMAGE_CALL_TIME
        if _LAST_IMAGE_CALL_TIME > 0 and elapsed < gap:
            wait = gap - elapsed
            if last is not None:
                print(f"[keyframe] {operation} waiting {wait:.1f}s ({last})", flush=True)
            sleep_fn(wait)
            
        _LAST_IMAGE_CALL_TIME = time.time()
        try:
            generate_keyframe(gemini, budget, model, prompt, dest, operation, attempt)
            return
        except BudgetExhausted as exc:
            raise CinematicError(f"hard stop during keyframes: {exc}") from exc
        except RateLimitExhausted as exc:
            last = exc
            continue

    raise CinematicError(f"{operation} stayed rate limited: {last}") from last


def _ensure_keyframes(out: Path, state: dict, real: bool, budget: Budget) -> None:
    if state.get("keyframes"):
        return
    treatment = Treatment.model_validate(state["treatment"])
    model = state["image_model"]
    gemini = None
    if real:
        from .providers import choose_image_model, client, list_model_names
        gemini = client(settings.PROMO_GEMINI_LOCATION)
        try:
            model = choose_image_model(list_model_names(gemini))
            state["image_model_note"] = f"selected {model} from the project model list"
        except Exception as exc:
            state["image_model_note"] = f"model list failed ({type(exc).__name__}); using {model}"
        state["image_model"] = model
    (out / "keyframes").mkdir(parents=True, exist_ok=True)
    rows = []
    for shot in treatment.shots:
        measured = []
        for candidate in range(1, CANDIDATES_PER_SHOT + 1):
            relative = f"keyframes/shot-{shot.index:02d}-c{candidate}.jpg"
            dest = out / relative
            if not dest.is_file() or dest.stat().st_size == 0:
                if real:
                    _paid_keyframe(
                        gemini, budget, model, image_prompt(treatment, shot, candidate), dest,
                        f"keyframe/{shot.index}/{candidate}",
                    )
                else:
                    media.paint_still(dest, shot.index, candidate, (shot.focal_x, shot.focal_y))
            measured.append({"index": candidate, "src": relative, **media.measure_still(dest)})
        media.rank_stills(measured)
        rows.append({
            "index": shot.index, "role": shot.role, "hero": shot.hero,
            "rank_method": "measured luminance contrast; a rank, not a selection",
            "candidates": measured,
        })
    state["keyframes"] = rows


def _ensure_takes(out: Path, state: dict, real: bool, budget: Budget) -> None:
    if state.get("takes"):
        return
    treatment = Treatment.model_validate(state["treatment"])
    picks = {int(key): int(value) for key, value in state["keyframe_picks"].items()}
    (out / "takes").mkdir(parents=True, exist_ok=True)
    veo = storage = None
    if real:
        from vidgen.providers.storage import CloudStorageProvider
        from vidgen.providers.video import VeoVideoGenerator
        veo = VeoVideoGenerator()
        veo.model = settings.PROMO_VEO_MODEL
        storage = CloudStorageProvider()
    previous_uri = None
    rows = []
    for position, shot in enumerate(treatment.shots):
        first = out / f"keyframes/shot-{shot.index:02d}-c{picks[shot.index]}.jpg"
        nxt = treatment.shots[position + 1] if position + 1 < len(treatment.shots) else None
        last_path = out / f"keyframes/shot-{nxt.index:02d}-c{picks[nxt.index]}.jpg" if nxt else None
        takes = []
        for take_index in range(1, take_count(shot) + 1):
            mode = generation_mode(
                shot, take_index,
                has_next=bool(last_path and last_path.is_file()),
                has_previous=position > 0,
            )
            relative = f"takes/shot-{shot.index:02d}-t{take_index}.mp4"
            dest = out / relative
            source = "simulation"
            remote_uri = None
            seed = seed_for(int(state["request"]["seed"]), shot.index, take_index)
            if not dest.is_file() or dest.stat().st_size == 0:
                if real:
                    extend = previous_uri if mode == "extend" else None
                    used_mode = mode if mode != "extend" or extend else "image_to_video"
                    try:
                        from .providers import render_veo_take
                        remote_uri = None
                        for wait in (0, 30, 60, 120):
                            if wait:
                                print(f"[veo] shot {shot.index} take {take_index} rate limited, waiting {wait}s", flush=True)
                                time.sleep(wait)
                            try:
                                remote_uri = render_veo_take(
                                    veo, storage, budget,
                                    prompt=motion_prompt(treatment, shot, take_index, used_mode),
                                    dest=dest,
                                    remote=f"gs://{settings.GCS_BUCKET}/cinematic/{out.name}/{shot.index}-{take_index}/",
                                    shot_id=f"cine-{shot.index}-{take_index}",
                                    seed=seed, first=str(first),
                                    last=str(last_path) if used_mode == "first_last" and last_path else None,
                                    extend=extend,
                                )
                                break
                            except RateLimitExhausted:
                                remote_uri = None
                        if not remote_uri:
                            raise RateLimitExhausted("veo", settings.PROMO_VEO_MODEL, f"cine-{shot.index}-{take_index}", 4, "429")
                        source = "veo"
                        mode = used_mode
                    except BudgetExhausted as exc:
                        media.simulate_take(dest, seed)
                        source = "fallback"
                        mode = "fallback"
                        state["notes"].append(f"shot {shot.index} take {take_index} stopped at the cap: {exc}")
                    except Exception as exc:
                        media.simulate_take(dest, seed)
                        source = "fallback"
                        mode = "fallback"
                        state["notes"].append(f"shot {shot.index} take {take_index} fallback after {type(exc).__name__}")
                else:
                    media.simulate_take(dest, seed)
            elif real:
                source = "veo"
            window = media.best_window(dest, shot.duration)
            takes.append({
                "index": take_index, "src": relative, "seed": seed, "mode": mode, "source": source,
                "remote_uri": remote_uri, "motion_score": window["score"],
                "window_start": window["start"], "window_end": window["end"],
                "source_duration": window["source_duration"], "used_full_clip": False,
            })
        ranked = sorted(takes, key=lambda item: (-item["motion_score"], item["index"]))
        top = ranked[0]["index"]
        for item in takes:
            item["rank"] = next(rank for rank, row in enumerate(ranked, 1) if row["index"] == item["index"])
            item["top"] = item["index"] == top
        if mode_note := next((item for item in takes if item["mode"] == "extend"), None):
            mode_note["extend_note"] = "Extend uses the highest-ranked previous take available at generation time."
        rows.append({"index": shot.index, "hero": shot.hero, "takes": takes})
        best = next(item for item in takes if item["top"])
        if best.get("remote_uri"):
            previous_uri = best["remote_uri"]
    state["takes"] = rows


def _finish(out: Path, state: dict, real: bool, budget: Budget) -> None:
    treatment = Treatment.model_validate(state["treatment"])
    request = CinematicRequest.model_validate(state["request"])
    picks = {int(key): int(value) for key, value in state["take_picks"].items()}
    work = out / "finish"
    work.mkdir(parents=True, exist_ok=True)
    score_path, music_note = _music(work, state, real, budget, treatment)
    voice_path = _voice(work, state, real, budget, request) if request.voiceover else None
    seconds = float(request.duration)
    _mix, sound_log = media.build_soundtrack(treatment.sound_plan, request.tone, seconds, work, score_path, voice_path)
    mix = media.add_whooshes(treatment.sound_plan, treatment, _mix, work)
    sound_log["whooshes_at_sec"] = media.whoosh_cuts(treatment)
    sound_log.update(music_note)
    state["music"] = sound_log
    state["upscale"] = _upscale_note(real)
    outputs = {
        "master.mp4": ((1920, 1080), request.letterbox, 1.0),
        "final_16x9.mp4": ((1920, 1080), False, 1.12),
        "final_9x16.mp4": ((1080, 1920), False, 1.0),
    }
    decisions = []
    for name, (canvas, letterbox, zoom) in outputs.items():
        title = work / f"title-{name}.png"
        media.render_title_card(request, canvas, title)
        pieces = []
        piece_dir = work / name.replace(".mp4", "")
        for shot in treatment.shots:
            take = _chosen_take(state, shot.index, picks[shot.index])
            piece = piece_dir / f"shot-{shot.index:02d}.mp4"
            media.render_piece(
                out / take["src"], piece, shot,
                {"start": take["window_start"], "end": take["window_end"]},
                canvas=canvas, focal_zoom=zoom, letterbox=letterbox,
                title=title if shot.index == treatment.shots[-1].index else None,
            )
            pieces.append(piece)
            if name == "master.mp4":
                decisions.append({
                    "index": shot.index, "hero": shot.hero, "source": take["source"],
                    "selected_take": take["index"], "selected_rank": take["rank"],
                    "agent_top_take": next(item["index"] for item in _shot_takes(state, shot.index) if item["top"]),
                    "window_start": take["window_start"], "window_end": take["window_end"],
                    "source_duration": take["source_duration"], "used_full_clip": False,
                    "continuity": shot.continuity, "speed_ramp": shot.speed_ramp,
                    "focal": [shot.focal_x, shot.focal_y], "motion_score": take["motion_score"],
                })
        media.assemble(pieces, mix, out / name, seconds)
    state["decisions"] = decisions
    _write_measurements(out, state, real)
    _write_cost(out, state, budget, real)
    _save(out, state, budget)


def _music(work: Path, state: dict, real: bool, budget: Budget, treatment: Treatment):
    note = {"music_generator": None, "music_fallback": "bundled CC0 library"}
    if not real:
        note["music_fallback"] = "simulation uses the bundled CC0 library; a music model is not called"
        return None, note
    from .providers import choose_music_model, client, generate_score, list_model_names
    try:
        gemini = client(settings.PROMO_GEMINI_LOCATION)
        model = choose_music_model(list_model_names(gemini))
    except Exception as exc:
        note["music_fallback"] = f"model list failed ({type(exc).__name__}); using the CC0 library"
        return None, note
    if not model:
        note["music_fallback"] = "no Lyria model configured or listed; using the CC0 library"
        return None, note
    dest = work / "lyria-score.wav"
    prompt = (
        f"Original instrumental score at {treatment.sound_plan.bpm:g} BPM. No vocals. "
        "Do not quote or imitate an existing song. Follow this tempo map: "
        + treatment.sound_plan.model_dump_json()
    )
    try:
        generate_score(gemini, budget, model, prompt, dest)
    except Exception as exc:
        note["music_fallback"] = f"music model failed ({type(exc).__name__}); using the CC0 library"
        return None, note
    note["music_generator"] = model
    note["music_fallback"] = None
    return dest, note


def _voice(work: Path, state: dict, real: bool, budget: Budget, request: CinematicRequest):
    from vidgen.promo.voice import local_line

    line = " ".join(request.story.replace("\n", " ").split()[:18])
    dest = work / "voice.wav"
    if real:
        try:
            from google.cloud import texttospeech
            from vidgen.promo.voice import _voice_catalog
            from vidgen.utils.retry import call_with_retry

            name = _voice_catalog("en-US")[0]

            def _speak():
                client = texttospeech.TextToSpeechClient()
                return client.synthesize_speech(
                    input=texttospeech.SynthesisInput(text=line),
                    voice=texttospeech.VoiceSelectionParams(language_code="en-US", name=name),
                    audio_config=texttospeech.AudioConfig(
                        audio_encoding=texttospeech.AudioEncoding.LINEAR16, sample_rate_hertz=48000,
                    ),
                )

            response = call_with_retry(
                _speak, "tts", name, "cinematic/voice", max_attempts=2,
                before_attempt=lambda: budget.reserve("tts", "cinematic/voice", max(1, len(line))),
            )
            dest.write_bytes(response.audio_content)
            state["voice"] = {"source": name, "style": settings.PROMO_STYLE_DIRECTION, "line": line}
            return dest
        except Exception as exc:
            state["notes"].append(f"cloud voice unavailable ({type(exc).__name__}); local speech used")
    local_line(line, dest, "en-US", profile_id=1)
    state["voice"] = {"source": "local_espeak", "style": settings.PROMO_STYLE_DIRECTION, "line": line}
    return dest


def _upscale_note(real: bool) -> dict:
    if not real:
        return {"applied": False, "reason": "simulation does not call an upscale model"}
    from .providers import choose_upscale_model, client, list_model_names
    try:
        model = choose_upscale_model(list_model_names(client(settings.GOOGLE_CLOUD_LOCATION)))
    except Exception as exc:
        return {"applied": False, "reason": f"model list failed ({type(exc).__name__})"}
    if not model:
        return {"applied": False, "reason": "no upscale model configured or listed on the project"}
    return {
        "applied": False,
        "model": model,
        "reason": "An image upscale model is listed. It was not run on the motion master, because that API upscales stills rather than a film.",
    }


def _write_measurements(out: Path, state: dict, real: bool) -> None:
    master = out / "master.mp4"
    measured = media.measure_master(master)
    opening = media.span_measurement(master, 0, 3, out / "finish" / "span-open.mp4")
    closing_start = max(0.0, measured["duration_sec"] - 3)
    closing = media.span_measurement(master, closing_start, 3, out / "finish" / "span-close.mp4")
    failures = []
    if abs(measured["duration_sec"] - state["request"]["duration"]) > 0.25:
        failures.append(f"duration {measured['duration_sec']}s is outside 0.25s of {state['request']['duration']}s")
    if abs(measured["audio_loudness_lufs"] + 14) > 1:
        failures.append(f"integrated loudness {measured['audio_loudness_lufs']} LUFS is outside -14 +/- 1")
    if measured["audio_true_peak_dbtp"] >= -1:
        failures.append(f"true peak {measured['audio_true_peak_dbtp']} dBTP is not below -1")
    for row in state["decisions"]:
        length = round(row["window_end"] - row["window_start"], 3)
        if length < 1.5 - 0.05 or length > 4.0 + 0.05:
            failures.append(f"shot {row['index']} window {length}s is outside 1.5-4s")
        if row["source_duration"] - length < 0.5:
            failures.append(f"shot {row['index']} window is the full clip")
    quality = {
        "technical_failures": failures,
        "master": measured,
        "letterbox": bool(state["request"]["letterbox"]),
        "frame_interpolation": "not applied; source clips are already 24 fps",
        "stabilization": "not applied; finishing did not measure a warp spike that required a repair",
        "grade": "contrast, saturation, gamma, halation, vignette, and fine grain are in the finishing filter",
        "upscale": state["upscale"],
        "shots": state["decisions"],
        "opening_3s": opening,
        "closing_3s": closing,
        "statement": "These are measurements. They do not say whether the film works.",
    }
    media.write_json(out / "quality_report.json", quality)
    (out / "qa_report.md").write_text(_qa(state, quality, real), encoding="utf-8")


def _qa(state: dict, quality: dict, real: bool) -> str:
    ranked = sorted(state["decisions"], key=lambda row: (row["motion_score"], row["index"]))
    opening, closing = quality["opening_3s"], quality["closing_3s"]
    master = quality["master"]
    lines = [
        "# Measurements", "", "No aesthetic verdict is included.", "",
        f"Mode: {'production' if real else 'simulation'}.", "",
        "## Real takes and fallbacks", "",
    ]
    for row in state["decisions"]:
        lines.append(
            f"- Shot {row['index']}: source `{row['source']}`, selected take {row['selected_take']} "
            f"(automated rank {row['selected_rank']}, agent top take {row['agent_top_take']}), "
            f"window {row['window_start']}s–{row['window_end']}s of a {row['source_duration']}s clip."
        )
    lines += ["", "## Weakest 3 shots", "",
              "Ordered by the lowest measured motion score of the selected take. This orders measurements.", ""]
    for row in ranked[:3]:
        lines.append(f"- Shot {row['index']}: motion score {row['motion_score']}, source `{row['source']}`.")
    lines += [
        "", "## First 3 seconds", "",
        f"{opening['start']}s–{opening['end']}s. Mean frame-to-frame YDIF {opening['mean_ydif']}. "
        f"Near-frozen frames {opening['frozen_frame_pct']}%.",
        "", "## Last 3 seconds", "",
        f"{closing['start']}s–{closing['end']}s. Mean frame-to-frame YDIF {closing['mean_ydif']}. "
        f"Near-frozen frames {closing['frozen_frame_pct']}%.",
        "", "## Soundtrack", "",
        f"Music note: {state.get('music', {}).get('music_fallback') or state.get('music', {}).get('music_generator')}.",
        f"Integrated loudness {master['audio_loudness_lufs']} LUFS. "
        f"True peak {master['audio_true_peak_dbtp']} dBTP. Loudness range {master['audio_lra_lu']} LU.",
        "", "## Technical failures", "",
    ]
    lines.extend(f"- {item}" for item in quality["technical_failures"]) if quality["technical_failures"] else lines.append("- None of the measured technical checks failed.")
    lines.append("")
    return "\n".join(lines)


def _set_picks(out: Path, state: dict, field: str, picks: dict[int, int], downstream: str) -> None:
    previous = state.get(field)
    normalized = {str(key): value for key, value in picks.items()}
    if previous is not None and {int(key): int(value) for key, value in previous.items()} != picks:
        state["takes"] = None
        state["take_picks"] = None
        shutil.rmtree(out / downstream, ignore_errors=True)
        shutil.rmtree(out / "finish", ignore_errors=True)
    state[field] = normalized


def _validate_picks(picks: dict, state: dict, kind: str) -> dict[int, int]:
    treatment = Treatment.model_validate(state["treatment"])
    chosen = {int(key): int(value) for key, value in (picks or {}).items()}
    expected = {shot.index for shot in treatment.shots}
    if set(chosen) != expected:
        raise CinematicError(f"{kind} picks must name every shot: {sorted(expected)}")
    for shot in treatment.shots:
        value = chosen[shot.index]
        limit = take_count(shot) if kind == "takes" else CANDIDATES_PER_SHOT
        if not 1 <= int(value) <= limit:
            raise CinematicError(f"shot {shot.index} {kind} choice {value} is outside 1..{limit}")
    return chosen


def _chosen_take(state: dict, shot_index: int, take_index: int) -> dict:
    for item in _shot_takes(state, shot_index):
        if int(item["index"]) == int(take_index):
            return item
    raise CinematicError(f"shot {shot_index} has no take {take_index}")


def _shot_takes(state: dict, shot_index: int) -> list[dict]:
    for shot in state["takes"]:
        if int(shot["index"]) == int(shot_index):
            return shot["takes"]
    raise CinematicError(f"shot {shot_index} was not generated")


def _write_cost(out: Path, state: dict, budget: Budget, real: bool) -> None:
    report = budget.report()
    report.update({
        "budget_usd": state["budget_usd"],
        "budget_env": "CINEMATIC_JOB_BUDGET_USD",
        "hard_stop": "a paid reservation is refused when it would exceed budget_usd",
        "veo_seconds_billed_meaning": (
            "Seconds submitted to Veo on calls that passed the reservation check. "
            "Simulation submits none. Cloud Billing is the invoice."
        ),
        "planned": state["estimate"],
        "fits_in_budget": fits_budget(state["estimate"], state["budget_usd"]),
        "paid_calls_enabled": real,
        "image_model": state.get("image_model"),
        "image_model_note": state.get("image_model_note"),
        "upscale": state.get("upscale"),
        "music": state.get("music"),
    })
    media.write_json(out / "cost_report.json", report)


def _stop(out: Path, state: dict, real: bool, budget: Budget, status: str, message: str) -> dict:
    _save(out, state, budget)
    return {
        "status": status,
        "mode": "production" if real else "simulation",
        "budget_usd": state["budget_usd"],
        "paid_calls": real,
        "concepts": [
            {"rank": item["rank"], "index": item["index"], "title": item["title"],
             "device": item["device"], "scores": item["scores"]}
            for item in sorted(state["concepts"], key=lambda row: row["rank"])
        ],
        "estimate": state["estimate"],
        "files": _files(out),
        "message": message,
    }


def _files(out: Path) -> dict:
    names = (
        "concepts.json", "concepts.md", "review_board.html", "cost_report.json",
        "treatment.json", "treatment.md", "quality_report.json", "qa_report.md",
        "master.mp4", "final_16x9.mp4", "final_9x16.mp4",
    )
    return {name: str(out / name) for name in names if (out / name).is_file()}


def _save(out: Path, state: dict, budget: Budget | None = None) -> None:
    if budget is not None:
        state["budget_events"] = list(budget.events)
    if state.get("treatment"):
        media.write_json(out / "treatment.json", state["treatment"])
    media.write_json(out / "job_state.json", {key: value for key, value in state.items() if not str(key).startswith("_")})
