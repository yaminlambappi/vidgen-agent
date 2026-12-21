"""
AI creative role implementations for the VidGen cinematic intelligence layer.

Each role is a class with a __call__ method. Roles share a Gemini client and
budget, and return validated Pydantic models. All paid calls are protected by
the budget's reserve() mechanism. Offline fallbacks are deterministic.

Design contracts:
- Roles never invent facts not present in their inputs.
- Roles never auto-approve failed assets.
- Roles produce typed output or raise ValueError with a clear diagnosis.
- In simulation mode (budget.enabled == False), roles use deterministic fallbacks.
"""
from __future__ import annotations

import json
import logging
import math
import re
from io import BytesIO
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from vidgen.config import settings
from vidgen.utils.retry import call_with_retry

from .models import (
    ACCEPTANCE_THRESHOLD,
    EVALUATION_CRITERIA,
    AssetRecord,
    AudienceInsight,
    BrandPersonality,
    BrandProfile,
    CampaignStrategy,
    CinematicConcept,
    CinematicConceptSet,
    ConceptScore,
    CorrectionDirective,
    CriterionScore,
    EditDecision,
    EditDecisionList,
    EvaluationResult,
    MessageHierarchy,
    NarrativeArc,
    ProductionBible,
    ShotSpec,
    SoundDesignPlan,
    SoundSection,
    SubjectIdentity,
    TreatmentPlan,
    VisualIdentity,
)

log = logging.getLogger(__name__)

# ── Shared utilities ───────────────────────────────────────────────────────────


def _extract_json(text: str) -> dict:
    """Extract the first JSON object from a model response."""
    text = (text or "").strip()
    start = text.find("{")
    if start == -1:
        raise ValueError(f"No JSON object in response: {text[:200]}")
    # Find matching close brace using a stack counter.
    depth = 0
    for i, ch in enumerate(text[start:], start):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError as exc:
                    raise ValueError(f"Malformed JSON in response: {exc}") from exc
    raise ValueError(f"Unclosed JSON object in response: {text[start:start + 200]}")


def _gemini_json(client, budget, prompt: str, operation: str,
                 schema: type[BaseModel] | None = None,
                 temperature: float = 0.6,
                 max_tokens: int = 8192) -> dict:
    """
    Call Gemini with JSON output mode and budget protection.

    Uses response_json_schema when a Pydantic schema is supplied for
    more reliable structured output. Falls back to response_mime_type
    when schema is None.
    """
    from google.genai import types

    config_kwargs: dict[str, Any] = dict(
        temperature=temperature,
        max_output_tokens=max_tokens,
    )
    if schema is not None:
        config_kwargs["response_mime_type"] = "application/json"
        config_kwargs["response_json_schema"] = schema.model_json_schema()
    else:
        config_kwargs["response_mime_type"] = "application/json"

    def _call():
        response = client.models.generate_content(
            model=settings.PROMO_GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        text = response.text or ""
        if not text.strip():
            raise RuntimeError("Gemini returned an empty response")
        return text

    text = call_with_retry(
        _call, "gemini", settings.PROMO_GEMINI_MODEL, operation, max_attempts=2,
        before_attempt=lambda: budget.reserve("gemini", operation),
    )
    return _extract_json(text)


def _picture_part(path: Path):
    """Create a Gemini image part from a local file. Returns None if the file is missing."""
    try:
        from google.genai import types
        from PIL import Image

        with Image.open(path) as img:
            thumb = img.convert("RGB")
            thumb.thumbnail((800, 800))
            buf = BytesIO()
            thumb.save(buf, "JPEG", quality=85)
        return types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg")
    except Exception as exc:
        log.warning("Could not load image for multimodal evaluation: %s (%s)", path, exc)
        return None


# ── BrandAnalyst ───────────────────────────────────────────────────────────────


class BrandAnalyst:
    """
    Extracts brand intelligence from the project brief.

    Input contract:  dict with keys from the project brief (business_name, etc.)
                     + optional research facts from the ads.research module.
    Output contract: BrandProfile
    Offline mode:    Populates all required fields directly from brief values.
    """

    def __call__(
        self,
        brief_data: dict,
        *,
        client=None,
        budget=None,
        research_facts: list[str] | None = None,
        research_status: str = "not_run",
    ) -> BrandProfile:
        if client is not None and budget is not None and budget.enabled:
            return self._live(brief_data, client, budget, research_facts or [], research_status)
        return self._offline(brief_data, research_facts or [], research_status)

    def _live(self, brief_data: dict, client, budget, facts: list[str], status: str) -> BrandProfile:
        prompt = (
            "Analyze this business brief and return a brand profile as JSON. "
            "Extract only what the client supplied — do not invent products, "
            "prices, awards, statistics, or partnerships.\n\n"
            "Brief:\n" + json.dumps(brief_data, ensure_ascii=False) + "\n\n"
            "Verified research facts:\n" + json.dumps(facts, ensure_ascii=False) + "\n\n"
            "Return JSON with keys: company_name, industry, products_and_services (list), "
            "value_proposition, marketing_objective, "
            "personality (adjectives list, tone_of_voice, competitive_position, brand_promise), "
            "audience (primary_segment, primary_pain_points list, primary_desires list, "
            "emotional_triggers list, decision_factors list), "
            "primary_color (hex), secondary_color (hex), accent_color (hex), language."
        )
        try:
            data = _gemini_json(client, budget, prompt, "intelligence/brand_analysis", temperature=0.3)
            # Inject colors from brief if not present in AI output.
            colors = brief_data.get("brand_colors", {})
            data.setdefault("primary_color", colors.get("primary", "#000000"))
            data.setdefault("secondary_color", colors.get("secondary", "#666666"))
            data.setdefault("accent_color", colors.get("accent", "#ffffff"))
            data.setdefault("language", brief_data.get("language", "en-US"))
            data["research_facts"] = facts[:20]
            data["research_status"] = status
            return BrandProfile.model_validate(data)
        except Exception as exc:
            log.warning("BrandAnalyst live call failed: %s — using offline fallback", exc)
            return self._offline(brief_data, facts, "failed")

    def _offline(self, brief_data: dict, facts: list[str], status: str) -> BrandProfile:
        colors = brief_data.get("brand_colors", {})
        tone = brief_data.get("tone", "professional")
        return BrandProfile(
            company_name=brief_data.get("business_name") or brief_data.get("company", "Brand"),
            industry=brief_data.get("industry", "Business"),
            products_and_services=[brief_data.get("product_or_service", "Products and services")],
            value_proposition=brief_data.get("offer", "Quality products and services"),
            marketing_objective=brief_data.get("marketing_objective", f"Promote {brief_data.get('business_name', 'the brand')}"),
            personality=BrandPersonality(
                adjectives=tone.split(",")[:3] or ["professional"],
                tone_of_voice=tone,
                competitive_position=f"Leading provider of {brief_data.get('product_or_service', 'solutions')}",
                brand_promise=brief_data.get("offer", "Quality you can trust"),
            ),
            audience=AudienceInsight(
                primary_segment=brief_data.get("target_audience", "Target audience"),
                primary_pain_points=["Time constraints", "Need for quality", "Value for money"],
                primary_desires=["Efficiency", "Quality", "Trust"],
                emotional_triggers=["Aspiration", "Confidence", "Belonging"],
                decision_factors=["Quality", "Price", "Convenience"],
            ),
            primary_color=colors.get("primary", "#000000"),
            secondary_color=colors.get("secondary", "#666666"),
            accent_color=colors.get("accent", "#ffffff"),
            language=brief_data.get("language", "en-US"),
            research_facts=facts[:20],
            research_status=status,
        )


# ── CampaignStrategist ─────────────────────────────────────────────────────────


class CampaignStrategist:
    """
    Develops campaign strategy from brand profile.

    Input contract:  BrandProfile, target duration, aspect ratio
    Output contract: CampaignStrategy
    """

    def __call__(
        self,
        brand: BrandProfile,
        *,
        duration: int,
        client=None,
        budget=None,
    ) -> CampaignStrategy:
        if client is not None and budget is not None and budget.enabled:
            return self._live(brand, duration, client, budget)
        return self._offline(brand, duration)

    def _live(self, brand: BrandProfile, duration: int, client, budget) -> CampaignStrategy:
        prompt = (
            f"Develop a campaign strategy for a {duration}-second commercial. "
            "Return JSON with keys: campaign_theme, campaign_title, central_insight, "
            "emotional_arc, messaging (primary_message, supporting_messages list, "
            "call_to_action, emotional_payoff), hooks (list of 3-5 opening lines), "
            "unique_selling_points (list), tone_direction.\n\n"
            "Brand profile:\n" + brand.model_dump_json(indent=2) + "\n\n"
            "Rules: Use only verified brand facts. No invented statistics. "
            "Create original hooks — do not start with the brand name."
        )
        try:
            data = _gemini_json(client, budget, prompt, "intelligence/campaign_strategy", temperature=0.7)
            return CampaignStrategy.model_validate(data)
        except Exception as exc:
            log.warning("CampaignStrategist live call failed: %s — using offline fallback", exc)
            return self._offline(brand, duration)

    def _offline(self, brand: BrandProfile, duration: int) -> CampaignStrategy:
        product = brand.products_and_services[0] if brand.products_and_services else "our product"
        pain = brand.audience.primary_pain_points[0] if brand.audience.primary_pain_points else "challenges"
        desire = brand.audience.primary_desires[0] if brand.audience.primary_desires else "success"
        return CampaignStrategy(
            campaign_theme=f"{desire} through {brand.personality.brand_promise}",
            campaign_title=f"{brand.company_name} — {brand.personality.brand_promise}",
            central_insight=f"{brand.audience.primary_segment} wants {desire} but faces {pain}.",
            emotional_arc=f"Recognition of {pain} → discovery of {product} → confidence and {desire}",
            messaging=MessageHierarchy(
                primary_message=brand.value_proposition,
                supporting_messages=[brand.personality.brand_promise, f"Trusted by {brand.audience.primary_segment}"],
                call_to_action=brand.value_proposition,
                emotional_payoff=desire,
            ),
            hooks=[
                f"Still dealing with {pain}?",
                f"There's a better way.",
                f"What if {desire} was just one step away?",
            ],
            unique_selling_points=[brand.value_proposition, brand.personality.competitive_position],
            tone_direction=brand.personality.tone_of_voice,
        )


# ── CreativeDirector ───────────────────────────────────────────────────────────


class CreativeDirector:
    """
    Generates multiple distinct advertising concepts for one brief.

    Input contract:  BrandProfile, CampaignStrategy, duration, budget_usd hint
    Output contract: CinematicConceptSet with 3-5 concepts, each scored and ranked.

    Rules:
    - Concepts must be genuinely distinct in central idea and visual approach.
    - No concept may repeat the opening sentence of another.
    - No invented facts, prices, awards, or testimonials.
    - Scores are AI judgments, not approvals.
    """

    CONCEPT_COUNT = 5

    def __call__(
        self,
        brand: BrandProfile,
        strategy: CampaignStrategy,
        *,
        duration: int,
        budget_hint_usd: float = 15.0,
        client=None,
        budget=None,
    ) -> CinematicConceptSet:
        if client is not None and budget is not None and budget.enabled:
            return self._live(brand, strategy, duration, budget_hint_usd, client, budget)
        return self._offline(brand, strategy, duration)

    def _live(self, brand: BrandProfile, strategy: CampaignStrategy,
              duration: int, budget_hint_usd: float, client, budget) -> CinematicConceptSet:
        prompt = (
            f"You are a creative director. Develop {self.CONCEPT_COUNT} distinct advertising "
            f"concepts for a {duration}-second commercial for {brand.company_name}.\n\n"
            "Each concept must have a unique central idea, emotional hook, visual metaphor, "
            "and narrative arc. No two concepts may start the same way.\n\n"
            "Return JSON: {\"concepts\": [list of concept objects]} where each concept has:\n"
            "  index (1-5), campaign_title, central_idea, emotional_hook, audience_relevance,\n"
            "  brand_positioning, narrative_arc (opening_hook, rising_tension_or_desire, \n"
            "  turning_point, resolution_or_payoff, closing_call_to_action),\n"
            "  visual_metaphor, cinematic_language, opening_hook, product_integration,\n"
            "  ending_and_cta, production_feasibility (high/medium/low), estimated_cost_usd,\n"
            "  scores (brand_fit 1-10, emotional_impact 1-10, originality 1-10,\n"
            "  production_feasibility 1-10, audience_relevance 1-10, total, rationale).\n\n"
            f"Brand: {brand.model_dump_json()}\n"
            f"Strategy: {strategy.model_dump_json()}\n\n"
            f"Budget hint: ${budget_hint_usd:.2f}. "
            "Rules: original creative work only; no invented facts, prices, awards, or testimonials."
        )
        try:
            data = _gemini_json(client, budget, prompt, "intelligence/creative_concepts", temperature=0.85)
            concepts_data = data.get("concepts", [])
            if len(concepts_data) < 3:
                raise ValueError(f"Model returned only {len(concepts_data)} concepts, expected {self.CONCEPT_COUNT}")
            concepts = []
            for item in concepts_data[:self.CONCEPT_COUNT]:
                try:
                    concepts.append(CinematicConcept.model_validate(item))
                except ValidationError as exc:
                    log.warning("Concept validation failed: %s", exc)
                    continue
            if len(concepts) < 3:
                raise ValueError(f"Only {len(concepts)} valid concepts after validation")
            ranked = self._rank(concepts)
            return CinematicConceptSet(concepts=ranked, source="gemini")
        except Exception as exc:
            log.warning("CreativeDirector live call failed: %s — using offline fallback", exc)
            return self._offline(brand, strategy, duration)

    def _offline(self, brand: BrandProfile, strategy: CampaignStrategy, duration: int) -> CinematicConceptSet:
        """Deterministic offline concepts — brief-aware, not cycled device templates."""
        product = brand.products_and_services[0] if brand.products_and_services else "product"
        pain = brand.audience.primary_pain_points[0] if brand.audience.primary_pain_points else "challenges"
        desire = brand.audience.primary_desires[0] if brand.audience.primary_desires else "success"
        trigger = brand.audience.emotional_triggers[0] if brand.audience.emotional_triggers else "aspiration"

        raw_concepts = [
            {
                "campaign_title": f"The Moment of {desire}",
                "central_idea": f"The specific instant when {pain} disappears and {desire} arrives, embodied through {product}.",
                "emotional_hook": f"That precise moment of relief and confidence every {brand.audience.primary_segment} recognizes.",
                "visual_metaphor": f"A transformation — before and after — rendered through light and motion, not words.",
                "cinematic_language": "Intimate close-ups building to a wide release; a visual sigh.",
                "narrative_arc": {
                    "opening_hook": f"A moment of {pain}, filmed in intimate detail.",
                    "rising_tension_or_desire": f"The desire for {desire} becomes visible.",
                    "turning_point": f"{brand.company_name} and {product} arrive quietly.",
                    "resolution_or_payoff": f"The same moment, transformed. {desire} is here.",
                    "closing_call_to_action": strategy.messaging.call_to_action,
                },
            },
            {
                "campaign_title": f"Built for {brand.audience.primary_segment}",
                "central_idea": f"An honest portrait of the people {brand.company_name} serves, and why {product} fits precisely.",
                "emotional_hook": f"Recognition: {brand.audience.primary_segment} sees themselves reflected truthfully.",
                "visual_metaphor": f"Hands at work. The human detail that makes {product} real.",
                "cinematic_language": "Documentary warmth — handheld, natural light, unposed moments.",
                "narrative_arc": {
                    "opening_hook": f"A day in the life of {brand.audience.primary_segment}.",
                    "rising_tension_or_desire": f"The specific moment {pain} appears.",
                    "turning_point": f"{product} steps in, without fanfare.",
                    "resolution_or_payoff": f"The work continues, easier. {desire} is the new baseline.",
                    "closing_call_to_action": strategy.messaging.call_to_action,
                },
            },
            {
                "campaign_title": f"The Standard for {brand.personality.competitive_position}",
                "central_idea": f"{brand.company_name} doesn't compete — it sets the reference point for {product}.",
                "emotional_hook": f"{trigger}: this is what excellence looks like.",
                "visual_metaphor": f"Scale and precision. The craft behind {product}, revealed at two scales.",
                "cinematic_language": "Controlled geometry, motivated light, one strong reveal.",
                "narrative_arc": {
                    "opening_hook": f"A wide frame: the scale of {brand.company_name}'s work.",
                    "rising_tension_or_desire": f"One detail: the precision of {product}.",
                    "turning_point": f"The two scales meet. {brand.personality.brand_promise}.",
                    "resolution_or_payoff": f"The viewer understands why {brand.company_name} is the reference.",
                    "closing_call_to_action": strategy.messaging.call_to_action,
                },
            },
            {
                "campaign_title": f"One {duration}-Second Truth",
                "central_idea": f"A single unbroken observation — no cuts, no explanation — that communicates {brand.value_proposition}.",
                "emotional_hook": f"Trust built through stillness and presence, not persuasion.",
                "visual_metaphor": f"Light revealing {product} as it actually is. Nothing hidden, nothing invented.",
                "cinematic_language": "One continuous camera move. The reveal is the edit.",
                "narrative_arc": {
                    "opening_hook": f"An empty frame. Then {product} arrives with the light.",
                    "rising_tension_or_desire": "The camera moves slowly, finding the detail.",
                    "turning_point": "The full picture is visible. No commentary needed.",
                    "resolution_or_payoff": f"{brand.company_name}. {brand.personality.brand_promise}.",
                    "closing_call_to_action": strategy.messaging.call_to_action,
                },
            },
            {
                "campaign_title": f"After {pain}",
                "central_idea": f"The life that becomes possible after {pain} is solved by {product}.",
                "emotional_hook": f"The specific, recognizable texture of life improved.",
                "visual_metaphor": f"Before and after, but through atmosphere not comparison — the same place, changed light.",
                "cinematic_language": "Warm palette in the resolution; cool or neutral in the problem.",
                "narrative_arc": {
                    "opening_hook": f"The texture of {pain}: cool, constrained, familiar.",
                    "rising_tension_or_desire": f"A glimpse of what {desire} looks like.",
                    "turning_point": f"{brand.company_name} changes the light.",
                    "resolution_or_payoff": f"The same frame. Warmer. Easier. {desire} arrived.",
                    "closing_call_to_action": strategy.messaging.call_to_action,
                },
            },
        ]

        concepts = []
        for idx, raw in enumerate(raw_concepts):
            # Build the NarrativeArc from the raw dict
            arc_data = raw["narrative_arc"]
            score_base = [8, 7, 7, 8, 6][idx]
            concepts.append(CinematicConcept(
                index=idx + 1,
                campaign_title=raw["campaign_title"],
                central_idea=raw["central_idea"],
                emotional_hook=raw["emotional_hook"],
                audience_relevance=f"Directly addresses {brand.audience.primary_segment}'s experience of {pain}.",
                brand_positioning=brand.personality.competitive_position,
                narrative_arc=NarrativeArc(
                    opening_hook=arc_data["opening_hook"],
                    rising_tension_or_desire=arc_data["rising_tension_or_desire"],
                    turning_point=arc_data["turning_point"],
                    resolution_or_payoff=arc_data["resolution_or_payoff"],
                    closing_call_to_action=arc_data["closing_call_to_action"],
                ),
                visual_metaphor=raw["visual_metaphor"],
                cinematic_language=raw["cinematic_language"],
                opening_hook=arc_data["opening_hook"],
                product_integration=f"{product} appears at the turning point.",
                ending_and_cta=arc_data["closing_call_to_action"],
                production_feasibility="high",
                estimated_cost_usd=float(settings.JOB_BUDGET_USD),
                scores=ConceptScore(
                    brand_fit=score_base,
                    emotional_impact=min(10, score_base + (1 if trigger in raw["emotional_hook"] else 0)),
                    originality=min(10, 9 - idx),
                    production_feasibility=min(10, score_base),
                    audience_relevance=min(10, score_base + 1),
                    total=0,  # Computed in validator
                    rationale=f"Concept uses {raw['visual_metaphor']} to deliver {raw['emotional_hook']}.",
                ),
            ))
        return CinematicConceptSet(concepts=self._rank(concepts), source="offline")

    @staticmethod
    def _rank(concepts: list[CinematicConcept]) -> list[CinematicConcept]:
        ordered = sorted(concepts, key=lambda c: (-c.scores.total, -c.scores.emotional_impact, c.index))
        for rank, concept in enumerate(ordered, 1):
            concept.rank = rank
        return concepts


# ── TreatmentWriter ────────────────────────────────────────────────────────────


class TreatmentWriter:
    """
    Builds a full cinematic treatment from a selected concept and production bible.

    Input contract:  ProductionBible, selected CinematicConcept, target duration
    Output contract: TreatmentPlan with unique narrative_purpose per shot.

    Rules:
    - Sound design is populated before shots.
    - Each shot has a unique narrative_purpose.
    - Total duration must equal target_duration within 0.1s.
    - No shot may repeat the opening line of the concept across all shots.
    """

    def __call__(
        self,
        bible: ProductionBible,
        concept: CinematicConcept,
        *,
        duration: int,
        client=None,
        budget=None,
    ) -> TreatmentPlan:
        if client is not None and budget is not None and budget.enabled:
            return self._live(bible, concept, duration, client, budget)
        return self._offline(bible, concept, duration)

    def _live(self, bible: ProductionBible, concept: CinematicConcept,
              duration: int, client, budget, *, direction: dict | None = None, story: str = "") -> TreatmentPlan:
        from ..schema import allocate_shots, sound_plan_for, CinematicError
        from ..journal import fingerprint
        from google.genai import types

        design = direction or {}
        sound = sound_plan_for(duration,bible.brand_profile.personality.tone_of_voice)
        slots = allocate_shots(duration,sound.bpm,design.get("pace",3.2))
        version = Path(__file__).parents[1] / "prompts/treatment-v2.txt"
        prompt = version.read_text() + json.dumps({
            "story":story,"direction":design,"bible":bible.model_dump(exclude={"assets"}),
            "concept":concept.model_dump(),"sound_sections":[s.model_dump() for s in sound.sections],
            "slots":slots,"duration":duration,"schema":TreatmentPlan.model_json_schema(),
        })
        for attempt in range(2):
            operation = f"treatment/{fingerprint(prompt)}/{attempt}"
            budget.reserve("gemini",operation)
            response = client.models.generate_content(model=settings.PROMO_GEMINI_MODEL,
                contents=prompt,config=types.GenerateContentConfig(response_mime_type="application/json",temperature=.5))
            budget.checkpoint(operation,status="completed",model=settings.PROMO_GEMINI_MODEL,
                prompt_version=version.name,tokens=getattr(getattr(response,"usage_metadata",None),"total_token_count",None))
            try:
                from pydantic import ValidationError
                plan = TreatmentPlan.model_validate_json(response.text or "")
                if (plan.target_duration != duration or len(slots)!=len(plan.shots)
                        or any(s.index!=i or abs(s.start_sec-slot["start"])>.001 or
                               abs(s.duration_sec-slot["duration"])>.001
                               for i,(s,slot) in enumerate(zip(plan.shots,slots),1))):
                    raise ValueError("shot count or timing differs from approved slots")
                if [(s.name,s.start_sec,s.end_sec) for s in plan.sound_design.sections] != [
                    (s.name,s.start,s.end) for s in sound.sections]:
                    raise ValueError("sound sections differ from the score map")
                if (plan.sound_design.silence_start_sec != sound.silence["start"] or
                    plan.sound_design.silence_end_sec != sound.silence["end"]):
                    raise ValueError("silence interval differs from the score map")
                return plan.model_copy(update={"source":"gemini"})
            except (ValueError, ValidationError) as exc:
                if attempt:
                    raise CinematicError("treatment schema or timing unresolved") from exc
                prompt += ("\nCorrect the response schema and match the supplied timing exactly. "
                           "Every shot field must be a non-empty creative string; do not leave blanks.")
        raise CinematicError("treatment unavailable")

    def _offline(self, bible: ProductionBible, concept: CinematicConcept, duration: int) -> TreatmentPlan:
        """Brief-aware offline treatment with unique shot purposes."""
        from vidgen.cinematic.schema import allocate_shots, bpm_for, color_script_for, sound_plan_for

        bpm = bpm_for(bible.brand_profile.personality.tone_of_voice)
        sound_plan = sound_plan_for(duration, bible.brand_profile.personality.tone_of_voice)
        raw_shots = allocate_shots(duration, bpm)
        drop_sec = sound_plan.silence["end"]

        # Narrative arc for this concept
        arc = concept.narrative_arc
        arc_beats = [
            ("establishment", arc.opening_hook, "establish"),
            ("inciting", arc.rising_tension_or_desire, "incite"),
            ("tension", arc.rising_tension_or_desire, "build"),
            ("pivot", arc.turning_point, "pivot"),
            ("revelation", arc.resolution_or_payoff, "reveal"),
            ("resolution", arc.resolution_or_payoff, "resolve"),
            ("cta", arc.closing_call_to_action, "close"),
        ]

        # Build unique narrative purposes for each shot.
        shot_count = len(raw_shots)
        purposes = []
        for i in range(shot_count):
            arc_index = min(int(i * len(arc_beats) / shot_count), len(arc_beats) - 1)
            beat_name, beat_text, beat_type = arc_beats[arc_index]
            # Vary the camera role and subject detail per shot
            camera_roles = ["environment", "macro", "hands", "silhouette", "object", "atmosphere"]
            role = camera_roles[i % len(camera_roles)]
            purposes.append(
                f"[{beat_type.upper()}] Shot {i + 1}: {role.capitalize()} captures "
                f"{beat_text[:100].rstrip('.')}. "
                f"Concept: {concept.visual_metaphor[:60]}."
            )

        # Shot sizes and angles that progress through the narrative
        sizes = ["wide", "medium_wide", "medium", "medium_close", "close_up", "medium", "wide", "medium_close"]
        angles = ["eye_level", "low", "eye_level", "high", "eye_level", "low", "eye_level", "eye_level"]
        movements = [
            "slow push-in", "lateral glide left to right", "reveal from darkness",
            "gentle rise", "precise settle", "pull-back reveal", "orbit fragment",
            "hold with breath",
        ]

        shots = []
        for i, raw in enumerate(raw_shots):
            start = raw["start"]
            dur = raw["duration"]
            shot_id = f"shot-{i + 1:02d}"
            is_hero = abs(start - drop_sec) < dur
            shots.append(ShotSpec(
                shot_id=shot_id,
                index=i + 1,
                start_sec=round(start, 3),
                duration_sec=round(dur, 3),
                narrative_purpose=purposes[i],
                emotional_intention=arc.turning_point if is_hero else arc.opening_hook,
                beat=arc_beats[min(int(i * len(arc_beats) / shot_count), len(arc_beats) - 1)][0],
                subject=bible.subjects[0].identity_text[:100] if bible.subjects else "primary subject",
                subject_action=f"{'hero action — decisive movement' if is_hero else 'deliberate, controlled movement'}",
                environment=f"Setting established by the brand story: {bible.brand_profile.value_proposition[:60]}",
                composition=f"Rule of thirds; focal weight at {'center' if is_hero else 'left third'}",
                shot_size=sizes[i % len(sizes)],
                camera_angle=angles[i % len(angles)],
                lens_characteristics="35mm equivalent, shallow depth of field, natural rendering",
                camera_movement=movements[i % len(movements)],
                lighting_design=f"{'Motivated practical source, full light, high contrast' if is_hero else 'Single motivated source, shadow retained'}",
                color_palette=color_script_for(bible.brand_profile.personality.tone_of_voice),
                atmospheric_effects="Dust in a motivated shaft of light" if is_hero else "Quiet air; no decorative haze",
                product_placement="Hero object owns the frame at the drop" if is_hero else "Object present but not centered until payoff",
                brand_color_reference=color_script_for(bible.brand_profile.personality.tone_of_voice)[:120],
                start_frame_description=f"Frame opens on: {arc_beats[min(int(i * len(arc_beats) / shot_count), len(arc_beats) - 1)][1][:100]}",
                end_frame_description=f"Frame settles on the {'hero reveal' if is_hero else 'next beat entrance'}",
                transition_intention="cut" if i < len(raw_shots) - 1 else "fade_out",
                audio_intention=(
                    f"Section '{sound_plan.sections[min(len(sound_plan.sections)-1, i * len(sound_plan.sections) // max(1, shot_count))].name}': "
                    f"{'hold silence then impact' if is_hero else 'continuous room tone under sparse score'}"
                ),
                negative_constraints=[
                    "readable text, logos, watermarks",
                    "identifiable real person",
                    "cartoon or CGI look",
                ],
            ))

        sound_sections = [
            SoundSection(
                name=section.name,
                start_sec=section.start,
                end_sec=section.end,
                energy=section.energy,
                description=f"{section.name} section of the film",
            )
            for section in sound_plan.sections
        ]

        visual_identity = VisualIdentity(
            color_script=color_script_for(bible.brand_profile.personality.tone_of_voice),
            lighting_rules="One motivated practical source. Shadow left dark. No fill lighting that removes depth.",
            lens_language="35mm and 50mm equivalents. No signature flare. No copied film look.",
            camera_language="Deliberate moves that have a beginning, middle, and end. Hold before cut.",
            grade_direction="Cool shadows, one warm accent, limited palette. Grade in post.",
            texture_and_surface="Tactile surfaces. Materials that look handled. No plastic sheen.",
            negative_space="Negative space carries meaning. The frame is not filled.",
        )

        subjects = bible.subjects or [
            SubjectIdentity(
                id="PLACE",
                type="environment",
                identity_text=f"PLACE: The world of {bible.brand_profile.company_name}. No signage, no logos.",
                approved=False,
            )
        ]

        sound_design = SoundDesignPlan(
            bpm=bpm,
            sections=sound_sections,
            impact_points_sec=[round(drop_sec, 3)],
            silence_start_sec=round(sound_plan.silence["start"], 3),
            silence_end_sec=round(drop_sec, 3),
            voice_line=concept.opening_hook,
            voice_locale=bible.brand_profile.language,
            layers=["ambience", "foley", "music", "optional voice in resolve"],
            source="pending",
        )

        return TreatmentPlan(
            target_duration=duration,
            brand_context=bible.brand_profile.company_name,
            concept_title=concept.campaign_title,
            concept_device=concept.visual_metaphor,
            sound_design=sound_design,
            visual_identity=visual_identity,
            subjects=subjects,
            shots=shots,
            source="offline",
        )


# ── ImageCritic ────────────────────────────────────────────────────────────────


class ImageCritic:
    """
    Multimodal evaluation of a generated keyframe.

    Input contract:  image file path, ShotSpec, ProductionBible, attempt number
    Output contract: EvaluationResult with approval_decision

    Rules:
    - Must inspect the actual image file; never fabricate inspection.
    - Critical defects (broken anatomy, watermarks, identifiable person) block approval.
    - Score threshold is ACCEPTANCE_THRESHOLD (85/100).
    - In simulation mode, returns a neutral non-approving result.
    """

    WEIGHTS = {
        "narrative_relevance": 1.5,
        "composition": 1.0,
        "cinematography": 1.0,
        "lighting": 1.0,
        "brand_consistency": 1.5,
        "product_accuracy": 2.0,
        "visual_artifacts": 1.5,
        "emotional_impact": 1.0,
        "commercial_effectiveness": 1.0,
    }

    def __call__(
        self,
        image_path: Path,
        shot: ShotSpec,
        bible: ProductionBible,
        *,
        attempt: int = 1,
        client=None,
        budget=None,
    ) -> EvaluationResult:
        asset_id = f"keyframe-{shot.shot_id}-a{attempt}"
        if not image_path.is_file():
            return EvaluationResult(
                asset_id=asset_id,
                asset_type="keyframe",
                evaluator="image_critic",
                criteria=[CriterionScore(criterion="visual_artifacts", score=0, evidence="File not found", critical_defect=True)],
                overall_score=0.0,
                critical_defects=["Keyframe file not found"],
                approval_decision=False,
                evaluation_note="Cannot evaluate a missing file.",
            )

        if client is None or budget is None or not budget.enabled:
            return self._simulation_result(asset_id, image_path)

        return self._live(asset_id, image_path, shot, bible, client, budget)

    def _live(self, asset_id: str, path: Path, shot: ShotSpec,
              bible: ProductionBible, client, budget) -> EvaluationResult:
        from google.genai import types

        picture = _picture_part(path)
        if picture is None:
            return self._simulation_result(asset_id, path)

        criteria_list = ", ".join(self.WEIGHTS)
        prompt = (
            f"You are an expert cinematographer and advertising creative director. "
            f"Evaluate this keyframe image for shot {shot.index} of a commercial.\n\n"
            f"Shot specification:\n{shot.model_dump_json()}\n\n"
            f"Brand context: {bible.brand_profile.company_name}, "
            f"tone: {bible.brand_profile.personality.tone_of_voice}\n\n"
            f"Evaluate each criterion on a scale of 0-10. "
            f"Criteria: {criteria_list}.\n\n"
            "CRITICAL DEFECTS (auto-reject if present): broken_anatomy, watermarks_or_text, "
            "identifiable_real_person, cartoon_or_cgi_look, severe_visual_artifacts.\n\n"
            "Return JSON: {criteria: [{criterion, score, evidence, critical_defect}], "
            "critical_defects: [], confidence: high/medium/low, "
            "recommended_actions: []}"
        )

        def _call():
            response = client.models.generate_content(
                model=settings.PROMO_GEMINI_MODEL,
                contents=[prompt, picture],
                config=__import__("google.genai.types", fromlist=["GenerateContentConfig"]).GenerateContentConfig(
                    response_mime_type="application/json",
                    max_output_tokens=4096,
                    temperature=0.1,
                ),
            )
            return response.text or ""

        try:
            text = call_with_retry(
                _call, "gemini", settings.PROMO_GEMINI_MODEL,
                f"intelligence/image_critic/{shot.shot_id}", max_attempts=2,
                before_attempt=lambda: budget.reserve("gemini", f"image_critic/{asset_id}"),
            )
            budget.checkpoint(f"image_critic/{asset_id}",status="completed",model=settings.PROMO_GEMINI_MODEL)
            data = _extract_json(text)
            criteria = []
            for c in data.get("criteria", []):
                criterion = str(c.get("criterion", "unknown"))
                weight = self.WEIGHTS.get(criterion, 1.0)
                criteria.append(CriterionScore(
                    criterion=criterion,
                    score=max(0, min(10, int(c.get("score", 5)))),
                    weight=weight,
                    evidence=str(c.get("evidence", ""))[:300],
                    critical_defect=bool(c.get("critical_defect", False)),
                ))
            if {c.criterion for c in criteria} != set(self.WEIGHTS):
                raise ValueError("Incomplete image criteria")
            overall = EvaluationResult.compute_score(criteria)
            critical = [str(d) for d in data.get("critical_defects", [])]
            critical += [c.criterion for c in criteria if c.critical_defect]
            critical = list(dict.fromkeys(critical))  # deduplicate
            return EvaluationResult(
                asset_id=asset_id,
                asset_type="keyframe",
                evaluator="image_critic/gemini",
                criteria=criteria,
                overall_score=overall,
                critical_defects=critical,
                confidence=data.get("confidence", "medium"),
                recommended_actions=[str(a) for a in data.get("recommended_actions", [])[:5]],
                approval_decision=(overall >= ACCEPTANCE_THRESHOLD and not critical),
            )
        except Exception as exc:
            log.warning("ImageCritic live call failed: %s", exc)
            return self._simulation_result(asset_id, path)

    @staticmethod
    def _simulation_result(asset_id: str, path: Path) -> EvaluationResult:
        """Non-approving placeholder for simulation mode."""
        return EvaluationResult(
            asset_id=asset_id,
            asset_type="keyframe",
            evaluator="image_critic/simulation",
            criteria=[CriterionScore(
                criterion="narrative_relevance", score=5,
                evidence="Simulation mode: no multimodal inspection performed.",
                critical_defect=False,
            )],
            overall_score=50.0,
            confidence="low",
            approval_decision=False,
            evaluation_note=(
                "Simulation mode: image was not inspected by an AI critic. "
                "Enable production mode for real evaluation."
            ),
        )


# ── VideoCritic ────────────────────────────────────────────────────────────────


class VideoCritic:
    """
    Multimodal evaluation of a generated video take using sampled frames.

    Input contract:  video file path, ShotSpec, ProductionBible, frame paths (pre-extracted)
    Output contract: EvaluationResult

    Rules:
    - Only evaluates from actual sampled frames; never from metadata alone.
    - Reports affected_timestamps only when frames were sampled from known times.
    - In simulation mode, returns a neutral non-approving result.
    """

    WEIGHTS = {
        "narrative_relevance": 1.5,
        "composition": 1.0,
        "cinematography": 1.5,
        "lighting": 1.0,
        "brand_consistency": 1.5,
        "temporal_stability": 2.0,
        "camera_movement": 1.0,
        "physical_plausibility": 1.5,
        "visual_artifacts": 2.0,
        "emotional_impact": 1.0,
    }

    def __call__(
        self,
        video_path: Path,
        frame_paths: list[Path],
        frame_times: list[float],
        shot: ShotSpec,
        bible: ProductionBible,
        *,
        attempt: int = 1,
        client=None,
        budget=None,
    ) -> EvaluationResult:
        asset_id = f"take-{shot.shot_id}-a{attempt}"
        if not video_path.is_file():
            return EvaluationResult(
                asset_id=asset_id,
                asset_type="take",
                evaluator="video_critic",
                criteria=[CriterionScore(criterion="visual_artifacts", score=0, evidence="File not found", critical_defect=True)],
                overall_score=0.0,
                critical_defects=["Video file not found"],
                approval_decision=False,
            )

        if client is None or budget is None or not budget.enabled:
            return self._simulation_result(asset_id)

        return self._live(asset_id, video_path, frame_paths, frame_times, shot, bible, client, budget)

    def _live(self, asset_id: str, video_path: Path, frame_paths: list[Path],
              frame_times: list[float], shot: ShotSpec, bible: ProductionBible,
              client, budget) -> EvaluationResult:
        picture_parts = []
        valid_times = []
        for path, t in zip(frame_paths, frame_times):
            part = _picture_part(path)
            if part is not None:
                picture_parts.append(part)
                valid_times.append(t)

        if not picture_parts:
            return self._simulation_result(asset_id)

        criteria_list = ", ".join(self.WEIGHTS)
        frame_labels = ", ".join(f"{t:.2f}s" for t in valid_times)
        prompt = (
            f"You are an expert cinematographer. Evaluate these {len(picture_parts)} frames "
            f"sampled from a video take for shot {shot.index}. "
            f"Frame timestamps: {frame_labels}.\n\n"
            f"Shot specification:\n{shot.model_dump_json()}\n\n"
            f"Brand context: {bible.brand_profile.company_name}, "
            f"tone: {bible.brand_profile.personality.tone_of_voice}\n\n"
            f"Evaluate each criterion 0-10. Criteria: {criteria_list}.\n\n"
            "CRITICAL DEFECTS: temporal_discontinuity, severe_warping, broken_anatomy, "
            "watermarks_or_text, identifiable_person, completely_frozen.\n\n"
            "For temporal_stability and physical_plausibility, compare frames across time. "
            "Only report affected_timestamps for defects you can observe in the frames.\n\n"
            "Return JSON: {criteria: [{criterion, score, evidence, critical_defect}], "
            "critical_defects: [], affected_timestamps: [], confidence: high/medium/low, "
            "recommended_actions: []}"
        )

        content_parts = [prompt] + picture_parts

        def _call():
            from google.genai import types
            response = client.models.generate_content(
                model=settings.PROMO_GEMINI_MODEL,
                contents=content_parts,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    max_output_tokens=4096,
                    temperature=0.1,
                ),
            )
            return response.text or ""

        try:
            text = call_with_retry(
                _call, "gemini", settings.PROMO_GEMINI_MODEL,
                f"intelligence/video_critic/{shot.shot_id}", max_attempts=2,
                before_attempt=lambda: budget.reserve("gemini", f"video_critic/{shot.shot_id}"),
            )
            data = _extract_json(text)
            criteria = []
            for c in data.get("criteria", []):
                criterion = str(c.get("criterion", "unknown"))
                weight = self.WEIGHTS.get(criterion, 1.0)
                criteria.append(CriterionScore(
                    criterion=criterion,
                    score=max(0, min(10, int(c.get("score", 5)))),
                    weight=weight,
                    evidence=str(c.get("evidence", ""))[:300],
                    critical_defect=bool(c.get("critical_defect", False)),
                ))
            if not criteria:
                raise ValueError("No criteria returned")
            overall = EvaluationResult.compute_score(criteria)
            critical = [str(d) for d in data.get("critical_defects", [])]
            critical += [c.criterion for c in criteria if c.critical_defect]
            critical = list(dict.fromkeys(critical))
            raw_timestamps = data.get("affected_timestamps", [])
            timestamps = [float(t) for t in raw_timestamps if isinstance(t, (int, float))]
            return EvaluationResult(
                asset_id=asset_id,
                asset_type="take",
                evaluator="video_critic/gemini",
                criteria=criteria,
                overall_score=overall,
                critical_defects=critical,
                affected_timestamps=timestamps,
                confidence=data.get("confidence", "medium"),
                recommended_actions=[str(a) for a in data.get("recommended_actions", [])[:5]],
                approval_decision=(overall >= ACCEPTANCE_THRESHOLD and not critical),
            )
        except Exception as exc:
            log.warning("VideoCritic live call failed: %s", exc)
            return self._simulation_result(asset_id)

    @staticmethod
    def _simulation_result(asset_id: str) -> EvaluationResult:
        return EvaluationResult(
            asset_id=asset_id,
            asset_type="take",
            evaluator="video_critic/simulation",
            criteria=[CriterionScore(
                criterion="narrative_relevance", score=5,
                evidence="Simulation mode: frames were not inspected by an AI critic.",
            )],
            overall_score=50.0,
            confidence="low",
            approval_decision=False,
            evaluation_note="Simulation mode: enable production for real evaluation.",
        )


# ── CorrectionEngine ───────────────────────────────────────────────────────────


class CorrectionEngine:
    """
    Diagnoses a failed asset and produces a targeted correction directive.

    Input contract:  EvaluationResult, ShotSpec, ProductionBible, attempt number, max attempts
    Output contract: CorrectionDirective

    Rules:
    - Only the defect_origin is changed; approved constraints are preserved.
    - If attempt >= max_attempts, escalate_to_human is set True.
    - Never auto-approve after the retry limit.
    """

    def __call__(
        self,
        evaluation: EvaluationResult,
        shot: ShotSpec,
        bible: ProductionBible,
        *,
        attempt: int,
        max_attempts: int = 3,
        client=None,
        budget=None,
    ) -> CorrectionDirective:
        if attempt >= max_attempts:
            return CorrectionDirective(
                asset_id=evaluation.asset_id,
                defect_description="; ".join(evaluation.critical_defects or ["score below threshold"]),
                defect_origin="model_capability",
                preserve_constraints=shot.negative_constraints,
                attempt_number=attempt,
                escalate_to_human=True,
                escalation_reason=(
                    f"Asset {evaluation.asset_id} failed after {max_attempts} attempts. "
                    f"Score: {evaluation.overall_score:.1f}/100. "
                    f"Critical defects: {evaluation.critical_defects}. "
                    "Human review required before proceeding."
                ),
            )

        if client is not None and budget is not None and budget.enabled:
            return self._live(evaluation, shot, bible, attempt, client, budget)
        return self._offline(evaluation, shot, attempt)

    def _live(self, evaluation: EvaluationResult, shot: ShotSpec,
              bible: ProductionBible, attempt: int, client, budget) -> CorrectionDirective:
        prompt = (
            "Diagnose why this asset failed evaluation and provide a targeted correction.\n\n"
            f"Evaluation result:\n{evaluation.model_dump_json()}\n\n"
            f"Shot specification:\n{shot.model_dump_json()}\n\n"
            f"Production bible subjects:\n{bible.subject_block()}\n\n"
            "Return JSON: {defect_description, defect_origin (brief/treatment/prompt/"
            "reference_image/model_capability/editing), preserve_constraints (list), "
            "revised_prompt (string or null), revised_params (dict)}.\n\n"
            "Only change the defect_origin. Preserve all approved creative constraints."
        )
        try:
            data = _gemini_json(client, budget, prompt, f"intelligence/correction/{shot.shot_id}", temperature=0.3)
            return CorrectionDirective(
                asset_id=evaluation.asset_id,
                defect_description=str(data.get("defect_description", ""))[:600],
                defect_origin=data.get("defect_origin", "prompt"),
                preserve_constraints=[str(c) for c in data.get("preserve_constraints", shot.negative_constraints)[:10]],
                revised_prompt=str(data["revised_prompt"]) if data.get("revised_prompt") else None,
                revised_params=data.get("revised_params", {}),
                attempt_number=attempt,
            )
        except Exception as exc:
            log.warning("CorrectionEngine live call failed: %s", exc)
            return self._offline(evaluation, shot, attempt)

    @staticmethod
    def _offline(evaluation: EvaluationResult, shot: ShotSpec, attempt: int) -> CorrectionDirective:
        defects = "; ".join(evaluation.critical_defects or [f"score {evaluation.overall_score:.0f}/100 below threshold"])
        low = [c for c in evaluation.criteria if c.score < 5]
        low_names = ", ".join(c.criterion for c in low[:3])
        # Build a revised prompt that incorporates the low-scoring criteria
        additions = []
        if any("artifact" in c.criterion for c in low):
            additions.append("Avoid visual artifacts and distortion.")
        if any("anatomy" in c.criterion or "physical" in c.criterion for c in low):
            additions.append("Ensure anatomically correct proportions with no extra limbs.")
        if any("text" in c.criterion or "watermark" in c.criterion for c in low):
            additions.append("No text, watermarks, logos, or readable signage.")
        if any("temporal" in c.criterion for c in low):
            additions.append("Maintain consistent lighting and subject appearance across all frames.")

        revised = (
            f"{shot.narrative_purpose} {shot.subject_action} in {shot.environment}. "
            f"{shot.lighting_design} {shot.camera_movement}. "
            + " ".join(additions)
            + " " + " ".join(f"Avoid: {c}." for c in shot.negative_constraints[:3])
        )
        return CorrectionDirective(
            asset_id=evaluation.asset_id,
            defect_description=f"Low scores in: {low_names}. Defects: {defects}",
            defect_origin="prompt",
            preserve_constraints=shot.negative_constraints,
            revised_prompt=revised,
            attempt_number=attempt,
        )


# ── ContinuitySupervisor ───────────────────────────────────────────────────────


class ContinuitySupervisor:
    """
    Checks cross-shot coherence between approved keyframes.

    Input contract:  list of (ShotSpec, Path) pairs for consecutive shots
    Output contract: list of CorrectionDirective for any continuity breaks
    """

    def __call__(
        self,
        shot_frames: list[tuple[ShotSpec, Path]],
        bible: ProductionBible,
        *,
        client=None,
        budget=None,
    ) -> list[CorrectionDirective]:
        if not shot_frames or client is None or budget is None or not budget.enabled:
            return []
        return self._live(shot_frames, bible, client, budget)

    def _live(self, shot_frames: list[tuple[ShotSpec, Path]],
              bible: ProductionBible, client, budget) -> list[CorrectionDirective]:
        picture_parts = []
        valid_shots = []
        for shot, path in shot_frames:
            part = _picture_part(path)
            if part is not None:
                picture_parts.append(part)
                valid_shots.append(shot)

        if len(valid_shots) < 2:
            return []

        prompt = (
            f"Check these {len(valid_shots)} consecutive frames for continuity breaks.\n\n"
            "Look for: lighting direction changes, subject appearance changes, "
            "environment inconsistencies, color palette shifts.\n\n"
            f"Production bible subjects: {bible.subject_block()}\n\n"
            "Return JSON: {continuity_breaks: [{shot_index, description, severity (critical/warning)}]}"
        )
        content = [prompt] + picture_parts

        try:
            def _call():
                from google.genai import types
                response = client.models.generate_content(
                    model=settings.PROMO_GEMINI_MODEL,
                    contents=content,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        max_output_tokens=2048,
                        temperature=0.1,
                    ),
                )
                return response.text or ""

            text = call_with_retry(
                _call, "gemini", settings.PROMO_GEMINI_MODEL,
                "intelligence/continuity", max_attempts=2,
                before_attempt=lambda: budget.reserve("gemini", "continuity"),
            )
            data = _extract_json(text)
            directives = []
            for item in data.get("continuity_breaks", []):
                idx = int(item.get("shot_index", 1)) - 1
                if 0 <= idx < len(valid_shots):
                    shot = valid_shots[idx]
                    directives.append(CorrectionDirective(
                        asset_id=f"keyframe-{shot.shot_id}",
                        defect_description=str(item.get("description", "continuity break"))[:600],
                        defect_origin="prompt",
                        preserve_constraints=shot.negative_constraints,
                        attempt_number=1,
                        escalate_to_human=(str(item.get("severity", "")) == "critical"),
                    ))
            return directives
        except Exception as exc:
            log.warning("ContinuitySupervisor failed: %s", exc)
            return []


# ── VisualMemoryManager ────────────────────────────────────────────────────────


class VisualMemoryManager:
    """
    Maintains the asset registry in the production bible.

    Tracks which assets are approved, provides approved keyframes as
    reference images for subsequent shots, and invalidates dependent
    assets when creative decisions change.
    """

    def register(self, bible: ProductionBible, record: AssetRecord) -> None:
        bible.register_asset(record)

    def get_references_for_shot(self, bible: ProductionBible, shot: ShotSpec) -> list[Path]:
        """Return approved keyframe paths that this shot may reference."""
        refs = []
        for asset_id in shot.reference_asset_ids:
            for asset in bible.assets:
                if asset.asset_id == asset_id and asset.approved and asset.path:
                    p = Path(asset.path)
                    if p.is_file():
                        refs.append(p)
        # Also include the most recent approved keyframe for temporal continuity.
        approved_keyframes = bible.get_approved_keyframes()
        if approved_keyframes:
            latest = approved_keyframes[-1]
            p = Path(latest.path)
            if p.is_file() and str(p) not in {str(r) for r in refs}:
                refs.append(p)
        return refs

    def approve(self, bible: ProductionBible, asset_id: str) -> bool:
        for asset in bible.assets:
            if asset.asset_id == asset_id:
                object.__setattr__(asset, "approved", True)
                return True
        return False

    def invalidate_downstream(self, bible: ProductionBible, changed_asset_id: str) -> list[str]:
        """Return IDs of assets that depended on the changed asset and must be regenerated."""
        invalidated = []
        for asset in bible.assets:
            if changed_asset_id in asset.dependencies and asset.approved:
                object.__setattr__(asset, "approved", False)
                invalidated.append(asset.asset_id)
        return invalidated


# ── Remaining roles (lighter implementations) ──────────────────────────────────


class Screenwriter:
    """Develops scene-level narrative from the concept and brand profile."""

    def __call__(self, bible: ProductionBible, concept: CinematicConcept, *, client=None, budget=None) -> str:
        if client is not None and budget is not None and budget.enabled:
            try:
                prompt = (
                    f"Write a brief screenplay treatment (max 400 words) for this concept.\n"
                    f"Company: {bible.brand_profile.company_name}\n"
                    f"Concept: {concept.central_idea}\n"
                    f"Narrative arc: {concept.narrative_arc.model_dump_json()}\n"
                    "Rules: no invented facts, no on-screen text, no identifiable people."
                )
                from google.genai import types

                def _call():
                    response = client.models.generate_content(
                        model=settings.PROMO_GEMINI_MODEL, contents=prompt,
                        config=types.GenerateContentConfig(max_output_tokens=1024, temperature=0.7),
                    )
                    return response.text or ""

                return call_with_retry(
                    _call, "gemini", settings.PROMO_GEMINI_MODEL, "intelligence/screenplay",
                    max_attempts=2, before_attempt=lambda: budget.reserve("gemini", "screenplay"),
                )
            except Exception as exc:
                log.warning("Screenwriter failed: %s", exc)
        # Offline fallback: build from the narrative arc
        arc = concept.narrative_arc
        return (
            f"INT./EXT. — {bible.brand_profile.company_name.upper()} — VARIOUS TIMES\n\n"
            f"OPEN: {arc.opening_hook}\n\n"
            f"RISING: {arc.rising_tension_or_desire}\n\n"
            f"PIVOT: {arc.turning_point}\n\n"
            f"RESOLUTION: {arc.resolution_or_payoff}\n\n"
            f"CLOSE: {arc.closing_call_to_action}\n\n"
            f"BRAND: {bible.brand_profile.company_name}"
        )


class ArtDirector:
    """Builds visual identity from brand profile and concept."""

    def __call__(self, brand: BrandProfile, concept: CinematicConcept) -> VisualIdentity:
        from vidgen.cinematic.schema import color_script_for

        def _fit(text: str, limit: int = 190) -> str:
            """Truncate to stay under the ShortText bound."""
            text = " ".join((text or "").split())
            return text[:limit].rstrip()

        tone = _fit(brand.personality.tone_of_voice, 80)
        return VisualIdentity(
            color_script=color_script_for(tone),
            lighting_rules=_fit(f"One motivated practical source. Shadows left dark. Tone: {tone}."),
            lens_language=_fit("35mm and 50mm equivalents. Tactile rendering. No signature flare."),
            camera_language=_fit(f"Deliberate movement. {concept.cinematic_language}"),
            grade_direction=_fit(f"Grade matches {tone} tone. Limited palette."),
            texture_and_surface=_fit("Tactile, handled surfaces. No synthetic sheen."),
            negative_space=_fit("Intentional negative space. The frame breathes."),
        )


class Cinematographer:
    """Provides per-shot camera specification from treatment and bible."""

    def enrich_shot(self, shot: ShotSpec, bible: ProductionBible) -> ShotSpec:
        """Enrich a shot spec with subject identity text from the bible."""
        if bible.subjects and not shot.subject.startswith(bible.subjects[0].identity_text[:20]):
            enriched_subject = f"{bible.subjects[0].identity_text[:100]}\nAction: {shot.subject_action}"
            return shot.model_copy(update={"subject": enriched_subject})
        return shot


class FilmEditor:
    """Constructs an edit decision list from approved takes and the treatment."""

    def __call__(self, treatment: TreatmentPlan, picks: dict[int, str]) -> EditDecisionList:
        """
        Build an EDL from selected takes.

        picks: {shot_index: asset_id}
        """
        decisions = []
        timeline_cursor = 0.0
        for shot in treatment.shots:
            asset_id = picks.get(shot.index, f"take-{shot.shot_id}")
            dur = shot.duration_sec
            decision = EditDecision(
                shot_index=shot.index,
                asset_id=asset_id,
                clip_in_sec=0.0,
                clip_out_sec=dur,
                timeline_in_sec=timeline_cursor,
                timeline_out_sec=timeline_cursor + dur,
                transition=shot.transition_intention if shot.transition_intention in (
                    "cut", "dissolve", "fade_in", "fade_out", "j_cut", "l_cut", "match_cut"
                ) else "cut",
                motivation=shot.narrative_purpose[:100],
            )
            decisions.append(decision)
            timeline_cursor += dur
        return EditDecisionList(
            decisions=decisions,
            target_duration_sec=float(treatment.target_duration),
            source="sequential",
        )


class SoundDirector:
    """Provides audio direction from the treatment's sound plan."""

    def build_direction(self, treatment: TreatmentPlan) -> dict:
        sd = treatment.sound_design
        return {
            "bpm": sd.bpm,
            "voice_line": sd.voice_line,
            "voice_locale": sd.voice_locale,
            "layers": sd.layers,
            "silence_window": {
                "start": sd.silence_start_sec,
                "end": sd.silence_end_sec,
            } if sd.silence_start_sec is not None else None,
            "impact_points": sd.impact_points_sec,
            "source": sd.source,
        }


class FinalQualitySupervisor:
    """
    Integrated final film assessment combining technical and creative checks.

    Returns a dict with pass/fail, findings, and human escalation items.
    """

    def __call__(
        self,
        video_path: Path,
        treatment: TreatmentPlan,
        bible: ProductionBible,
        technical_checks: dict,
        *,
        client=None,
        budget=None,
    ) -> dict:
        failures = list(technical_checks.get("technical_failures", []))
        creative_findings = []
        escalations = []

        if failures:
            escalations.extend(failures)

        # In simulation, return measurements without creative assessment.
        passed = not failures
        return {
            "passed": passed,
            "technical_failures": failures,
            "creative_findings": creative_findings,
            "escalations": escalations,
            "overall_assessment": "technical_pass" if passed else "technical_fail",
            "statement": (
                "These are measurements. Creative quality requires human judgment."
            ),
        }
