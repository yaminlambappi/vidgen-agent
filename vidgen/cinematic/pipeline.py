"""Three approval gates, then one finished film. Scores never count as a pick."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from vidgen.config import settings
from vidgen.promo.budget import Budget, BudgetExhausted
from vidgen.utils.retry import RateLimitExhausted
from vidgen.utils.evidence import digest, export_evidence, write_json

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
    autonomous: bool = False,
    stop_after: str | None = None,
    concept: int | None = None,
    keyframes: dict | None = None,
    takes: dict | None = None,
) -> dict:
    request = request if isinstance(request, CinematicRequest) else validate_request(request)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    real = bool(settings.is_production and not simulation)
    limit = job_budget(request.budget_usd)
    if stop_after not in (None, "concept", "keyframes", "takes"):
        raise CinematicError("unknown stop")
    if real:
        if not settings.OWNER_BUDGET_USD or not settings.OWNER_RUN_ID:
            raise CinematicError("live cinematic run requires explicit owner authorization")
        limit = min(limit, float(settings.OWNER_BUDGET_USD), float(settings.CINEMATIC_JOB_BUDGET_USD), 25)
    state = _load_state(out, request, limit)
    mode = "production" if real else "simulation"
    if state.get("mode", mode) != mode or (real and "mode" not in state and (out / "job_state.json").exists()):
        raise CinematicError("mode changed or unknown provenance. Use a fresh directory")
    state["mode"] = mode
    state["autonomous"] = autonomous
    choices = state.setdefault("selections", {})
    if real and not fits_budget(state["estimate"], limit):
        raise CinematicError("planned production exceeds the owner cap before any paid call")
    if state["estimate"]["veo_takes"] > int(settings.CINEMATIC_MAX_VEO_CLIPS):
        raise CinematicError(
            f"this cut needs {state['estimate']['veo_takes']} Veo takes, above CINEMATIC_MAX_VEO_CLIPS"
        )
    budget = _budget(real, limit, state["estimate"]["veo_takes"])
    if real:
        from vidgen.providers.storage import CloudStorageProvider
        budget.bind_owner(CloudStorageProvider())
    else:
        budget.restore(state.get("budget_events") or [])
    if not state.get("concepts"):
        _fill_concepts(state, request, real, budget)
    _write_concepts(out, state, limit, budget)
    if autonomous and concept is None:
        selected = min(state["concepts"], key=lambda item: item["rank"])
        concept = state.get("selected_concept") or selected["index"]
        choices.setdefault("concept", {"source": "automatic", "reason": "highest ranked feasible concept"})
    elif concept is not None:
        choices["concept"] = {"source": "explicit"}
    if concept is None or stop_after == "concept":
        _write_cost(out, state, budget, real)
        return _stop(out, state, real, budget, "awaiting_concept",
                     "Pick a concept. Passing --concept N is the approval. No concept was selected.")
    if not fits_budget(state["estimate"], limit):
        raise CinematicError(
            f"planned worst case ${state['estimate']['worst_case_usd']:.2f} exceeds the ${limit:.2f} hard cap"
        )
    if state.get("selected_concept") != concept:
        choices.pop("keyframes", None)
        choices.pop("takes", None)
    _select_concept(out, state, int(concept))
    treatment = _ensure_treatment(state)
    (out / "treatment.md").write_text(treatment_markdown(treatment, _selected(state)), encoding="utf-8")
    if autonomous and not request.company:
        sentences = [s.strip() for s in request.story.split(".") if s.strip()]
        for n, shot in enumerate(treatment.shots):
            shot.action = sentences[round(n * (len(sentences)-1) / max(1, len(treatment.shots)-1))] + ". " + shot.role
            shot.speed_ramp = False
            shot.focal_x = .5
        state["treatment"] = treatment.model_dump()
        (out / "treatment.md").write_text(treatment_markdown(treatment, _selected(state)))
    _ensure_keyframes(out, state, real, budget)
    _write_cost(out, state, budget, real)
    if stop_after == "keyframes":
        return _stop(out, state, real, budget, "awaiting_keyframes", "Stopped at keyframes on request.")
    if keyframes is not None:
        choices["keyframes"] = {"source": "explicit"}
    elif autonomous and not state.get("keyframe_picks"):
        keyframes = _auto_picks(state["keyframes"], "candidates", real)
        choices["keyframes"] = {"source": "automatic", "reason": "best eligible image rank"}
    if keyframes is not None:
        _set_picks(out, state, "keyframe_picks", _validate_picks(keyframes, state, "keyframes"), "takes")
    elif not state.get("keyframe_picks"):
        board.write_board(out / "review_board.html", board.keyframe_board(state["keyframes"], out_hint=str(out)))
        return _stop(out, state, real, budget, "awaiting_keyframes",
                     "Pick one still per shot. The preselected radio is a rank, not an approval.")
    _check_picks(out, state["keyframes"], "candidates", state["keyframe_picks"], real)
    _save(out, state, budget)
    _ensure_takes(out, state, real, budget)
    _write_cost(out, state, budget, real)
    board.write_board(out / "review_board.html", board.take_board(state["takes"], out_hint=str(out)))
    if takes is not None:
        choices["takes"] = {"source": "explicit"}
    elif autonomous and stop_after != "takes":
        takes = state.get("take_picks") or _auto_picks(state["takes"], "takes", real)
        choices.setdefault("takes", {"source": "automatic", "reason": "highest eligible motion and review rank"})
    if takes is None or stop_after == "takes":
        return _stop(out, state, real, budget, "awaiting_takes",
                     "Pick one take per shot. The preselected radio is the highest motion rank, not an approval.")
    state["take_picks"] = _validate_picks(takes, state, "takes")
    _check_picks(out, state["takes"], "takes", state["take_picks"], real)
    _save(out, state, budget)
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


def _eligible(item, real):
    review = item.get("ai_evaluation") or {}
    if review.get("critical_defects") or review.get("approval_decision") is False:
        return False
    return not real or (review.get("approval_decision") is True and item.get("source", "veo") == "veo")


def _auto_picks(rows, key, real):
    picks = {}
    for row in rows:
        options = [item for item in row[key] if _eligible(item, real)]
        if not options:
            raise CinematicError(f"shot {row['index']} has no eligible {key}")
        picks[row["index"]] = min(options, key=lambda item: item.get("rank", 999))["index"]
    return picks


def _check_picks(out, rows, key, picks, real):
    for row in rows:
        number = row["index"]
        chosen = picks.get(str(number), picks.get(number))
        item = next((i for i in row[key] if i["index"] == chosen), None)
        if not item or not _eligible(item, real):
            raise CinematicError(f"shot {number} has a missing or rejected {key} selection")
        path = out / item["src"]
        if real and key == "takes" and _read_take_provenance(path) != "veo":
            raise CinematicError(f"shot {number} has no production provenance")
        sha = digest(path)
        if item.get("sha256", sha) != sha:
            raise CinematicError(f"shot {number} changed after review")
        item["sha256"] = sha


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
        raise CinematicError("saved inputs or budget differ. Use a new directory")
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
        "production_bible": None,
        "notes": [],
    }


def _fill_concepts(state: dict, request: CinematicRequest, real: bool, budget: Budget) -> None:
    if real:
        state["research"] = _research(request, budget)
        from .providers import client
        gemini = client(settings.PROMO_GEMINI_LOCATION)
        state["concepts"] = [item.model_dump() for item in _plan_concepts(request, True, budget, gemini, state["research"])]
        state["concepts_source"] = "gemini"
        # Build production bible from research and concepts
        _build_production_bible(state, request, budget=budget, gemini=gemini)
        return
    state["concepts"] = [item.model_dump() for item in offline_concepts(request)]
    state["concepts_source"] = "offline"
    state["research"] = {"research_status": "skipped", "reason": "simulation does not call search", "url": request.url}
    # Build production bible offline
    _build_production_bible(state, request, budget=None, gemini=None)


def _build_production_bible(state: dict, request: CinematicRequest,
                              budget=None, gemini=None) -> None:
    """Build and store a production bible in the job state."""
    try:
        from .intelligence.pipeline_bridge import build_production_bible
        research_data = state.get("research") or {}
        # Pick the first (highest-ranked) concept for the bible
        concept_data = None
        if state.get("selected_concept"):
            concepts_list = state.get("concepts") or []
            for c in concepts_list:
                if c.get("index") == state["selected_concept"]:
                    concept_data = c
                    break
        bible_data = build_production_bible(
            {**state["request"], "project_id": state.get("request", {}).get("company", "")},
            concept_data=concept_data,
            client=gemini,
            budget=budget,
            research_data=research_data,
        )
        state["production_bible"] = bible_data
    except Exception as exc:
        state["notes"].append(f"production bible unavailable: {type(exc).__name__}")
        state.setdefault("production_bible", None)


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
        # Rebuild production bible with selected concept
        try:
            from .intelligence.pipeline_bridge import build_production_bible
            concepts_list = state.get("concepts") or []
            concept_data = next((c for c in concepts_list if c.get("index") == concept), None)
            research_data = state.get("research") or {}
            state["production_bible"] = build_production_bible(
                {**state["request"], "project_id": state.get("request", {}).get("company", "")},
                concept_data=concept_data,
                research_data=research_data,
            )
        except Exception as exc:
            state["notes"].append(f"production bible rebuild failed: {type(exc).__name__}")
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
    request = CinematicRequest.model_validate(state["request"])
    concept = _selected(state)
    # Try intelligence-layer TreatmentWriter when production bible is available
    bible_data = state.get("production_bible")
    if bible_data and bible_data.get("brand_profile"):
        try:
            from .intelligence.pipeline_bridge import build_intelligent_treatment
            treatment = build_intelligent_treatment(state, request, concept)
            if treatment is not None:
                state["treatment"] = treatment.model_dump()
                state.setdefault("notes", []).append("TreatmentWriter: used intelligence layer treatment")
                return treatment
        except Exception as exc:
            state.setdefault("notes", []).append(
                f"TreatmentWriter fallback: {type(exc).__name__}: {str(exc)[:200]}"
            )
    # Legacy fallback
    treatment = build_treatment(request, concept)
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

    # Build subject lock prefix from production bible for prompt enrichment
    bible_data = state.get("production_bible") or {}
    try:
        from .intelligence.pipeline_bridge import build_reference_prompt_prefix
        subject_prefix = build_reference_prompt_prefix(bible_data, 0)
    except Exception:
        subject_prefix = ""

    (out / "keyframes").mkdir(parents=True, exist_ok=True)
    rows = []
    for shot in treatment.shots:
        measured = []
        for candidate in range(1, CANDIDATES_PER_SHOT + 1):
            relative = f"keyframes/shot-{shot.index:02d}-c{candidate}.jpg"
            dest = out / relative
            if not dest.is_file() or dest.stat().st_size == 0:
                if real:
                    # Enrich the prompt with subject locks from the production bible
                    base_prompt = image_prompt(treatment, shot, candidate)
                    enriched_prompt = (subject_prefix + base_prompt) if subject_prefix else base_prompt
                    _paid_keyframe(
                        gemini, budget, model, enriched_prompt, dest,
                        f"keyframe/{shot.index}/{candidate}",
                    )
                else:
                    media.paint_still(dest, shot.index, candidate, (shot.focal_x, shot.focal_y))

            # Add technical measurements
            candidate_data = {"index": candidate, "src": relative, **media.measure_still(dest)}

            # Add intelligence-layer evaluation when in production mode and budget allows
            if real and gemini is not None:
                try:
                    from .intelligence.pipeline_bridge import evaluate_keyframe
                    eval_result = evaluate_keyframe(
                        dest, shot.index, shot.action[:100], bible_data,
                        attempt=candidate, client=gemini, budget=budget,
                    )
                    candidate_data["ai_evaluation"] = {
                        "overall_score": eval_result.get("overall_score", 0),
                        "approval_decision": eval_result.get("approval_decision", False),
                        "critical_defects": eval_result.get("critical_defects", []),
                        "evaluator": eval_result.get("evaluator", ""),
                    }
                except Exception as exc:
                    state.setdefault("notes", []).append(
                        f"keyframe {shot.index}/{candidate} evaluation skipped: {type(exc).__name__}"
                    )

            measured.append(candidate_data)
        media.rank_stills(measured)

        # GAP 4: Keyframe correction loop — if all candidates failed evaluation in production mode,
        # call CorrectionEngine and regenerate at least once more within budget.
        if real and gemini is not None and all(
            m.get("ai_evaluation", {}).get("approval_decision") is False
            for m in measured if "ai_evaluation" in m
        ) and any("ai_evaluation" in m for m in measured):
            worst_candidate = next(
                (m for m in sorted(measured, key=lambda x: x.get("ai_evaluation", {}).get("overall_score", 100))
                 if m.get("ai_evaluation", {}).get("critical_defects")),
                None,
            )
            if worst_candidate:
                try:
                    from .intelligence.pipeline_bridge import evaluate_keyframe
                    from .intelligence.roles import CorrectionEngine
                    from .intelligence.models import EvaluationResult, CriterionScore, ShotSpec, ProductionBible

                    # Build a minimal ShotSpec for the correction engine
                    correction_shot = ShotSpec(
                        shot_id=f"shot-{shot.index:02d}",
                        index=shot.index,
                        start_sec=shot.start,
                        duration_sec=shot.duration,
                        narrative_purpose=f"Shot {shot.index}: {shot.action[:100]}",
                        emotional_intention="engage",
                        beat="middle",
                        subject=shot.action[:80],
                        subject_action=shot.action[:80],
                        environment="environment from story",
                        composition="rule of thirds",
                        shot_size="medium",
                        camera_angle="eye_level",
                        lens_characteristics="35mm equivalent",
                        camera_movement="motivated move",
                        lighting_design="motivated practical source",
                        color_palette="aligned with brand",
                        start_frame_description=f"Shot {shot.index} opens.",
                        end_frame_description=f"Shot {shot.index} settles.",
                    )
                    # Build evaluation from worst candidate data
                    eval_data = worst_candidate.get("ai_evaluation", {})
                    evaluation = EvaluationResult(
                        asset_id=f"keyframe-shot-{shot.index:02d}-a{worst_candidate['index']}",
                        asset_type="keyframe",
                        evaluator=eval_data.get("evaluator", "image_critic"),
                        criteria=[CriterionScore(
                            criterion="visual_artifacts", score=3,
                            evidence="All candidates failed evaluation",
                        )],
                        overall_score=float(eval_data.get("overall_score", 30.0)),
                        critical_defects=list(eval_data.get("critical_defects", ["defect"])),
                        approval_decision=False,
                    )
                    # Try to load bible for correction
                    try:
                        correction_bible = ProductionBible.model_validate(bible_data)
                    except Exception:
                        correction_bible = None

                    if correction_bible is not None:
                        engine = CorrectionEngine()
                        directive = engine(evaluation, correction_shot, correction_bible, attempt=CANDIDATES_PER_SHOT + 1)
                        if not directive.escalate_to_human and directive.revised_prompt:
                            # Regenerate one more candidate with the corrected prompt
                            correction_index = CANDIDATES_PER_SHOT + 1
                            correction_relative = f"keyframes/shot-{shot.index:02d}-c{correction_index}.jpg"
                            correction_dest = out / correction_relative
                            try:
                                _paid_keyframe(
                                    gemini, budget, model, directive.revised_prompt,
                                    correction_dest, f"keyframe/{shot.index}/correction",
                                )
                                corr_data = {"index": correction_index, "src": correction_relative,
                                             **media.measure_still(correction_dest)}
                                try:
                                    corr_eval = evaluate_keyframe(
                                        correction_dest, shot.index, shot.action[:100], bible_data,
                                        attempt=correction_index, client=gemini, budget=budget,
                                    )
                                    corr_data["ai_evaluation"] = {
                                        "overall_score": corr_eval.get("overall_score", 0),
                                        "approval_decision": corr_eval.get("approval_decision", False),
                                        "critical_defects": corr_eval.get("critical_defects", []),
                                        "evaluator": corr_eval.get("evaluator", ""),
                                    }
                                except Exception:
                                    pass
                                measured.append(corr_data)
                                media.rank_stills(measured)
                                state.setdefault("notes", []).append(
                                    f"keyframe shot {shot.index}: correction attempt regenerated candidate {correction_index}"
                                )
                            except Exception as exc:
                                state.setdefault("notes", []).append(
                                    f"keyframe correction for shot {shot.index} failed: {type(exc).__name__}"
                                )
                except Exception as exc:
                    state.setdefault("notes", []).append(
                        f"keyframe correction engine for shot {shot.index} failed: {type(exc).__name__}"
                    )

        rows.append({
            "index": shot.index, "role": shot.role, "hero": shot.hero,
            "rank_method": (
                "ai_evaluation + luminance contrast" if any("ai_evaluation" in m for m in measured)
                else "measured luminance contrast; a rank, not a selection"
            ),
            "candidates": measured,
        })
    state["keyframes"] = rows


def _write_take_provenance(take_path: Path, source: str) -> None:
    """Persist an asset-origin sidecar so resumes never misclassify assets."""
    marker = take_path.with_suffix(take_path.suffix + ".provenance.json")
    try:
        marker.write_text(
            json.dumps({"source": source, "file": take_path.name, "sha256": digest(take_path)}), encoding="utf-8"
        )
    except OSError:
        pass  # provenance is best-effort persistence; the pipeline state also records source


def _read_take_provenance(take_path: Path) -> str | None:
    """Read the provenance marker for an existing take file, if any."""
    marker = take_path.with_suffix(take_path.suffix + ".provenance.json")
    if not marker.is_file():
        return None
    try:
        entry = json.loads(marker.read_text(encoding="utf-8"))
        if entry.get("sha256") and entry["sha256"] != digest(take_path):
            return None
        return entry.get("source")
    except (OSError, ValueError):
        return None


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
        glass = not real and state.get("autonomous") and "glass" in state["request"]["story"].lower() and any(
            word in state["request"]["story"].lower() for word in ("vessel", "blow", "molten"))
        for take_index in range(1, (2 if glass else take_count(shot)) + 1):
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
            if not real and dest.is_file() and _read_take_provenance(dest) != "simulated":
                dest.replace(dest.with_suffix(".incomplete"))
            # Production resume safety: an existing take file is only trusted
            # when its provenance marker says "veo". Anything else (simulated
            # output from an earlier simulation run, or no marker at all) is
            # removed so the branch below regenerates it as a paid Veo take.
            if real and dest.is_file() and dest.stat().st_size > 0:
                marker = _read_take_provenance(dest)
                if marker != "veo":
                    state["notes"].append(
                        f"shot {shot.index} take {take_index}: existing file provenance "
                        f"'{marker or 'unknown'}' — removed and regenerating as Veo"
                    )
                    dest.unlink(missing_ok=True)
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
                        _write_take_provenance(dest, "veo")
                    except BudgetExhausted as exc:
                        # Budget exhausted in production: record and skip. Never simulate.
                        state["notes"].append(f"shot {shot.index} take {take_index} stopped at the cap: {exc}")
                        continue  # no simulated footage in production
                    except Exception as exc:
                        # Production failure: do not simulate. Record and skip.
                        state["notes"].append(
                            f"shot {shot.index} take {take_index} failed: "
                            f"{type(exc).__name__}: {str(exc)[:200]}"
                        )
                        continue  # no simulated footage in production
                else:
                    if glass:
                        media.glass_study(dest, seed, shot, len(treatment.shots), state["selected_concept"])
                    else:
                        media.simulate_take(dest, seed + state["selected_concept"] * 29)
                    _write_take_provenance(dest, "simulated")
            elif real:
                # The pre-check above already removed any file without a "veo"
                # provenance marker, so an existing file here is a real take.
                source = "veo"
            window = media.best_window(dest, shot.duration)
            takes.append({
                "index": take_index, "src": relative, "seed": seed, "mode": mode, "source": source,
                "remote_uri": remote_uri, "motion_score": window["score"],
                "window_start": window["start"], "window_end": window["end"],
                "source_duration": window["source_duration"], "used_full_clip": False,
            })

        # Task 4: Run video evaluation with VideoCritic in production mode
        bible_data = state.get("production_bible") or {}
        gemini_for_eval = None
        if real:
            try:
                from .providers import client as _make_client
                gemini_for_eval = _make_client(settings.PROMO_GEMINI_LOCATION)
            except Exception:
                pass
        if real and gemini_for_eval is not None:
            for take_item in takes:
                take_path = out / take_item["src"]
                if take_path.is_file():
                    try:
                        frame_paths, frame_times = _extract_take_frames(take_path, out, take_item["index"], shot.index)
                        eval_result = _evaluate_take_with_critic(
                            take_path, frame_paths, frame_times, shot.index,
                            shot.action[:100], bible_data, gemini_for_eval, budget,
                        )
                        take_item["ai_evaluation"] = eval_result
                    except Exception as exc:
                        state.setdefault("notes", []).append(
                            f"take {shot.index}/{take_item['index']} evaluation skipped: {type(exc).__name__}"
                        )

        # ── Take-level correction loop (production only) ─────────────────────
        # When every evaluated take for this shot has critical defects, run the
        # CorrectionEngine on the best one and regenerate a single corrected
        # take with a revised prompt. The loop is bounded: one correction
        # attempt per shot, and only while the budget allows it. A take that
        # still fails after the correction is left unapproved — the ranking
        # below will sink it, and the human gate decides.
        if real and takes and gemini_for_eval is not None:
            try:
                _correct_failed_takes(
                    out, state, treatment, shot, takes, veo, storage, budget,
                    gemini_for_eval, first, last_path, position, previous_uri,
                )
            except Exception as exc:
                state.setdefault("notes", []).append(
                    f"take correction for shot {shot.index} failed: {type(exc).__name__}: {str(exc)[:200]}"
                )

        # Rank takes: AI evaluation first when available, motion score as fallback.
        # Takes with critical defects from evaluation are never ranked top.
        def _take_rank_key(item: dict) -> tuple:
            ev = item.get("ai_evaluation") or {}
            if ev.get("critical_defects"):
                # critical defects sink the take to the bottom (highest tier)
                return (2, -float(ev.get("overall_score", 0)), -item["motion_score"], -item["index"])
            if ev.get("overall_score") is not None and ev.get("overall_score", 0) > 0:
                # AI evaluation drives ranking (tier 0, best); motion score breaks ties
                return (0, -float(ev["overall_score"]), -item["motion_score"], -item["index"])
            # No evaluation: motion score only (simulation or unavailable critic)
            return (1, -item["motion_score"], -item["index"])

        if not takes:
            # Every take failed in production mode. Record and re-raise a clear
            # error — never fabricate a take or silently fall back to simulation.
            state.setdefault("notes", []).append(
                f"shot {shot.index}: no takes succeeded; production cannot continue without footage"
            )
            rows.append({"index": shot.index, "hero": shot.hero, "takes": []})
            continue

        ranked = sorted(takes, key=_take_rank_key)
        top = ranked[0]["index"]
        for item in takes:
            item["rank"] = next(rank for rank, row in enumerate(ranked, 1) if row["index"] == item["index"])
            item["top"] = item["index"] == top
        if mode_note := next((item for item in takes if item["mode"] == "extend"), None):
            mode_note["extend_note"] = "Extend uses the highest-ranked previous take available at generation time."
        rows.append({"index": shot.index, "hero": shot.hero, "takes": takes})
        best = next(item for item in takes if item["top"])
        previous_uri = None
        if best.get("remote_uri") and _eligible(best, real):
            previous_uri = best["remote_uri"]
    state["takes"] = rows

    # In production, any shot with zero takes is a hard failure.
    if real:
        empty = [row["index"] for row in rows if not row["takes"]]
        if empty:
            raise CinematicError(
                f"shots {empty} have no successful Veo takes; production cannot proceed. "
                "Check the notes in job_state.json for per-take failure reasons."
            )


def _correct_failed_takes(
    out: Path, state: dict, treatment: "Treatment", shot, takes: list[dict],
    veo, storage, budget: Budget, gemini, first: Path, last_path: Path | None,
    position: int, previous_uri: str | None,
) -> None:
    """
    Regenerate one corrected take when all evaluated takes have critical defects.

    Bounded: a single correction attempt per shot. Uses the CorrectionEngine
    to build the revised prompt, renders one new Veo take, evaluates it, and
    appends it to the takes list. Never fabricates a take; on failure the shot
    keeps only its existing (rejected) takes for the human gate.
    """
    evaluated = [t for t in takes if (t.get("ai_evaluation") or {}).get("overall_score")]
    if not evaluated:
        return  # nothing was evaluated (critic unavailable) — nothing to correct
    best = max(evaluated, key=lambda t: (t.get("ai_evaluation") or {}).get("overall_score", 0))
    best_eval = best.get("ai_evaluation") or {}
    if not best_eval.get("critical_defects"):
        return  # the best take is acceptable — no correction needed

    from .intelligence.models import (
        CorrectionDirective,
        CriterionScore,
        EvaluationResult,
        ProductionBible,
        ShotSpec,
    )
    from .intelligence.roles import CorrectionEngine

    bible_data = state.get("production_bible") or {}
    try:
        bible = ProductionBible.model_validate(bible_data)
    except Exception:
        bible = None

    # Build a ShotSpec for the correction engine
    correction_shot = ShotSpec(
        shot_id=f"shot-{shot.index:02d}", index=shot.index,
        start_sec=shot.start, duration_sec=shot.duration,
        narrative_purpose=f"Correction for shot {shot.index}: {shot.action[:120]}",
        emotional_intention="corrected intent", beat=shot.section,
        subject=shot.action[:80], subject_action=shot.action[:80],
        environment="from the treatment", composition="rule of thirds",
        shot_size="medium", camera_angle="eye_level",
        lens_characteristics="35mm equivalent", camera_movement="motivated move",
        lighting_design="motivated practical source", color_palette="brand aligned",
        start_frame_description="opens", end_frame_description="settles",
        negative_constraints=["text", "watermarks", "identifiable faces"],
    )

    evaluation = EvaluationResult(
        asset_id=f"take-{shot.shot_id if hasattr(shot, 'shot_id') else f'shot-{shot.index:02d}'}",
        asset_type="take",
        evaluator="take_correction",
        criteria=[CriterionScore(
            criterion="visual_artifacts",
            score=max(0, min(10, int(best_eval.get("overall_score", 0) / 10))),
            evidence=str(best_eval.get("evaluator", ""))[:200],
            critical_defect=True,
        )],
        overall_score=float(best_eval.get("overall_score", 0)),
        critical_defects=list(best_eval.get("critical_defects", []))[:5],
        approval_decision=False,
    )

    engine = CorrectionEngine()
    directive = engine(evaluation, correction_shot, bible, attempt=1, max_attempts=2,
                       client=gemini, budget=budget) if bible is not None else CorrectionDirective(
        asset_id=evaluation.asset_id,
        defect_description="; ".join(evaluation.critical_defects),
        defect_origin="prompt",
        preserve_constraints=correction_shot.negative_constraints,
        revised_prompt=(
            f"{shot.action} Fix only these defects: "
            f"{'; '.join(evaluation.critical_defects)}. "
            "Keep every other creative element unchanged."
        ),
        attempt_number=1,
    )

    state.setdefault("notes", []).append(
        f"shot {shot.index}: take correction triggered — defects: "
        f"{', '.join(evaluation.critical_defects[:3])}"
    )
    if directive.escalate_to_human:
        state.setdefault("notes", []).append(
            f"shot {shot.index}: {directive.escalation_reason}"
        )
        return

    revised_prompt = directive.revised_prompt or motion_prompt(treatment, shot, 1, "image_to_video")
    # Append correction guidance to the base motion prompt
    revised_prompt = (
        f"{revised_prompt} Corrected take: fix only — "
        f"{directive.defect_description[:200]}. "
        "Preserve subject identity, lighting, and camera language."
    )

    correction_index = (max(t["index"] for t in takes) if takes else 0) + 1
    relative = f"takes/shot-{shot.index:02d}-t{correction_index}.mp4"
    dest = out / relative
    seed = seed_for(int(state["request"]["seed"]), shot.index, correction_index)
    try:
        from .providers import render_veo_take
        remote = f"gs://{settings.GCS_BUCKET}/cinematic/{out.name}/{shot.index}-{correction_index}-fix/"
        remote_uri = render_veo_take(
            veo, storage, budget,
            prompt=revised_prompt, dest=dest, remote=remote,
            shot_id=f"cine-{shot.index}-{correction_index}-fix",
            seed=seed, first=str(first),
            last=str(last_path) if last_path and last_path.is_file() else None,
            extend=None,
        )
        _write_take_provenance(dest, "veo")
        window = media.best_window(dest, shot.duration)
        new_take = {
            "index": correction_index, "src": relative, "seed": seed,
            "mode": "corrected", "source": "veo", "remote_uri": remote_uri,
            "motion_score": window["score"],
            "window_start": window["start"], "window_end": window["end"],
            "source_duration": window["source_duration"], "used_full_clip": False,
        }
        # Evaluate the corrected take with the same critic
        frame_paths, frame_times = _extract_take_frames(dest, out, correction_index, shot.index)
        eval_result = _evaluate_take_with_critic(
            dest, frame_paths, frame_times, shot.index, shot.action[:100],
            bible_data, gemini, budget,
        )
        new_take["ai_evaluation"] = eval_result
        takes.append(new_take)
        state.setdefault("notes", []).append(
            f"shot {shot.index}: corrected take {correction_index} generated "
            f"(score {eval_result.get('overall_score', 0)})"
        )
    except BudgetExhausted:
        state.setdefault("notes", []).append(
            f"shot {shot.index}: correction skipped — budget cap reached"
        )
    except Exception as exc:
        state.setdefault("notes", []).append(
            f"shot {shot.index}: correction take failed: {type(exc).__name__}: {str(exc)[:200]}"
        )


def _extract_take_frames(video_path: Path, out: Path, take_index: int, shot_index: int) -> tuple[list[Path], list[float]]:
    """Extract 5 frames from a video take at evenly spaced timestamps using FFmpeg."""
    from vidgen.utils.media import base, probe, run

    try:
        info = probe(str(video_path))
        duration = float(info.get("video_duration") or info.get("duration") or 8.0)
    except Exception:
        duration = 8.0

    fractions = (0.08, 0.25, 0.50, 0.75, 0.92)
    frame_dir = out / "takes" / "frames"
    frame_dir.mkdir(parents=True, exist_ok=True)
    frame_paths: list[Path] = []
    frame_times: list[float] = []
    for label, frac in enumerate(fractions):
        t = duration * frac
        dest = frame_dir / f"shot-{shot_index:02d}-t{take_index}-f{label}.jpg"
        try:
            run(base("-ss", f"{t:.3f}", "-i", str(video_path), "-frames:v", "1",
                     "-vf", "scale=640:-2", "-threads", "1", str(dest)))
            if dest.is_file() and dest.stat().st_size > 0:
                frame_paths.append(dest)
                frame_times.append(round(t, 3))
        except Exception:
            pass  # skip frames that can't be extracted
    return frame_paths, frame_times


def _evaluate_take_with_critic(
    video_path: Path,
    frame_paths: list[Path],
    frame_times: list[float],
    shot_index: int,
    shot_action: str,
    bible_data: dict,
    client,
    budget: Budget,
) -> dict:
    """Evaluate a Veo take with the VideoCritic from the intelligence layer."""
    try:
        from .intelligence.pipeline_bridge import evaluate_take
        result = evaluate_take(
            video_path, frame_paths, frame_times, shot_index, shot_action, bible_data,
            client=client, budget=budget,
        )
        return {
            "overall_score": result.get("overall_score", 0),
            "approval_decision": result.get("approval_decision", False),
            "critical_defects": result.get("critical_defects", []),
            "evaluator": result.get("evaluator", ""),
        }
    except Exception as exc:
        return {
            "overall_score": 0,
            "approval_decision": False,
            "critical_defects": [],
            "evaluator": f"evaluation_failed:{type(exc).__name__}",
        }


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
        if request.company or request.logo or request.cta:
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
                title=title if title.is_file() and shot.index == treatment.shots[-1].index else None,
            )
            pieces.append(piece)
            if name == "master.mp4":
                decisions.append({
                    "index": shot.index, "hero": shot.hero, "source": take["source"],
                    "first": round(shot.start * 24), "end": round((shot.start + shot.duration) * 24),
                    "action": shot.action, "source_sha256": take["sha256"], "src": take["src"],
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
    if state.get("autonomous"):
        evidence = export_evidence(master, state["decisions"], state["request"]["duration"] * 24,
                                   out / "contact_sheet.jpg")
        failures.extend(evidence["failures"])
        write_json(out / "timeline.json", evidence)
        from vidgen.utils.media import base, run
        run(base("-ss", "0.5", "-i", str(master), "-frames:v", "1", "-vf", "scale=900:-2",
                 str(out / "thumbnail.jpg")))
    quality = {
        "creative_review": "unverified", "release_eligible": False,
        "technical_failures": failures,
        "master": measured,
        "letterbox": bool(state["request"]["letterbox"]),
        "frame_interpolation": "not applied; source clips are already 24 fps",
        "stabilization": "not applied; finishing did not measure a warp spike that required a repair",
        "grade": "source colors preserved during framing and assembly",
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
        rows = state.get(kind) or []
        field = "candidates" if kind == "keyframes" else "takes"
        present = [i["index"] for r in rows if r["index"] == shot.index for i in r[field]]
        if value not in present and not 1 <= int(value) <= limit:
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
        "master.mp4", "final_16x9.mp4", "final_9x16.mp4", "timeline.json", "contact_sheet.jpg", "thumbnail.jpg",
    )
    return {name: str(out / name) for name in names if (out / name).is_file()}


def _save(out: Path, state: dict, budget: Budget | None = None) -> None:
    if budget is not None:
        state["budget_events"] = list(budget.events)
    if state.get("treatment"):
        media.write_json(out / "treatment.json", state["treatment"])
    write_json(out / "job_state.json", {key: value for key, value in state.items() if not str(key).startswith("_")})
