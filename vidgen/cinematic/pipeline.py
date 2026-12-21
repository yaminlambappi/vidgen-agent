"""Three approval gates, then one finished film. Scores never count as a pick."""
from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from vidgen.config import settings
from vidgen.utils.evidence import digest, export_evidence, write_json
from vidgen.utils.retry import RateLimitExhausted

from . import board, media
from .audio_sources import AudioIntent, acquire_audio, reconcile_audio
from .budget import Budget, BudgetExhausted
from .direction import compile_shots, direct
from .intelligence.experience import Outcome, local_ledger
from .journal import Data, Journal, fingerprint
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
    first_sentence,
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


SCORE_PROMPT = Path(__file__).parent / "prompts/score-v1.txt"
SPEECH_VERSION = "speech-v1"


def _narration(request: CinematicRequest) -> str:
    line = first_sentence(request.story) + "."
    if len(line.split()) > max(3, int(request.duration * 2)):
        raise CinematicError("narration exceeds the available speech window")
    return line


def _estimate(request: CinematicRequest, shots: int) -> Data:
    length = len(_narration(request)) if request.voiceover else 0
    return plan_cost(shots, lyria=bool(settings.CINEMATIC_MUSIC_MODEL.strip()), speech_chars=length)


def generate(request: CinematicRequest | Data, out: Path, *, simulation: bool = False,
             live: bool = False, plan_only: bool = False, **options: Any) -> Data:
    out = Path(out)
    journal = Journal(out)
    if live and (simulation or plan_only):
        raise CinematicError("choose a single production mode")
    mode = "production" if live else "simulation"
    with journal.lease(mode):
        try:
            request = validate_request(request.model_dump() if isinstance(request, CinematicRequest) else request)
            if live:
                direction = direct(request)
                estimate = _estimate(request, len(allocate_shots(request.duration, bpm_for(request.tone), direction.pace)))
                write_json(out/"proposal.json",dict(direction=direction.model_dump(),estimate=estimate,
                                                    authorized=False,requested_budget=job_budget(request.budget_usd)))
            if live and not settings.is_production:
                raise CinematicError("live requires production flags and owner authorization")
            result = _produce(request, out, simulation=not live, plan_only=plan_only, **options)
            quality = result.get("quality_report")
            status = "planned" if plan_only else "paused"
            if quality:
                status = "FAILED" if quality["technical_failures"] else "REVIEW_DRAFT"
                if live and quality["unverified_gates"] and not quality["technical_failures"]:
                    status = "BLOCKED"
                if quality["release_eligible"] and live and not quality["technical_failures"] and not quality["unverified_gates"]:
                    status = "ACCEPTED"
            report = journal.finish(status, {"stage_result":result["status"], "paid_calls":result["paid_calls"],
                                             "technical_failures":(quality or {}).get("technical_failures", [])})
            result["production_status"] = report["status"]
            if report["status"] in ("FAILED","BLOCKED","CANCELLED"):
                result["files"] = {"production_report.json":str(out/"production_report.json")}
            return result
        except Exception as exc:
            blocked = isinstance(exc, (CinematicError, BudgetExhausted)) and not isinstance(exc,NoAcceptedTake)
            journal.finish("BLOCKED" if blocked else "FAILED", {"error":type(exc).__name__})
            raise


def _archive(out: Path, *folders: str) -> None:
    archive = out / "revisions" / uuid.uuid4().hex
    for name in (*folders, "master.mp4", "final_16x9.mp4", "final_9x16.mp4", "final_1x1.mp4",
                 "timeline.json", "edit.json", "captions.srt", "captions.vtt", "captioned.mp4", "quality_report.json", "qa_report.md", "contact_sheet.jpg", "thumbnail.jpg"):
        path = out / name
        if path.exists():
            archive.mkdir(parents=True, exist_ok=True)
            path.rename(archive / name)


def _produce(
    request: CinematicRequest | Data,
    out: Path,
    *,
    simulation: bool = False,
    autonomous: bool = False,
    plan_only: bool = False,
    stop_after: str | None = None,
    concept: int | None = None,
    keyframes: dict[int, int] | None = None,
    takes: dict[int, int] | None = None,
) -> Data:
    request = request if isinstance(request, CinematicRequest) else validate_request(request)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    real = bool(settings.is_production and not simulation)
    limit = job_budget(request.budget_usd)
    if stop_after not in (None, "concept", "keyframes", "takes"):
        raise CinematicError("unknown stop")
    if real:
        if not settings.OWNER_BUDGET_USD or not settings.OWNER_RUN_ID.strip():
            raise CinematicError("live cinematic run requires explicit owner authorization")
        limit = min(limit, job_budget(float(settings.OWNER_BUDGET_USD)), job_budget())
        from vidgen.model_registry import live_checks
        problems = live_checks(request.voiceover)
        if problems:
            raise CinematicError("live preflight blocked: " + ", ".join(problems))
    state = _load_state(out, request, limit)
    mode = "production" if real else "simulation"
    if state.get("mode", mode) != mode or (real and "mode" not in state and (out / "job_state.json").exists()):
        raise CinematicError("mode changed or unknown provenance. Use a fresh directory")
    state["mode"] = mode
    state["autonomous"] = autonomous
    choices = state.setdefault("selections", {})
    if real:
        state["estimate"] = _estimate(request, state["estimate"]["shots"])
    if real and not fits_budget(state["estimate"], limit):
        raise CinematicError("planned production exceeds the owner cap before any paid call")
    if real and state["estimate"]["image_calls"] > settings.CINEMATIC_MAX_IMAGE_CALLS:
        raise CinematicError("planned stills exceed the image call ceiling")
    if real and state["estimate"]["gemini_calls"] > settings.CINEMATIC_MAX_GEMINI_CALLS:
        raise CinematicError("planned reviews exceed the reasoning call ceiling")
    if real and state["estimate"]["veo_takes"] > int(settings.CINEMATIC_MAX_VEO_CLIPS):
        raise CinematicError(
            f"this cut needs {state['estimate']['veo_takes']} Veo takes, above CINEMATIC_MAX_VEO_CLIPS"
        )
    budget = _budget(real, limit, min(state["estimate"]["veo_takes"], settings.CINEMATIC_MAX_VEO_CLIPS))
    budget.check_active = Journal(out).active
    if real:
        from vidgen.providers.storage import CloudStorageProvider
        budget.bind_owner(CloudStorageProvider())
        if state.get("production_id"):
            reconcile_audio(out, state, budget)
            if state.get("soundtrack_intent"):
                _soundtrack_key(state, request, real)
        infrastructure = f"infrastructure/{fingerprint([request.locked(), str(out.resolve())])}"
        if not budget.operation(infrastructure):
            budget.reserve("infrastructure",infrastructure)
    else:
        budget.restore(state.get("budget_events") or [])
    if not state.get("concepts"):
        _fill_concepts(state, request, real, budget)
    _write_concepts(out, state, limit, budget)
    if (autonomous or plan_only) and concept is None:
        selected = min(state["concepts"], key=lambda item: item["rank"])
        concept = state.get("selected_concept") or selected["index"]
        choices.setdefault("concept", {"source": "automatic", "reason": "highest ranked feasible concept"})
    elif concept is not None:
        choices["concept"] = {"source": "explicit"}
    if concept is None or stop_after == "concept":
        _write_cost(out, state, budget, real)
        return _stop(out, state, real, budget, "awaiting_concept",
                     "Pick a concept. Passing --concept N is the approval. No concept was selected.")
    if not plan_only and not fits_budget(state["estimate"], limit) and (real or request.budget_usd is not None):
        raise CinematicError(
            f"planned worst case ${state['estimate']['worst_case_usd']:.2f} exceeds the ${limit:.2f} hard cap"
        )
    if state.get("selected_concept") != concept:
        choices.pop("keyframes", None)
        choices.pop("takes", None)
    _select_concept(out, state, int(concept))
    treatment = _ensure_treatment(state, budget if real else None)
    if not state.get("scenes"):
        compile_shots(state, request, treatment)
    dependencies = fingerprint([{k:v for k,v in state["production_bible"].items() if k != "version"}, state["treatment"], state["direction"],
                                state["image_model"], settings.PROMO_VEO_MODEL, digest(request.logo) if request.logo else None])
    if state.get("dependency_hash") != dependencies:
        if state.get("keyframes") or state.get("takes"):
            _archive(out, "keyframes", "takes", "finish")
            for field in ("keyframes","takes","take_picks","keyframe_picks"):
                state[field] = None
            state.pop("delivery",None)
            state["notes"].append("Invalidated dependent assets following creative revision")
        state["dependency_hash"] = dependencies
    (out / "treatment.md").write_text(treatment_markdown(treatment, _selected(state)), encoding="utf-8")
    _save(out, state, budget, "planned")
    if plan_only:
        _write_cost(out, state, budget, real)
        return _stop(out, state, real, budget, "planned", "Offline plan only. No generation authorized.")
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
    new_picks = _validate_picks(takes, state, "takes")
    if state.get("take_picks") and {int(k):v for k,v in state["take_picks"].items()} != new_picks:
        # Picture choices do not change the timed sound plan or its verified stems.
        _archive(out)
        state.pop("delivery",None)
    state["take_picks"] = new_picks
    _check_picks(out, state["takes"], "takes", state["take_picks"], real)
    _save(out, state, budget)
    delivery = state.get("delivery") or {}
    if delivery and "aac_checks" not in state["music"]:
        if real:
            raise CinematicError("legacy live mix needs reconciliation before re-rendering")
        _archive(out, "finish")
        state.pop("delivery")
        state["notes"].append("Archived the legacy simulation for encoded audio verification.")
        _save(out, state, budget, "audio_revision")
        delivery = {}
    if delivery and not _verified_files(out, delivery):
        _archive(out)
        state.pop("delivery")
        _save(out, state, budget, "delivery_invalidated")
        delivery = {}
    if not delivery:
        _finish(out, state, real, budget)
    files = {name: path for name, path in _files(out).items()
             if not name.endswith((".mp4", ".srt", ".vtt")) or name in state["delivery"]}
    return {
        "status": "measurements_ready",
        "mode": "production" if real else "simulation",
        "budget_usd": limit,
        "paid_calls": real,
        "files": files,
        "quality_report": json.loads((out / "quality_report.json").read_text(encoding="utf-8")),
        "message": "Measurements are in quality_report.json and qa_report.md. They do not say whether the film works.",
    }


def _eligible(item: Data, real: bool) -> bool:
    review = item.get("ai_evaluation") or {}
    if review.get("critical_defects") or review.get("approval_decision") is False:
        return False
    return not real or (review.get("approval_decision") is True and item.get("source") in ("veo", "generated") and "simulation" not in review.get("evaluator",""))


def _auto_picks(rows: list[Data], key: str, real: bool) -> dict[int, int]:
    picks = {}
    for row in rows:
        options = [item for item in row[key] if _eligible(item, real)]
        if not options:
            raise CinematicError(f"shot {row['index']} has no eligible {key}")
        picks[row["index"]] = min(options, key=lambda item: item.get("rank", 999))["index"]
    return picks


def _check_picks(out: Path, rows: list[Data], key: str, picks: dict[str | int, int], real: bool) -> None:
    for row in rows:
        number = row["index"]
        chosen = picks.get(str(number), picks.get(number))
        item = next((i for i in row[key] if i["index"] == chosen), None)
        if not item or not _eligible(item, real):
            raise CinematicError(f"shot {number} has a missing or rejected {key} selection")
        path = (out / item["src"]).resolve()
        if not path.is_relative_to(out.resolve()) or not path.is_file() or not item.get("sha256"):
            raise CinematicError("missing or untrusted asset")
        if real and key == "candidates" and item.get("source") != "generated":
            raise CinematicError("unverified keyframe provenance")
        if real and key == "takes" and (item["ai_evaluation"].get("asset_sha256") != item["sha256"]
                                         or _read_take_provenance(path) != "veo"):
            raise CinematicError(f"shot {number} has no production provenance")
        sha = digest(path)
        if item.get("sha256", sha) != sha:
            raise CinematicError(f"shot {number} changed after review")
        item["sha256"] = sha


def _budget(real: bool, limit: float, veo_takes: int) -> Budget:
    from vidgen.model_registry import CONFIG
    infrastructure_rate = Decimal(str(CONFIG.get("infrastructure_max_usd") or 0))
    infrastructure_calls = (
        max(1, int(Decimal(str(limit)) // infrastructure_rate))
        if infrastructure_rate > 0 else 1
    )
    return Budget(
        real, budget_usd=limit, max_veo_clips=veo_takes, veo_guard=int(settings.CINEMATIC_MAX_VEO_CLIPS),
        gemini_limit=int(settings.CINEMATIC_MAX_GEMINI_CALLS), image_limit=int(settings.CINEMATIC_MAX_IMAGE_CALLS),
        inclusive_cap=True,
        extra_providers={
            "infrastructure": (infrastructure_calls, str(infrastructure_rate)),
            "lyria": (2, settings.CINEMATIC_LYRIA_USD),
            "upscale": (4, settings.CINEMATIC_UPSCALE_USD),
        },
    )


def _load_state(out: Path, request: CinematicRequest, limit: float) -> Data:
    path = out / "job_state.json"
    locked = request.locked()
    record = Journal(out).load()
    if record or path.is_file():
        saved = record or json.loads(path.read_text(encoding="utf-8"))
        if saved.get("tenant", fingerprint("local")) != fingerprint(settings.TENANT_ID):
            raise CinematicError("production tenant differs")
        saved.setdefault("direction", direct(request).model_dump())
        if saved.get("request") == locked and float(saved.get("budget_usd", -1)) == float(limit):
            return saved
        raise CinematicError("saved inputs or budget differ. Use a new directory")
    direction = direct(request)
    count = len(allocate_shots(request.duration, bpm_for(request.tone), direction.pace))
    return {
        "version": 2,
        "tenant":fingerprint(settings.TENANT_ID),
        "requested_budget": request.budget_usd,
        "direction": direction.model_dump(),
        "request": locked,
        "budget_usd": limit,
        "estimate": _estimate(request, count),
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
        "image_model_note": "Configured candidate only. Live preflight is required.",
        "music": {"source": "not_started"},
        "upscale": {"applied": False, "reason": "not_started"},
        "production_bible": None,
        "notes": [],
    }


def _fill_concepts(state: Data, request: CinematicRequest, real: bool, budget: Budget) -> None:
    if real:
        state["research"] = _research(request, budget)
        from .providers import client
        gemini = client(settings.PROMO_GEMINI_LOCATION)
        state["concepts"] = [item.model_dump() for item in _plan_concepts(request, True, budget, gemini, state["research"])]
        state["concepts_source"] = "gemini"
        # Build production bible from research and concepts
        _build_production_bible(state, request)
        return
    state["concepts"] = [item.model_dump() for item in offline_concepts(request)]
    state["concepts_source"] = "offline"
    state["research"] = {"research_status": "skipped", "reason": "simulation does not call search", "url": request.url}
    # Build production bible offline
    _build_production_bible(state, request, budget=None, gemini=None)


def _build_production_bible(state: Data, request: CinematicRequest,
                              budget: Budget | None = None, gemini: Any = None) -> None:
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


def _plan_concepts(request: CinematicRequest, real: bool, budget: Budget, gemini: Any, research: Data) -> list[Concept]:
    if not real:
        return offline_concepts(request)
    from .providers import gemini_json

    facts = research.get("verified_facts") or []
    prompt = concept_prompt(request)
    if facts:
        prompt += "\nVerified facts you may use and must not go beyond:\n" + json.dumps(facts, ensure_ascii=False)
    else:
        prompt += "\nNo verified research facts are available. Use only the client's words."
    for attempt in range(2):
        try:
            result = gemini_json(gemini,budget,prompt,f"concepts/{fingerprint(prompt)}/{attempt}")
            return accept_model_concepts(result, request)
        except ValueError as exc:
            if attempt:
                raise CinematicError("concept response failed validation") from exc
            prompt += "\nRepair the JSON response using the exact required fields and devices."
    raise CinematicError("no concept response")


def _research(request: CinematicRequest, budget: Budget) -> Data:
    # TODO: Implement brand research when needed
    # Stub for now - ads.research was deleted with ads module
    return {
        "research_status": "skipped",
        "reason": "research_not_implemented",
        "verified_facts": [],
        "url": request.url or ""
    }


def _write_concepts(out: Path, state: Data, limit: float, budget: Budget) -> None:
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


def _select_concept(out: Path, state: Data, concept: int) -> None:
    indexes = {item["index"] for item in state["concepts"]}
    if concept not in indexes:
        raise CinematicError(f"concept must be one of {sorted(indexes)}")
    if state.get("selected_concept") != concept:
        state["selected_concept"] = concept
        state["treatment"] = None
        state["keyframes"] = None
        state["keyframe_picks"] = None
        state.pop("delivery",None)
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
        state.pop("scenes", None)
        _archive(out, "keyframes", "takes", "finish")


def _selected(state: Data) -> Concept:
    for concept in state["concepts"]:
        if concept["index"] == state["selected_concept"]:
            return Concept.model_validate(concept)
    raise CinematicError("selected concept is missing")


def _ensure_treatment(state: Data, budget: Budget | None = None) -> Treatment:
    if state.get("treatment"):
        return Treatment.model_validate(state["treatment"])
    request = CinematicRequest.model_validate(state["request"])
    concept = _selected(state)
    # Try intelligence-layer TreatmentWriter when production bible is available
    bible_data = state.get("production_bible")
    if bible_data and bible_data.get("brand_profile"):
        try:
            from .intelligence.pipeline_bridge import build_intelligent_treatment
            from .providers import client
            treatment = build_intelligent_treatment(state, request, concept, budget=budget,
                client=client(settings.PROMO_GEMINI_LOCATION) if budget else None)
            if isinstance(treatment, Treatment):
                state["treatment"] = treatment.model_dump()
                state.setdefault("notes", []).append("TreatmentWriter: used intelligence layer treatment")
                return treatment
        except Exception as exc:
            if budget:
                raise
            state.setdefault("notes", []).append(
                f"TreatmentWriter fallback: {type(exc).__name__}"
            )
    if budget:
        raise CinematicError("no validated treatment")
    # Legacy fallback
    treatment = build_treatment(request, concept)
    state["treatment"] = treatment.model_dump()
    return treatment


_LAST_IMAGE_CALL_TIME = 0.0

def _paid_keyframe(gemini: Any, budget: Budget, model: str, prompt: str, dest: Path, operation: str,
                   sleep_fn: Callable[[float], None] = time.sleep) -> None:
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


def _ensure_keyframes(out: Path, state: Data, real: bool, budget: Budget) -> None:
    from .intelligence.pipeline_bridge import evaluate_keyframe
    from .providers import client
    treatment = Treatment.model_validate(state["treatment"])
    model = state["image_model"]
    gemini = client(settings.PROMO_GEMINI_LOCATION) if real else None
    bible = state["production_bible"]
    (out / "keyframes").mkdir(parents=True, exist_ok=True)
    rows = state["keyframes"] or []
    state["keyframes"] = rows
    for pos, shot in enumerate(treatment.shots):
        Journal(out).active()
        if pos < len(rows):
            row = rows[pos]
            if row["index"] != shot.index:
                raise CinematicError("keyframe checkpoint order changed")
            if row.get("complete"):
                continue
        else:
            row = dict(index=shot.index,role=shot.role,hero=shot.hero,candidates=[],complete=False,
                       rank_method="eligible review then contrast" if real else "measured contrast")
            rows.append(row)
        measured = row["candidates"]
        # One extra, evidence-driven still only if all regular candidates failed.
        for index in range(len(measured)+1, CANDIDATES_PER_SHOT + 2):
            correction = index > CANDIDATES_PER_SHOT
            if correction and (not real or any(_eligible(c,real) for c in measured)):
                break
            prompt = image_prompt(treatment, shot, min(index,CANDIDATES_PER_SHOT))
            if correction:
                rejected = max(measured, key=lambda c:c["ai_evaluation"]["overall_score"])
                review = rejected["ai_evaluation"]
                issues = review.get("recommended_actions") or review.get("critical_defects")
                if not issues:
                    break
                prompt += "\n" + (Path(__file__).parent / "prompts/correction-v1.txt").read_text().format(
                    defect=json.dumps(issues),strategy="Simplify the composition to one clear silhouette.")
            relative = f"keyframes/shot-{shot.index:02d}-c{index}.jpg"
            dest = out / relative
            key = fingerprint([state["dependency_hash"],shot.index,index,prompt,model])
            operation = f"keyframe/{key}"
            if real:
                prior = budget.operation(operation)
                if prior:
                    if (prior["status"] != "completed" or not dest.is_file()
                            or prior.get("sha256") != digest(dest)):
                        raise CinematicError("keyframe must be reconciled before reuse")
                else:
                    if dest.exists():
                        raise CinematicError("unverified keyframe present before provider submission")
                    _paid_keyframe(gemini,budget,model,prompt,dest,operation)
                    budget.checkpoint(operation,status="completed",sha256=digest(dest),model=model)
            else:
                media.paint_still(dest,shot.index,index,(shot.focal_x,shot.focal_y))
            item: Data = dict(index=index,src=relative,sha256=digest(dest),strategy_hash=key,
                        source="generated" if real else "simulation", **media.measure_still(dest))
            if real:
                result = evaluate_keyframe(dest, shot.index, shot.action, bible,
                                            attempt=index,client=gemini,budget=budget)
                item["ai_evaluation"] = result
                if result.get("evaluator") != "image_critic/gemini":
                    raise CinematicError("keyframe inspection unavailable")
                if result["confidence"] == "low" or any(c["score"] < state["direction"]["threshold"]
                                                         for c in result["criteria"]):
                    result["approval_decision"] = False
            measured.append(item)
            if real:
                _save(out,state,budget,f"still/{shot.index}/{index}")
        media.rank_stills(measured)
        if real:
            ranking = sorted(measured,key=lambda c:(not _eligible(c,True),-c["ai_evaluation"]["overall_score"],c["rank"]))
            for rank,candidate in enumerate(ranking,1):
                candidate.update(rank=rank,top=rank==1 and _eligible(candidate,True))
        row["complete"] = True
        _save(out,state,budget,f"keyframes/{shot.index}")


def _write_take_provenance(take_path: Path, source: str) -> None:
    """Persist an asset-origin sidecar so resumes never misclassify assets."""
    marker = take_path.with_suffix(take_path.suffix + ".provenance.json")
    write_json(marker, {"source":source, "file":take_path.name, "sha256":digest(take_path)})


def _read_take_provenance(take_path: Path) -> str | None:
    """Read the provenance marker for an existing take file, if any."""
    marker = take_path.with_suffix(take_path.suffix + ".provenance.json")
    if not marker.is_file():
        return None
    try:
        entry = json.loads(marker.read_text(encoding="utf-8"))
        if entry.get("sha256") != digest(take_path) or entry.get("file") != take_path.name:
            return None
        source = entry.get("source")
        return source if isinstance(source, str) else None
    except (OSError, ValueError):
        return None


class NoAcceptedTake(CinematicError):
    """The shot remains unmet. Failed material cannot enter the edit."""

    def __init__(self, shot: int, attempts: int):
        self.shot = shot
        self.attempts = attempts
        super().__init__(f"shot {shot} has no accepted take after {attempts} attempts")


def _ensure_takes(out: Path, state: Data, real: bool, budget: Budget) -> None:
    from vidgen.utils.media import IntegrityError

    from .intelligence.review import inspect_video
    from .providers import client, render_veo_take
    treatment = Treatment.model_validate(state["treatment"])
    picks = {int(k): int(v) for k, v in state["keyframe_picks"].items()}
    (out / "takes").mkdir(parents=True, exist_ok=True)
    veo = storage = critic = None
    if real:
        from vidgen.providers.storage import CloudStorageProvider
        from vidgen.providers.video import VeoVideoGenerator
        veo = VeoVideoGenerator()
        veo.model = settings.PROMO_VEO_MODEL
        storage = CloudStorageProvider()
        critic = client(settings.PROMO_GEMINI_LOCATION)
    previous_uri = None
    ledger = local_ledger(out, real)
    rows = state["takes"] or []
    state["takes"] = rows
    story = state["request"]["story"].lower()
    glass = not real and state.get("autonomous") and "glass" in story and any(
        word in story for word in ("vessel", "blow", "molten"))
    journal = Journal(out)
    for position, shot in enumerate(treatment.shots):
        journal.active()
        if position < len(rows):
            row = rows[position]
            if row["index"] != shot.index:
                raise CinematicError("take checkpoint order changed")
            if row.get("complete"):
                best = next((t for t in row["takes"] if t["top"] and _eligible(t, real)), None)
                if best is None:
                    raise NoAcceptedTake(shot.index, len(row["attempts"]))
                previous_uri = best.get("remote_uri")
                continue
        else:
            row = {"index": shot.index, "hero": shot.hero, "takes": [], "attempts": [], "complete": False}
            rows.append(row)
        if "attempts" not in row:
            raise CinematicError("legacy take lacks review history, use a fresh directory")
        takes, attempts = row["takes"], row["attempts"]
        first = out / f"keyframes/shot-{shot.index:02d}-c{picks[shot.index]}.jpg"
        nxt = treatment.shots[position+1] if position+1 < len(treatment.shots) else None
        last = out / f"keyframes/shot-{nxt.index:02d}-c{picks[nxt.index]}.jpg" if nxt else None
        target = (2 if glass else take_count(shot)) if not real else (2 if shot.hero else 1)
        deadline = time.monotonic() + settings.VEO_TIMEOUT_SECONDS
        alternatives = [out / c["src"] for c in state["keyframes"][position]["candidates"]
                        if c["index"] != picks[shot.index] and _eligible(c, real)]
        while len(attempts) < max(target, 5) and time.monotonic() < deadline:
            journal.active()
            accepted = [t for t in takes if _eligible(t, real)]
            if accepted and len(attempts) >= target:
                break
            index = len(attempts) + 1
            repair = bool(attempts and not accepted)
            mode = generation_mode(shot,index,has_next=last is not None,has_previous=bool(previous_uri))
            if real and mode != "image_to_video":
                rate, samples = ledger.estimate(state["direction"]["genre"], settings.PROMO_VEO_MODEL,
                                                "critic-v1.txt", mode)
                if samples >= 10 and rate < .5:
                    state["notes"].append(f"shot {shot.index} changed {mode} after {samples} weighted poor outcomes")
                    mode = "image_to_video"
            reference = first
            strategy = "candidate"
            prompt = motion_prompt(treatment, shot, index, mode)
            if repair:
                rung = min(len(attempts), 4)
                strategy, instruction = [
                    ("rewrite", "Make one action legible through clear anticipation and follow-through."),
                    ("reference", "Anchor the motion to the supplied alternate composition."),
                    ("reframe", "Lock the camera and widen the frame to keep the entire action visible."),
                    ("redesign", "Stage the same beat as a single unbroken insert of its essential action."),
                ][rung-1]
                if strategy == "reference":
                    if not alternatives:
                        break
                    reference = alternatives[0]
                    candidate = next(c for c in state["keyframes"][position]["candidates"] if out / c["src"] == reference)
                    if digest(reference) != candidate["sha256"]:
                        raise CinematicError("alternate reference changed")
                mode = "image_to_video"
                guidance = (Path(__file__).parent / "prompts/correction-v1.txt").read_text()
                prompt = motion_prompt(treatment,shot,1,mode) + "\n" + guidance.format(
                    defect=attempts[-1]["reason"][:500], strategy=instruction)
            seed = seed_for(int(state["request"]["seed"]),shot.index,index)
            refs = [reference] + ([last] if mode == "first_last" and last else [])
            key = fingerprint([state["dependency_hash"],prompt,mode,[digest(p) for p in refs],previous_uri])
            if sum(a["strategy_hash"] == key for a in attempts) >= 2:
                break
            relative = f"takes/shot-{shot.index:02d}-t{index}.mp4"
            dest = out / relative
            remote_uri = None
            source = "veo" if real else "simulation"
            attempt = dict(index=index, generation_mode=mode, strategy=strategy, strategy_hash=key, seed=seed,
                           source=source, src=relative, reference_hashes=[digest(p) for p in refs],
                           model=settings.PROMO_VEO_MODEL if real else "local-simulation")
            if real:
                if veo is None or storage is None:
                    raise CinematicError("live video clients unavailable")
                remote_uri = render_veo_take(
                    veo, storage, budget, prompt=prompt, dest=dest,
                    remote=f"gs://{settings.GCS_BUCKET}/cinematic/{state['production_id']}/{shot.index}-{index}/",
                    shot_id=f"cine-{shot.index}-{index}", seed=seed,
                    first=str(reference), last=str(last) if mode == "first_last" else None,
                    extend=previous_uri if mode == "extend" else None)
                _write_take_provenance(dest, "veo")
            elif not dest.exists() or _read_take_provenance(dest) != "simulated":
                if dest.exists():
                    dest.rename(dest.with_suffix(f".{uuid.uuid4().hex}.incomplete"))
                if glass:
                    media.glass_study(dest, seed, shot, len(treatment.shots), state["selected_concept"])
                else:
                    media.simulate_take(dest, seed + state["selected_concept"] * 29)
                _write_take_provenance(dest, "simulated")
            attempt["sha256"] = digest(dest)
            try:
                window = media.best_window(dest, shot.duration)
            except (CinematicError, IntegrityError) as exc:
                attempt.update(reason=str(exc), eligible=False)
            else:
                item: Data = dict(**attempt, mode=mode, remote_uri=remote_uri, motion_score=window["score"],
                            window_start=window["start"], window_end=window["end"],
                            source_duration=window["source_duration"], used_full_clip=False)
                if real:
                    context = {"brief":state["request"]["story"], "intent":shot.model_dump(),
                               "subjects":state["production_bible"]["subjects"],
                               "style":state["production_bible"]["visual_identity"],
                               "neighbors":[s.action for s in treatment.shots[max(0,position-1):position+2]]}
                    item["ai_evaluation"] = inspect_video(dest,context,refs,critic,budget,
                        hero=shot.hero,threshold=state["direction"]["threshold"])
                review = item.get("ai_evaluation", {})
                attempt.update(eligible=_eligible(item,real), reason=" ".join(review.get("directives", [])))
                takes.append(item)
            attempts.append(attempt)
            _save(out,state,budget,f"shot/{shot.index}/attempt/{index}")
        takes.sort(key=lambda t: (not _eligible(t,real),-t.get("ai_evaluation",{}).get("overall_score",0),
                                 -t["motion_score"],t["index"]))
        for rank, item in enumerate(takes,1):
            item.update(rank=rank,top=rank == 1 and _eligible(item,real))
        row["complete"] = True
        ledger.save([Outcome(production=state["production_id"],shot=shot.index,attempt=a["index"],
                             genre=state["direction"]["genre"],model=a["model"], rubric="critic-v1.txt",
                             mode=a.get("generation_mode","image_to_video"),
                             approved=a["eligible"],evidence="unverified" if real else "simulation",
                             observed=time.time()) for a in attempts])
        _save(out,state,budget,f"shot/{shot.index}/review")
        if not takes or not takes[0]["top"]:
            raise NoAcceptedTake(shot.index,len(attempts))
        previous_uri = takes[0]["remote_uri"]


def _verified_files(root: Path, hashes: dict[str, str]) -> bool:
    for name, expected in hashes.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file() or digest(path) != expected:
            return False
    return bool(hashes)


def _soundtrack_key(state: Data, request: CinematicRequest, real: bool) -> str:
    score = settings.CINEMATIC_MUSIC_MODEL.strip() if real else ""
    key = fingerprint([state["production_id"], state["dependency_hash"], request.locked(), real,
                       [settings.GOOGLE_CLOUD_PROJECT, settings.GOOGLE_CLOUD_LOCATION,
                        score, SCORE_PROMPT.name, digest(SCORE_PROMPT)] if score else None,
                       [settings.GOOGLE_CLOUD_PROJECT, settings.TTS_LANGUAGE, settings.TTS_VOICE,
                        SPEECH_VERSION] if real and request.voiceover else None])
    prior = state.get("soundtrack_intent")
    if (real and prior and prior["dependency_hash"] == state["dependency_hash"]
            and prior["key"] != key):
        raise CinematicError("soundtrack settings changed, reconciliation required before new work")
    return key


def _soundtrack(out: Path, state: Data, real: bool, budget: Budget,
                treatment: Treatment, request: CinematicRequest) -> Path:
    work = out / "finish"
    saved = state["music"]
    if real:
        reconcile_audio(out, state, budget)
    key = _soundtrack_key(state, request, real)
    if saved.get("mix_key") == key:
        files = saved["mix_files"]
        expected = {"mix.m4a", *saved["stems"]}
        if set(files) == expected and _verified_files(work, files):
            if request.voiceover:
                media.captions(out, state["voice"]["line"], saved["voice_window"])
            return work / "mix.m4a"
        if real:
            raise CinematicError("saved soundtrack missing or changed, reconcile before reuse")
    Journal(out).active()
    if real:
        state["soundtrack_intent"] = {"key": key, "dependency_hash": state["dependency_hash"]}
        _save(out, state, budget, "soundtrack_intent")
    score_path, music_note = _music(work, state, real, budget, treatment)
    voice_path = _voice(work, state, real, budget, request) if request.voiceover else None
    seconds = float(request.duration)
    mix, sound_log = media.build_soundtrack(treatment.sound_plan, request.tone + " " + state["direction"]["sound"],
        seconds, work, score_path, voice_path, stems=request.stems, cuts=media.whoosh_cuts(treatment))
    soundtrack, checks = media.encode_soundtrack(mix, seconds)
    sound_log["aac_checks"] = [check.model_dump() for check in checks]
    sound_log["mix_key"] = key
    sound_log["mix_files"] = {name: digest(work / name) for name in [soundtrack.name, *sound_log["stems"]]}
    if voice_path:
        media.captions(out, state["voice"]["line"], sound_log["voice_window"])
    sound_log["whooshes_at_sec"] = media.whoosh_cuts(treatment)
    sound_log.update(music_note)
    state["music"] = sound_log
    _save(out, state, budget, "soundtrack")
    return soundtrack


def _finish(out: Path, state: Data, real: bool, budget: Budget) -> None:
    treatment = Treatment.model_validate(state["treatment"])
    request = CinematicRequest.model_validate(state["request"])
    picks = {int(key): int(value) for key, value in state["take_picks"].items()}
    work = out / "finish"
    work.mkdir(parents=True, exist_ok=True)
    seconds = float(request.duration)
    try:
        soundtrack = _soundtrack(out, state, real, budget, treatment, request)
    except (CinematicError, BudgetExhausted):
        _write_cost(out, state, budget, real)
        raise
    state["upscale"] = _upscale_note(real)
    outputs = {
        "master.mp4": ((1920, 1080), request.letterbox, 1.0),
        "final_16x9.mp4": ((1920, 1080), False, 1.12),
        "final_9x16.mp4": ((1080, 1920), False, 1.0),
    }
    if request.square:
        outputs["final_1x1.mp4"] = ((1080,1080), False, 1.0)
    from .intelligence.models import EditDecision, EditDecisionList
    edits = []
    cursor = 0
    for shot in treatment.shots:
        take = _chosen_take(state, shot.index, picks[shot.index])
        if (round(shot.start * 24) != cursor or take["window_end"] > take["source_duration"]
            or abs(take["window_end"] - take["window_start"] - shot.duration) > .002):
            raise CinematicError("invalid edit bounds")
        cursor = round((shot.start+shot.duration)*24)
        edits.append(EditDecision(shot_index=shot.index, asset_id=take["sha256"], clip_in_sec=take["window_start"],
            clip_out_sec=take["window_end"], timeline_in_sec=shot.start, timeline_out_sec=cursor/24,
            motivation=shot.intent or shot.role))
    timeline = EditDecisionList(decisions=edits, target_duration_sec=seconds, pacing_notes=state["direction"]["reason"])
    if cursor != seconds * 24:
        raise CinematicError("invalid edit duration")
    write_json(out/"edit.json", timeline.model_dump())
    decisions = []
    for name, (canvas, letterbox, zoom) in outputs.items():
        title = work / f"title-{name}.png"
        if request.company or request.logo or request.cta:
            media.render_title_card(request, canvas, title)
        pieces = []
        piece_dir = work / name.replace(".mp4", "")
        for shot, edit in zip(treatment.shots, timeline.decisions, strict=True):
            Journal(out).active()
            if not real and state.get("autonomous") and "glass" in request.story.lower():
                shot = shot.model_copy(update={"focal_x":.5, "focal_y":.5})
            take = _chosen_take(state, shot.index, picks[shot.index])
            piece = piece_dir / f"shot-{shot.index:02d}.mp4"
            media.render_piece(
                out / take["src"], piece, shot,
                {"start": edit.clip_in_sec, "end": edit.clip_out_sec},
                canvas=canvas, focal_zoom=zoom, letterbox=letterbox,
                title=title if title.is_file() and shot.index == treatment.shots[-1].index else None,
            )
            pieces.append(piece)
            if name == "master.mp4":
                decisions.append({
                    "index": shot.index, "hero": shot.hero, "source": take["source"],
                    "asset_id": take["sha256"], "scene":shot.scene, "track":"picture", "transition":"cut",
                    "first": round(shot.start * 24), "end": round((shot.start + shot.duration) * 24),
                    "action": shot.action, "source_sha256": take["sha256"], "src": take["src"],
                    "selected_take": take["index"], "selected_rank": take["rank"],
                    "agent_top_take": next(item["index"] for item in _shot_takes(state, shot.index) if item["top"]),
                    "window_start": take["window_start"], "window_end": take["window_end"],
                    "source_duration": take["source_duration"], "used_full_clip": False,
                    "continuity": shot.continuity, "speed_ramp": shot.speed_ramp,
                    "focal": [shot.focal_x, shot.focal_y], "motion_score": take["motion_score"],
                })
        media.assemble(pieces, soundtrack, out / name, seconds)
    if request.burn_captions:
        media.burn_captions(out)
    state["decisions"] = decisions
    _write_measurements(out, state, real, budget)
    artifacts = [*outputs, "quality_report.json", "timeline.json", "edit.json"]
    if request.voiceover:
        artifacts.extend(["captions.srt", "captions.vtt"])
    if request.burn_captions:
        artifacts.append("captioned.mp4")
    state["delivery"] = {name: digest(out / name) for name in artifacts}
    for name in state["music"]["stems"]:
        state["delivery"][f"finish/{name}"] = digest(work/name)
    _write_cost(out, state, budget, real)
    _save(out, state, budget, "final_review")


def _music(work: Path, state: Data, real: bool, budget: Budget, treatment: Treatment) -> tuple[Path | None, Data]:
    note = {"music_generator": None, "music_fallback": "bundled CC0 library"}
    if not real:
        note["music_fallback"] = "simulation uses the bundled CC0 library; a music model is not called"
        return None, note
    if not settings.CINEMATIC_MUSIC_MODEL:
        return None, note
    from vidgen.model_registry import audio_issue

    from .providers import generate_score

    if issue := audio_issue("audio_music"):
        if state.get("audio_sources", {}).get("lyria"):
            raise CinematicError(f"{issue}. Reconcile the existing score before changing strategy.")
        note["music_fallback"] = f"{issue}. Using the bundled CC0 library."
        return None, note
    prompt = SCORE_PROMPT.read_text().format(plan=treatment.sound_plan.model_dump_json())
    intent = AudioIntent(
        provider="lyria", model=settings.CINEMATIC_MUSIC_MODEL.strip(),
        project=settings.GOOGLE_CLOUD_PROJECT, region=settings.GOOGLE_CLOUD_LOCATION,
        version=SCORE_PROMPT.name, input_hash=fingerprint(prompt), units=1,
    )
    path = acquire_audio(work.parent, state, budget, intent,
                         lambda: generate_score(intent.model, intent.region, prompt))
    return path, {"music_generator": intent.model, "music_fallback": None}


def _voice(work: Path, state: Data, real: bool, budget: Budget, request: CinematicRequest) -> Path:
    from vidgen.utils.audio import local_line

    line = _narration(request)
    if real:
        from vidgen.model_registry import audio_issue

        from .providers import generate_voice

        if issue := audio_issue("speech"):
            raise CinematicError(issue)
        voice, language = settings.TTS_VOICE, settings.TTS_LANGUAGE
        intent = AudioIntent(
            provider="tts", model=voice, region="global", project=settings.GOOGLE_CLOUD_PROJECT,
            version=SPEECH_VERSION, input_hash=fingerprint([line, language, "LINEAR16", 48000]),
            units=len(line),
        )
        dest = acquire_audio(work.parent, state, budget, intent,
                             lambda: generate_voice(voice, language, line))
        state["voice"] = {"source": voice, "language": language, "line": line}
        return dest
    dest = work / "voice.wav"
    local_line(line, dest, "en-US", profile_id=1)
    state["voice"] = {"source": "local_espeak", "style": settings.PROMO_STYLE_DIRECTION, "line": line}
    return dest


def _upscale_note(real: bool) -> Data:
    if not real or not settings.CINEMATIC_UPSCALE_MODEL:
        return {"applied": False, "reason": "upscale not requested"}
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


def _write_measurements(out: Path, state: Data, real: bool, budget: Budget) -> None:
    master = out / "master.mp4"
    measured = media.measure_master(master)
    opening = media.span_measurement(master, 0, 3, out / "finish" / "span-open.mp4")
    closing_start = max(0.0, measured["duration_sec"] - 3)
    closing = media.span_measurement(master, closing_start, 3, out / "finish" / "span-close.mp4")
    from vidgen.utils.media import probe, temporal_faults
    failures = temporal_faults(master)
    if abs(measured["duration_sec"] - state["request"]["duration"]) > 0.25:
        failures.append(f"duration {measured['duration_sec']}s is outside 0.25s of {state['request']['duration']}s")
    failures.extend(media.AudioLevels.model_validate(measured).failures())
    for row in state["decisions"]:
        length = round(row["window_end"] - row["window_start"], 3)
        if length < 1.5 - 0.05 or length > 4.0 + 0.05:
            failures.append(f"shot {row['index']} window {length}s is outside 1.5-4s")
        if row["source_duration"] - length < 0.5:
            failures.append(f"shot {row['index']} window is the full clip")
    if measured["channels"] != 2 or (measured["width"], measured["height"]) != (1920,1080):
        failures.append("expected stereo 1080p master")
    if state["decisions"]:
        evidence = export_evidence(master, state["decisions"], state["request"]["duration"] * 24,
                                   out / "contact_sheet.jpg")
        failures.extend(evidence["failures"])
        evidence.update(audio=state["music"], render=dict(fps=24,letterbox=state["request"]["letterbox"]),
                        tracks=["picture","ambience","music","effects"] + (["voice"] if state.get("voice") else []))
        write_json(out / "timeline.json", evidence)
        from vidgen.utils.media import base, run
        run(base("-ss", "0.5", "-i", str(master), "-frames:v", "1", "-vf", "scale=900:-2",
                 str(out / "thumbnail.jpg")))
    quality = {
        "creative_review": "unverified",
        "release_eligible": False,
        "technical_failures": failures,
        "master": measured,
        "aac_checks": state["music"]["aac_checks"],
        "letterbox": bool(state["request"]["letterbox"]),
        "frame_interpolation": "not applied; source clips are already 24 fps",
        "stabilization": "not applied, warp remains unverified",
        "grade": "source colors preserved during framing and assembly",
        "upscale": state["upscale"],
        "shots": state["decisions"],
        "provenance": "provider originals retained, metadata survival unverified" if real else "simulation",
        "notes": state["notes"],
        "opening_3s": opening,
        "closing_3s": closing,
        "statement": "These are measurements. They do not say whether the film works.",
        "limitations": ["critic calibration pending human-labeled clips"],
    }
    unverified: list[str] = []
    variants = {}
    for name, expected in {"final_16x9.mp4": (1920, 1080), "final_9x16.mp4": (1080, 1920),
                           "final_1x1.mp4": (1080, 1080), "captioned.mp4": (1920, 1080)}.items():
        if name == "final_1x1.mp4" and not state["request"].get("square"):
            continue
        if name == "captioned.mp4" and not state["request"].get("burn_captions"):
            continue
        path = out / name
        info = probe(str(path))
        failures.extend(f"{name} {problem}" for problem in temporal_faults(path))
        if ((info["width"], info["height"]) != expected or info["channels"] != 2
            or info["fps"] != 24 or abs(info["video_duration"] - state["request"]["duration"]) > .1
            or abs(info["audio_duration"] - info["video_duration"]) > .1):
            failures.append(f"{name} stream mismatch")
        levels = media.measure_audio(path)
        failures.extend(f"{name} {problem}" for problem in levels.failures())
        variants[name] = dict(**info, **levels.model_dump(), sha256=digest(path))
    quality["variants"] = variants
    if real and not failures:
        from .intelligence.review import review_cut
        from .providers import client
        reviews = review_cut(master, state, client(settings.PROMO_GEMINI_LOCATION), budget)
        quality["reviews"] = reviews
        if reviews and all(r["approval_decision"] for r in reviews):
            quality["creative_review"] = "observed"
        else:
            failures.append("final review rejected or incomplete")
            quality["creative_review"] = "rejected"
            unverified.append("essential brief fulfillment")
    else:
        unverified.append("multimodal final review")
        if not real:
            unverified.append("essential brief fulfillment")
    if real and any(row.get("source") == "simulation" for row in state["decisions"]):
        failures.append("live production cannot accept simulated footage")
    quality["technical_failures"] = failures
    quality["unverified_gates"] = unverified
    quality["release_eligible"] = bool(
        real and not failures and quality["creative_review"] == "observed" and not unverified
    )
    media.write_json(out / "quality_report.json", quality)
    (out / "qa_report.md").write_text(_qa(state, quality, real), encoding="utf-8")


def _qa(state: Data, quality: Data, real: bool) -> str:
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


def _set_picks(out: Path, state: Data, field: str, picks: dict[int, int], downstream: str) -> None:
    previous = state.get(field)
    normalized = {str(key): value for key, value in picks.items()}
    if previous is not None and {int(key): int(value) for key, value in previous.items()} != picks:
        state.pop("delivery",None)
        state["takes"] = None
        state["take_picks"] = None
        _archive(out, downstream)
    state[field] = normalized


def _validate_picks(picks: dict[int, int], state: Data, kind: str) -> dict[int, int]:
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


def _chosen_take(state: Data, shot_index: int, take_index: int) -> Data:
    for item in _shot_takes(state, shot_index):
        if int(item["index"]) == int(take_index):
            return item
    raise CinematicError(f"shot {shot_index} has no take {take_index}")


def _shot_takes(state: Data, shot_index: int) -> list[Data]:
    for shot in state["takes"]:
        if int(shot["index"]) == int(shot_index):
            takes: list[Data] = shot["takes"]
            return takes
    raise CinematicError(f"shot {shot_index} was not generated")


def _write_cost(out: Path, state: Data, budget: Budget, real: bool) -> None:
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


def _stop(out: Path, state: Data, real: bool, budget: Budget, status: str, message: str) -> Data:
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


def _files(out: Path) -> dict[str, str]:
    names = (
        "concepts.json", "concepts.md", "review_board.html", "cost_report.json",
        "treatment.json", "treatment.md", "quality_report.json", "qa_report.md",
        "edit.json", "captions.srt", "captions.vtt", "captioned.mp4", "final_1x1.mp4",
        "master.mp4", "final_16x9.mp4", "final_9x16.mp4", "timeline.json", "contact_sheet.jpg", "thumbnail.jpg",
    )
    return {name: str(out / name) for name in names if (out / name).is_file()}


def _save(out: Path, state: Data, budget: Budget | None = None, stage: str = "checkpoint") -> None:
    if budget is not None:
        state["budget_events"] = list(budget.events)
    if state.get("treatment"):
        media.write_json(out / "treatment.json", state["treatment"])
    Journal(out).checkpoint(state, stage)
