"""
Bridge module connecting the intelligence layer to the existing cinematic pipeline.

This module provides drop-in helper functions that the cinematic pipeline can call
to get brief-aware concepts, production bibles, and multimodal evaluations without
requiring a full pipeline rewrite.

Design principles:
- Functions degrade gracefully to offline fallbacks on any exception.
- No paid calls are made unless budget.enabled is True.
- Existing pipeline state (job_state.json) is preserved and extended.
- All intelligence outputs are serializable to/from JSON.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def _concept_from_data(concept_data: dict, cta_line: str) -> "object | None":
    """
    Build a CinematicConcept from either a CinematicConcept-shaped dict or a
    legacy Concept dict (the schema.py structure used by the existing pipeline).

    Returns None when neither shape can be interpreted.
    """
    from vidgen.cinematic.intelligence.models import (
        CinematicConcept,
        ConceptScore,
        NarrativeArc,
    )

    # Already a CinematicConcept?
    if all(k in concept_data for k in ("campaign_title", "central_idea", "emotional_hook")):
        try:
            return CinematicConcept.model_validate(concept_data)
        except Exception:
            return None

    # Legacy Concept shape (schema.py): device, title, emotional_idea,
    # visual_device, reveal, final_image, scores{originality, emotional_payoff, ...}
    try:
        legacy_scores = concept_data.get("scores") or {}
        title = str(concept_data.get("title") or concept_data.get("campaign_title") or "Concept")
        emotional_idea = str(concept_data.get("emotional_idea") or "an emotional connection")
        visual_device = str(concept_data.get("visual_device") or "light and atmosphere")
        reveal = str(concept_data.get("reveal") or "the transformation becomes visible")
        final_image = str(concept_data.get("final_image") or "the frame holds on the final image")
        device = str(concept_data.get("device") or "light_atmosphere")
        cta = str(cta_line or "Learn more")
        narrative_arc = NarrativeArc(
            opening_hook=emotional_idea[:180],
            rising_tension_or_desire=visual_device[:180],
            turning_point=reveal[:180],
            resolution_or_payoff=final_image[:180],
            closing_call_to_action=cta[:180],
        )
        # Legacy scores are 1-5; map to 1-10 by doubling.
        scores = ConceptScore(
            brand_fit=min(10, int(legacy_scores.get("originality", 4)) * 2),
            emotional_impact=min(10, int(legacy_scores.get("emotional_payoff", 4)) * 2),
            originality=min(10, int(legacy_scores.get("originality", 4)) * 2),
            production_feasibility=min(10, int(legacy_scores.get("producibility", 4)) * 2),
            audience_relevance=min(10, int(legacy_scores.get("emotional_payoff", 4)) * 2),
            total=0,  # computed by validator
            rationale=f"Converted from legacy concept: {title}",
        )
        return CinematicConcept(
            index=int(concept_data.get("index") or 1),
            campaign_title=title[:80],
            central_idea=f"{emotional_idea} {visual_device}"[:600],
            emotional_hook=emotional_idea[:180],
            audience_relevance="Relevant to the brand's target audience"[:180],
            brand_positioning="quality and trust"[:180],
            narrative_arc=narrative_arc,
            visual_metaphor=f"{device}: {visual_device}"[:180],
            cinematic_language=str(concept_data.get("visual_device") or "cinematic")[:180],
            opening_hook=narrative_arc.opening_hook,
            product_integration="The product appears at the turning point."[:180],
            ending_and_cta=narrative_arc.closing_call_to_action,
            production_feasibility="medium" if legacy_scores.get("producibility", 3) <= 3 else "high",
            estimated_cost_usd=15.0,
            scores=scores,
        )
    except Exception:
        return None


def build_production_bible(
    request_data: dict,
    concept_data: dict | None = None,
    *,
    client=None,
    budget=None,
    research_data: dict | None = None,
) -> dict:
    """
    Build a production bible dict from pipeline state.

    Returns a serializable dict that can be stored in job_state.json.
    Falls back gracefully if the intelligence layer raises.
    """
    try:
        from vidgen.cinematic.intelligence import (
            ArtDirector,
            BrandAnalyst,
            CampaignStrategist,
            CreativeDirector,
        )
        from vidgen.cinematic.intelligence.models import (
            ProductionBible,
            SubjectIdentity,
        )
        from vidgen.cinematic.schema import subject_locks

        # Every field uses `or` so empty strings from the cinematic request
        # (e.g. cta="") fall back to a usable value instead of failing
        # BrandProfile validation downstream.
        story = (request_data.get("story") or "the client's story").strip()
        tone = (request_data.get("tone") or "professional").strip()
        company = (request_data.get("company") or "the brand").strip()
        brief_data = {
            "business_name": company,
            "industry": request_data.get("industry") or "Business",
            "product_or_service": story[:100],
            "offer": request_data.get("cta") or "Quality products and services",
            "target_audience": tone,
            "tone": tone,
            "brand_colors": request_data.get("brand_colors") or {
                "primary": "#000000", "secondary": "#555555", "accent": "#ffffff"
            },
            "language": request_data.get("language") or "en-US",
            "marketing_objective": f"Promote {company}",
        }

        # Map research status to the BrandProfile-accepted literal.
        _status_map = {"skipped": "not_run", "grounded": "grounded",
                       "unverified": "unverified", "failed": "failed"}
        research_facts: list[str] = []
        research_status = "not_run"
        if research_data:
            raw_facts = research_data.get("verified_facts") or []
            research_facts = [str(f.get("fact", "")) for f in raw_facts[:10] if f.get("fact")]
            research_status = _status_map.get(
                research_data.get("research_status", "not_run"), "not_run"
            )

        analyst = BrandAnalyst()
        brand = analyst(brief_data, client=client, budget=budget,
                        research_facts=research_facts, research_status=research_status)

        strategist = CampaignStrategist()
        strategy = strategist(brand, duration=int(request_data.get("duration") or 30),
                              client=client, budget=budget)

        # Use provided concept (converting legacy Concept when needed) or
        # generate a fresh set from the CreativeDirector.
        concept = None
        if concept_data:
            cta_line = strategy.messaging.call_to_action
            concept = _concept_from_data(concept_data, cta_line)
        if concept is None:
            concepts = CreativeDirector()(brand, strategy, duration=int(request_data.get("duration") or 30),
                                          client=client, budget=budget)
            concept = sorted(concepts.concepts, key=lambda c: c.rank)[0]

        art_director = ArtDirector()
        visual_identity = art_director(brand, concept)

        # Build subject locks from the story
        story = request_data.get("story", "")
        raw_locks = subject_locks(story)
        subjects = [
            SubjectIdentity(
                id=lock.id.upper(),
                type="environment" if "PLACE" in lock.id.upper() else "prop",
                identity_text=lock.text,
                approved=False,
            )
            for lock in raw_locks
        ]

        bible = ProductionBible(
            project_id=request_data.get("project_id", ""),
            brand_profile=brand,
            campaign_strategy=strategy,
            selected_concept=concept,
            visual_identity=visual_identity,
            subjects=subjects,
        )
        return bible.model_dump()

    except Exception as exc:
        log.warning("production bible build failed: %s — returning minimal bible", exc)
        return {
            "version": 1,
            "project_id": request_data.get("project_id", ""),
            "brand_context": request_data.get("company", ""),
            "concept_title": request_data.get("story", "")[:60],
            "note": f"Production bible unavailable: {type(exc).__name__}",
        }


def evaluate_keyframe(
    image_path: Path,
    shot_index: int,
    shot_action: str,
    bible_data: dict,
    *,
    attempt: int = 1,
    client=None,
    budget=None,
) -> dict:
    """
    Evaluate a generated keyframe using the ImageCritic.

    Returns a serializable evaluation dict. Falls back to a neutral
    simulation result if the critic fails or is unavailable.
    """
    try:
        from vidgen.cinematic.intelligence import ImageCritic
        from vidgen.cinematic.intelligence.models import (
            ProductionBible,
            ShotSpec,
        )

        # Build a minimal ShotSpec from the available info
        shot = ShotSpec(
            shot_id=f"shot-{shot_index:02d}",
            index=shot_index,
            start_sec=0.0,
            duration_sec=4.0,
            narrative_purpose=f"Shot {shot_index}: {shot_action[:100]}",
            emotional_intention="engage",
            beat="middle",
            subject=shot_action[:80],
            subject_action=shot_action[:80],
            environment="environment from story",
            composition="rule of thirds",
            shot_size="medium",
            camera_angle="eye_level",
            lens_characteristics="35mm equivalent",
            camera_movement="motivated move",
            lighting_design="motivated practical source",
            color_palette="aligned with brand",
            start_frame_description=f"Shot {shot_index} opens on the subject.",
            end_frame_description=f"Shot {shot_index} settles.",
        )

        # Build a minimal ProductionBible from the available data
        if bible_data and "brand_profile" in bible_data:
            try:
                bible = ProductionBible.model_validate(bible_data)
            except Exception:
                bible = _minimal_bible(bible_data)
        else:
            bible = _minimal_bible(bible_data)

        critic = ImageCritic()
        result = critic(image_path, shot, bible, attempt=attempt, client=client, budget=budget)
        return result.model_dump()

    except Exception as exc:
        log.warning("keyframe evaluation failed: %s", exc)
        return {
            "asset_id": f"keyframe-shot-{shot_index:02d}-a{attempt}",
            "asset_type": "keyframe",
            "evaluator": "evaluation_unavailable",
            "overall_score": 50.0,
            "approval_decision": False,
            "evaluation_note": f"Evaluation unavailable: {type(exc).__name__}",
        }


def evaluate_take(
    video_path: Path,
    frame_paths: list[Path],
    frame_times: list[float],
    shot_index: int,
    shot_action: str,
    bible_data: dict,
    *,
    attempt: int = 1,
    client=None,
    budget=None,
) -> dict:
    """
    Evaluate a generated video take using the VideoCritic.

    Returns a serializable evaluation dict.
    """
    try:
        from vidgen.cinematic.intelligence import VideoCritic
        from vidgen.cinematic.intelligence.models import ProductionBible, ShotSpec

        shot = ShotSpec(
            shot_id=f"shot-{shot_index:02d}",
            index=shot_index,
            start_sec=0.0,
            duration_sec=8.0,
            narrative_purpose=f"Shot {shot_index}: {shot_action[:100]}",
            emotional_intention="engage",
            beat="middle",
            subject=shot_action[:80],
            subject_action=shot_action[:80],
            environment="environment from story",
            composition="rule of thirds",
            shot_size="medium",
            camera_angle="eye_level",
            lens_characteristics="35mm equivalent",
            camera_movement="motivated move",
            lighting_design="motivated practical source",
            color_palette="aligned with brand",
            start_frame_description=f"Shot {shot_index} opens.",
            end_frame_description=f"Shot {shot_index} settles.",
        )
        if bible_data and "brand_profile" in bible_data:
            try:
                bible = ProductionBible.model_validate(bible_data)
            except Exception:
                bible = _minimal_bible(bible_data)
        else:
            bible = _minimal_bible(bible_data)

        critic = VideoCritic()
        result = critic(video_path, frame_paths, frame_times, shot, bible,
                        attempt=attempt, client=client, budget=budget)
        return result.model_dump()

    except Exception as exc:
        log.warning("take evaluation failed: %s", exc)
        return {
            "asset_id": f"take-shot-{shot_index:02d}-a{attempt}",
            "asset_type": "take",
            "evaluator": "evaluation_unavailable",
            "overall_score": 50.0,
            "approval_decision": False,
            "evaluation_note": f"Evaluation unavailable: {type(exc).__name__}",
        }


def _minimal_bible(bible_data: dict):
    """Build the smallest valid ProductionBible from arbitrary data."""
    from vidgen.cinematic.intelligence.models import (
        AudienceInsight,
        BrandPersonality,
        BrandProfile,
        CampaignStrategy,
        CinematicConcept,
        ConceptScore,
        MessageHierarchy,
        NarrativeArc,
        ProductionBible,
        VisualIdentity,
    )
    brand_context = str(bible_data.get("brand_context", "") or bible_data.get("company", "Brand"))
    brand = BrandProfile(
        company_name=brand_context[:60],
        industry="Business",
        products_and_services=["product"],
        value_proposition="quality",
        marketing_objective="promote",
        personality=BrandPersonality(
            adjectives=["professional"],
            tone_of_voice="professional",
            competitive_position="leading",
            brand_promise="quality",
        ),
        audience=AudienceInsight(
            primary_segment="audience",
            primary_pain_points=["challenge"],
            primary_desires=["success"],
            emotional_triggers=["aspiration"],
            decision_factors=["quality"],
        ),
        primary_color="#000000",
        secondary_color="#555555",
        accent_color="#ffffff",
    )
    strategy = CampaignStrategy(
        campaign_theme="quality",
        campaign_title=brand_context[:60],
        central_insight="quality matters",
        emotional_arc="problem to solution",
        messaging=MessageHierarchy(
            primary_message="quality",
            supporting_messages=["trusted"],
            call_to_action="learn more",
            emotional_payoff="confidence",
        ),
        hooks=["begin"],
        unique_selling_points=["quality"],
        tone_direction="professional",
    )
    concept = CinematicConcept(
        index=1,
        campaign_title=str(bible_data.get("concept_title", "concept"))[:80],
        central_idea="central idea",
        emotional_hook="emotional hook",
        audience_relevance="relevant",
        brand_positioning="positioned",
        narrative_arc=NarrativeArc(
            opening_hook="open",
            rising_tension_or_desire="rise",
            turning_point="pivot",
            resolution_or_payoff="resolve",
            closing_call_to_action="act",
        ),
        visual_metaphor="light",
        cinematic_language="cinematic",
        opening_hook="open",
        product_integration="product",
        ending_and_cta="act now",
        production_feasibility="high",
        estimated_cost_usd=15.0,
        scores=ConceptScore(
            brand_fit=7, emotional_impact=7, originality=7,
            production_feasibility=7, audience_relevance=7,
            total=35, rationale="minimal bible",
        ),
    )
    vi = VisualIdentity(
        color_script="neutral",
        lighting_rules="motivated",
        lens_language="35mm",
        camera_language="deliberate",
        grade_direction="limited palette",
        texture_and_surface="tactile",
        negative_space="intentional",
    )
    return ProductionBible(
        project_id="minimal",
        brand_profile=brand,
        campaign_strategy=strategy,
        selected_concept=concept,
        visual_identity=vi,
    )


def build_reference_prompt_prefix(bible_data: dict, shot_index: int) -> str:
    """
    Build a subject-lock prefix for a generation prompt using the production bible.

    This ensures consistent identity across shots without passing image references.
    Returns an empty string if the bible is unavailable.
    """
    try:
        subjects = bible_data.get("subjects") or []
        if not subjects:
            return ""
        lines = [str(s.get("identity_text", "")) for s in subjects if s.get("identity_text")]
        return "\n".join(lines[:4]) + "\n" if lines else ""
    except Exception:
        return ""


# ── DEVICES mapping for TreatmentWriter ──────────────────────────────────────
# Maps visual_metaphor strings from the intelligence layer to the DEVICES tuple values
# used by the existing cinematic schema's assign_continuity().
_VISUAL_METAPHOR_TO_DEVICE = {
    # Direct matches
    "impossible_camera": "impossible_camera",
    "match_cut": "match_cut",
    "scale_shift": "scale_shift",
    "dream_transition": "dream_transition",
    "light_atmosphere": "light_atmosphere",
    # Fuzzy aliases from TreatmentWriter offline concepts
    "light": "light_atmosphere",
    "transformation": "match_cut",
    "scale": "scale_shift",
    "dream": "dream_transition",
    "camera": "impossible_camera",
    "threshold": "impossible_camera",
    "passage": "dream_transition",
    "atmosphere": "light_atmosphere",
}

_SAFE_DEVICES = ("impossible_camera", "match_cut", "scale_shift", "dream_transition", "light_atmosphere")


def _device_from_metaphor(visual_metaphor: str) -> str:
    """Convert a visual_metaphor string to a canonical DEVICES value."""
    if not visual_metaphor:
        return "light_atmosphere"
    lower = visual_metaphor.lower()
    # Try exact match first
    if lower in _VISUAL_METAPHOR_TO_DEVICE:
        return _VISUAL_METAPHOR_TO_DEVICE[lower]
    # Try substring match
    for key, device in _VISUAL_METAPHOR_TO_DEVICE.items():
        if key in lower:
            return device
    return "light_atmosphere"


def build_intelligent_treatment(state: dict, request, concept, *, client=None, budget=None) -> "object | None":
    """
    Use TreatmentWriter to generate a treatment, then convert to the existing Treatment schema.

    Returns a Treatment (from vidgen.cinematic.schema) compatible with the rest of the pipeline,
    or None if conversion fails so the caller can fall back to build_treatment().
    """
    from vidgen.cinematic.schema import (
        ShotPlan,
        SoundPlan,
        SoundSection,
        StyleBible,
        SubjectLock,
        Treatment,
        assign_continuity,
    )
    from .models import ProductionBible
    from .roles import TreatmentWriter

    bible_data = state.get("production_bible", {})
    if not bible_data or not bible_data.get("brand_profile"):
        return None

    try:
        bible = ProductionBible.model_validate(bible_data)
    except Exception as exc:
        log.warning("Could not validate production bible for TreatmentWriter: %s", exc)
        return None

    # Use the bible's selected concept (which has been updated for the user's choice)
    selected_concept = bible.selected_concept

    writer = TreatmentWriter()
    try:
        if client is not None:
            treatment_plan = writer._live(bible,selected_concept,request.duration,client,budget,
                                          direction=state["direction"],story=request.story)
            state["treatment_source"] = "gemini"
            state["screenplay"] = treatment_plan.model_dump()
        else:
            treatment_plan = writer(bible, selected_concept, duration=request.duration)
    except Exception as exc:
        if client is not None:
            raise
        log.warning("TreatmentWriter failed: %s", type(exc).__name__)
        return None

    # Convert TreatmentPlan -> Treatment (existing schema)
    # Build SoundPlan from TreatmentPlan.sound_design
    sd = treatment_plan.sound_design
    sections = [
        SoundSection(name=s.name, start=s.start_sec, end=s.end_sec, energy=s.energy)
        for s in sd.sections
    ]
    silence_start = sd.silence_start_sec if sd.silence_start_sec is not None else 0.0
    silence_end = sd.silence_end_sec if sd.silence_end_sec is not None else (request.duration * 0.62)
    sound_plan = SoundPlan(
        bpm=sd.bpm,
        sections=sections,
        impact_points=sd.impact_points_sec,
        silence={"start": silence_start, "end": silence_end},
        layers=sd.layers,
    )

    # Build StyleBible from VisualIdentity
    vi = treatment_plan.visual_identity
    style_bible = StyleBible(
        look=vi.texture_and_surface,
        lens=vi.lens_language,
        color_script=vi.color_script,
        lighting=vi.lighting_rules,
        motifs=vi.negative_space,
    )

    # Build SubjectLocks from treatment subjects
    subjects = [
        SubjectLock(id=s.id, text=s.identity_text)
        for s in treatment_plan.subjects
    ]
    if not subjects:
        # Fallback: use the bible subjects
        subjects = [
            SubjectLock(id=s.id, text=s.identity_text)
            for s in bible.subjects
        ]

    # Determine the drop point for hero shot detection
    drop = silence_end

    # Fixed focal point cycle (same as legacy)
    focals = ((0.33, 0.42), (0.68, 0.46), (0.42, 0.62), (0.62, 0.34), (0.28, 0.55), (0.74, 0.58))

    # Map shot_size to a legacy ROLES value so image prompts stay coherent
    size_to_role = {
        "extreme_wide": "environment",
        "wide": "environment",
        "medium_wide": "object",
        "medium": "object",
        "medium_close": "macro",
        "close_up": "macro",
        "extreme_close": "hands",
    }

    # Convert ShotSpec -> ShotPlan, using unique narrative_purpose in action
    shots = []
    for shot_spec in treatment_plan.shots:
        focal = focals[(shot_spec.index - 1) % len(focals)]
        is_hero = abs(shot_spec.start_sec - drop) < shot_spec.duration_sec
        role = size_to_role.get(shot_spec.shot_size, "atmosphere")
        # Use unique narrative_purpose as the action — this is the key improvement over legacy
        action = (
            f"{shot_spec.narrative_purpose} "
            f"{shot_spec.subject_action} "
            f"{shot_spec.camera_movement}. "
            "No text, no logos, no identifiable person."
        )
        if client is not None:
            action = " ".join([shot_spec.narrative_purpose,shot_spec.subject_action,shot_spec.emotional_intention,
                shot_spec.composition,shot_spec.camera_movement,shot_spec.lens_characteristics,shot_spec.lighting_design,
                shot_spec.start_frame_description,shot_spec.end_frame_description])
        shot_plan = ShotPlan(
            index=shot_spec.index,
            start=shot_spec.start_sec,
            duration=shot_spec.duration_sec,
            section=shot_spec.beat,
            role=role,
            hero=is_hero,
            continuity="cut",
            focal_x=focal[0],
            focal_y=focal[1],
            action=action,
        )
        shots.append(shot_plan)

    # Ensure exactly one hero shot
    if sum(1 for s in shots if s.hero) != 1:
        nearest = min(shots, key=lambda s: abs((s.start + s.duration / 2) - drop))
        for s in shots:
            s.hero = (s.index == nearest.index)

    # Map visual_metaphor to a device string assign_continuity accepts
    device = _device_from_metaphor(getattr(selected_concept, "visual_metaphor", ""))

    assign_continuity(shots, device)

    try:
        treatment = Treatment(
            sound_plan=sound_plan,
            style_bible=style_bible,
            subjects=subjects,
            shots=shots,
            device=device,
        )
    except Exception as exc:
        log.warning("Treatment construction failed: %s", exc)
        return None

    return treatment


def extract_take_frames(video_path: Path, work_dir: Path, shot_index: int,
                         take_index: int, sample_count: int = 5) -> tuple[list[Path], list[float]]:
    """
    Extract evenly-spaced frames from a video take for multimodal evaluation.

    Returns (frame_paths, frame_times). Frames are sampled at fractions
    0.08, 0.30, 0.52, 0.74, 0.92 of the clip duration. Returns empty lists
    if extraction fails; the caller must not fabricate evaluation without
    real frames.
    """
    from vidgen.utils.media import base, probe, run

    if not video_path.is_file():
        return [], []
    try:
        length = probe(str(video_path))["video_duration"]
    except Exception:
        return [], []
    if length < 0.5:
        return [], []

    fractions = (0.08, 0.30, 0.52, 0.74, 0.92)[:sample_count]
    frames: list[Path] = []
    times: list[float] = []
    for n, fraction in enumerate(fractions):
        dest = work_dir / f"eval-s{shot_index:02d}-t{take_index}-f{n}.jpg"
        try:
            run(base(
                "-ss", f"{length * fraction:.3f}", "-i", str(video_path),
                "-frames:v", "1", "-vf", "scale=640:-2", "-threads", "1", str(dest),
            ))
            if dest.is_file() and dest.stat().st_size > 0:
                frames.append(dest)
                times.append(round(length * fraction, 3))
        except Exception:
            continue
    return frames, times


def evaluate_take_with_critic(
    video_path: Path,
    frame_paths: list[Path],
    frame_times: list[float],
    shot_index: int,
    shot_action: str,
    bible_data: dict,
    *,
    attempt: int = 1,
    client=None,
    budget=None,
) -> dict:
    """
    Evaluate a video take with the VideoCritic using pre-extracted frames.

    Returns the evaluation dict. The VideoCritic itself refuses to claim
    evaluation when no real frames are available.
    """
    return evaluate_take(
        video_path, frame_paths, frame_times, shot_index, shot_action,
        bible_data, attempt=attempt, client=client, budget=budget,
    )
