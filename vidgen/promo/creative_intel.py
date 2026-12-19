"""
Commercial creative intelligence roles for promo pipeline.

These roles specialize in short-form advertisement creation with
focus on concept generation, visual development, and commercial quality.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from google.genai import types
from pydantic import ValidationError

from vidgen.cinematic.intelligence.models import (
    BrandProfile,
    CommercialConcept,
    CommercialConceptScore,
    CommercialConceptSet,
    VisualDevelopment,
    VisualPrompt,
)
from vidgen.config import settings
from vidgen.utils.retry import call_with_retry
from vidgen.utils.gemini_schema import simplify_schema_for_gemini, parse_gemini_response

log = logging.getLogger(__name__)


class CommercialCreativeDirector:
    """Generates multiple commercial concepts and autonomously selects the strongest.
    
    Unlike cinematic Creative Director (exploratory, artistic), this role focuses on
    immediately producible advertising concepts with clear ROI potential.
    """
    
    def __init__(self, client, budget):
        self.client = client
        self.budget = budget
    
    def __call__(
        self,
        brief: dict[str, Any],
        brand_profile: BrandProfile,
        duration: int,
        voice_enabled: bool,
        num_concepts: int = 3,
    ) -> CommercialConceptSet:
        """Generate N concepts, evaluate each, and select the best autonomously.
        
        Args:
            brief: Brief dictionary with business_name, product_or_service, offer, etc.
            brand_profile: Brand analysis from BrandAnalyst
            duration: Commercial duration in seconds (15 or 30)
            voice_enabled: Whether voiceover is used
            num_concepts: Number of concepts to generate (3-5)
            
        Returns:
            CommercialConceptSet with concepts, scores, and selected_index
        """
        if not self.budget.enabled:
            return self._offline_concepts(brief, brand_profile, duration, voice_enabled, num_concepts)
        
        # Build instruction for concept generation
        audience = brand_profile.audience
        personality = brand_profile.personality
        
        pains = "; ".join(audience.primary_pain_points[:3]) if audience.primary_pain_points else "unknown"
        desires = "; ".join(audience.primary_desires[:3]) if audience.primary_desires else "unknown"
        triggers = "; ".join(audience.emotional_triggers[:3]) if audience.emotional_triggers else "unknown"
        adjectives = ", ".join(personality.adjectives[:4]) if personality.adjectives else "professional"
        
        shot_count = 14 if duration == 30 else 8
        voice_mode = "voiceover + music" if voice_enabled else "music-only with kinetic text"
        
        instruction = f"""
You are a Creative Director for a {duration}-second commercial advertisement.

BRIEF:
- Business: {brief.get('business_name', 'Unknown')}
- Product/Service: {brief.get('product_or_service', 'Unknown')}
- Offer: {brief.get('offer', 'Unknown')}
- Target Audience: {brand_profile.audience.primary_segment}
- Brand Personality: {adjectives}
- Tone: {brief.get('tone', 'professional')}

AUDIENCE INTELLIGENCE:
- Pain Points: {pains}
- Desires: {desires}
- Emotional Triggers: {triggers}

CONSTRAINTS:
- Duration: {duration} seconds (~{shot_count} shots)
- Audio: {voice_mode}
- Must be producible with AI image/video generation (no live actors, no complex VFX)

TASK:
Generate {num_concepts} DISTINCT commercial concepts. Each concept must:
1. Have a clear narrative strategy (NOT just "product showcase with different angles")
2. Target a specific emotional trigger from the audience intelligence
3. Have visual variety across shots (NOT just the same product image with different camera moves)
4. Be immediately producible (no impossible requirements)
5. Be ORIGINAL (not a generic template used by every brand)

For EACH concept, describe:
- title: Memorable 3-6 word name
- logline: One-sentence summary
- narrative_strategy: How the story unfolds (e.g., "problem → solution with before/after contrast")
- emotional_core: Primary emotion to evoke (choose from audience triggers)
- visual_style: Overall aesthetic (e.g., "cinematic product photography", "documentary realism", "stylized motion graphics")
- shots_summary: List of {shot_count} brief shot DESCRIPTIONS (what we SEE, not camera motion)
  Example for coffee shop: ["Empty storefront at dawn", "Barista unlocking door", "Coffee beans being poured", ...]
  BAD example: ["Push in on storefront", "Pan right across counter", "Zoom on beans"]
- brand_fit_rationale: Why this is authentic to THIS brand (not generic)
- differentiation: What makes this concept fresh and original
- production_notes: Key visual/audio requirements

After generating all {num_concepts} concepts, evaluate each on these dimensions (1-10 scale):
- originality: Is this creatively fresh, or a tired template?
- audience_relevance: Does it speak to their actual pains/desires?
- emotional_impact: Will it evoke strong emotion?
- storytelling_clarity: Is the narrative clear and compelling?
- brand_authenticity: Does it feel true to this brand?
- production_feasibility: Can we actually make this with Imagen/Veo?
- commercial_appeal: Would this work as a REAL paid ad?

Then SELECT the strongest concept (highest total score, with originality and audience_relevance weighted heavily).

Return JSON matching CommercialConceptSet schema:
{{
  "concepts": [<CommercialConcept>, ...],
  "scores": [<CommercialConceptScore>, ...],
  "selected_index": <0-based index of best concept>,
  "selection_rationale": "<why this concept is strongest>"
}}
"""
        
        try:
            
            # Use Gemini-compatible schema (inline $ref)
            # CommercialConceptSet works reliably with structured output
            schema = simplify_schema_for_gemini(CommercialConceptSet.model_json_schema())
            
            response = call_with_retry(
                lambda: self.client.models.generate_content(
                    model=settings.PROMO_GEMINI_MODEL,
                    contents=instruction,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_json_schema=schema,
                        max_output_tokens=8192,
                        temperature=0.8,  # Higher temp for creative generation
                    ),
                ),
                "gemini",
                settings.PROMO_GEMINI_MODEL,
                "commercial_creative_director",
                before_attempt=lambda: self.budget.reserve("gemini", "commercial_creative_director"),
                max_attempts=2,
            )
            
            # Parse and validate response with repair if needed
            concept_set = parse_gemini_response(
                response.text,
                CommercialConceptSet,
                allow_repair=True
            )
            
            if len(concept_set.concepts) != num_concepts or len(concept_set.scores) != num_concepts:
                raise ValueError("concept and score counts must match")
            if not 0 <= concept_set.selected_index < num_concepts:
                raise ValueError("selected concept index is invalid")
            if len({c.narrative_strategy.casefold() for c in concept_set.concepts}) != num_concepts:
                raise ValueError("duplicate concept strategies")
            log.info(f"Creative Director selected concept: '{concept_set.selected_concept.title}' "
                    f"(score: {concept_set.selected_score.total_score}/70)")
            
            return concept_set
            
        except (ValidationError, json.JSONDecodeError, KeyError) as exc:
            raise ValueError("commercial concept generation failed validation") from exc
    
    def _offline_concepts(
        self,
        brief: dict[str, Any],
        brand_profile: BrandProfile,
        duration: int,
        voice_enabled: bool,
        num_concepts: int,
    ) -> CommercialConceptSet:
        """Deterministic fallback concepts when Gemini unavailable."""
        business = brief.get("business_name", "this business")
        product = brief.get("product_or_service", "our product")
        
        shot_count = 14 if duration == 30 else 8
        
        # Concept 1: Problem/Solution
        concept1 = CommercialConcept(
            title="From Problem to Possibility",
            logline=f"Show the audience's daily struggle, then reveal how {business} solves it.",
            narrative_strategy="problem/solution with emotional before/after",
            emotional_core="relief",
            visual_style="documentary realism with cinematic lighting",
            shots_summary=[
                "Person frustrated at desk" if i == 0 else
                f"Product in action solving problem ({i-1})" if i < shot_count - 2 else
                "Happy person with results" if i == shot_count - 2 else
                "Brand logo and CTA"
                for i in range(shot_count)
            ],
            brand_fit_rationale=f"{business} solves a real problem for {brand_profile.audience.primary_segment}",
            differentiation="Focuses on authentic emotional journey, not just product features",
            production_notes="Requires human subjects showing emotion; consider illustration if photos unavailable",
        )
        
        # Concept 2: Product Showcase
        concept2 = CommercialConcept(
            title="Beautifully Simple",
            logline=f"Elegant product photography showcasing {product} with premium aesthetic.",
            narrative_strategy="visual exploration with kinetic typography",
            emotional_core="aspiration",
            visual_style="high-end product photography with dramatic lighting",
            shots_summary=[
                "Product hero shot" if i == 0 else
                f"Product detail {i}" if i < shot_count - 2 else
                "Product in context" if i == shot_count - 2 else
                "Brand logo and CTA"
                for i in range(shot_count)
            ],
            brand_fit_rationale=f"Premium visual treatment matches {brand_profile.personality.adjectives[0] if brand_profile.personality.adjectives else 'sophisticated'} brand personality",
            differentiation="Focus on craft and detail rather than generic feature list",
            production_notes="Requires high-quality product photography; Imagen can generate if unavailable",
        )
        
        # Concept 3: Lifestyle Integration
        concept3 = CommercialConcept(
            title="Your Daily Upgrade",
            logline=f"See how {business} fits seamlessly into an aspirational lifestyle.",
            narrative_strategy="day-in-the-life storytelling",
            emotional_core="aspiration",
            visual_style="lifestyle photography with natural light",
            shots_summary=[
                "Morning routine begins" if i == 0 else
                f"Product integrated into daily moment {i}" if i < shot_count - 2 else
                "Evening satisfaction" if i == shot_count - 2 else
                "Brand logo and CTA"
                for i in range(shot_count)
            ],
            brand_fit_rationale=f"Shows product value in context of {brand_profile.audience.primary_segment} daily life",
            differentiation="Authentic lifestyle moments instead of staged product demos",
            production_notes="Requires lifestyle photography; can use Imagen to generate contextual scenes",
        )
        
        concepts = [concept1, concept2, concept3][:num_concepts]
        
        # Score offline concepts (conservative scores)
        scores = [
            CommercialConceptScore(
                originality=6,
                audience_relevance=7,
                emotional_impact=7,
                storytelling_clarity=8,
                brand_authenticity=7,
                production_feasibility=8,
                commercial_appeal=7,
                total_score=50,
                rationale="Problem/solution is proven format with strong emotional arc",
            ),
            CommercialConceptScore(
                originality=5,
                audience_relevance=6,
                emotional_impact=6,
                storytelling_clarity=7,
                brand_authenticity=8,
                production_feasibility=9,
                commercial_appeal=7,
                total_score=48,
                rationale="Classic product showcase; safe but less emotionally compelling",
            ),
            CommercialConceptScore(
                originality=7,
                audience_relevance=8,
                emotional_impact=7,
                storytelling_clarity=7,
                brand_authenticity=8,
                production_feasibility=7,
                commercial_appeal=8,
                total_score=52,
                rationale="Lifestyle integration shows product value in authentic context",
            ),
        ][:num_concepts]
        
        # Select highest-scoring concept (default: lifestyle integration if 3 concepts)
        selected_index = max(range(len(scores)), key=lambda i: scores[i].total_score)
        
        return CommercialConceptSet(
            concepts=concepts,
            scores=scores,
            selected_index=selected_index,
            selection_rationale=f"Offline fallback: selected concept with highest feasibility score ({scores[selected_index].total_score}/70)",
        )


class VisualDeveloper:
    """Generates shot-specific visual prompts for Imagen keyframe creation.
    
    Takes a commercial concept and creates detailed scene descriptions
    with narrative progression, ensuring visual consistency and storytelling.
    """
    
    def __init__(self, client, budget):
        self.client = client
        self.budget = budget
    
    def __call__(
        self,
        concept: CommercialConcept,
        brand_profile: BrandProfile,
        duration: int,
        storyboard: dict[str, Any] | None = None,
    ) -> VisualDevelopment:
        """Generate shot-by-shot visual prompts for Imagen.
        
        Args:
            concept: Selected commercial concept from Creative Director
            brand_profile: Brand analysis
            duration: Commercial duration
            storyboard: Optional existing storyboard structure (shot beats, durations)
            
        Returns:
            VisualDevelopment with shot-specific Imagen prompts
        """
        if not self.budget.enabled:
            return self._offline_visual_development(concept, brand_profile, duration, storyboard)
        
        shot_count = len(storyboard["shots"]) if storyboard else (14 if duration == 30 else 8)
        
        # Extract brand colors
        colors = brand_profile.brand_colors if hasattr(brand_profile, "brand_colors") else {}
        primary = colors.get("primary", "#000000")
        secondary = colors.get("secondary", "#666666")
        accent = colors.get("accent", "#0099ff")
        
        instruction = f"""
You are a Visual Developer for a commercial advertisement.

CREATIVE CONCEPT:
Title: {concept.title}
Logline: {concept.logline}
Narrative Strategy: {concept.narrative_strategy}
Emotional Core: {concept.emotional_core}
Visual Style: {concept.visual_style}

BRAND:
- Personality: {", ".join(brand_profile.personality.adjectives[:4])}
- Primary Color: {primary}
- Secondary Color: {secondary}
- Accent Color: {accent}

SHOT STRUCTURE:
You need to create {shot_count} shots with these narrative beats:
{json.dumps(concept.shots_summary[:shot_count], indent=2)}

TASK:
For EACH of the {shot_count} shots, create a detailed visual prompt for Imagen generation.

Each shot must include:
- shot_number: 1 to {shot_count}
- beat: narrative beat (hook, problem, solution, proof, cta)
- subject: What is the primary subject? (person, object, environment, product, etc.)
- composition: How is it framed? (close-up, medium shot, wide angle, overhead, etc.)
- lighting: What lighting creates the mood? (natural daylight, dramatic side light, neon glow, etc.)
- color_palette: Dominant colors (use brand colors: {primary}, {secondary}, {accent})
- mood: Emotional tone (matches concept emotional_core: {concept.emotional_core})
- narrative_purpose: Why does this shot exist in the story?
- full_prompt: Complete Imagen prompt optimized for commercial photography style

CRITICAL RULES:
1. Each shot must have a DISTINCT subject (no "product on table" repeated 8 times)
2. Visual progression must tell the story (not just random product angles)
3. Lighting and color palette should be CONSISTENT across shots (brand identity)
4. NO text, logos, or captions in image prompts (we add those in post)
5. Use commercial editorial photography language (crisp, professional, premium quality)

Example of GOOD visual progression (coffee shop):
Shot 1: "Empty storefront at dawn, warm interior lights glowing through windows"
Shot 2: "Barista's hands unlocking vintage door, morning light streaming in"
Shot 3: "Close-up of coffee beans pouring into grinder, shallow depth of field"
Shot 4: "Steam rising from espresso machine, backlit with golden hour light"
...

Example of BAD progression (what to avoid):
Shot 1: "Product on white background"
Shot 2: "Same product from different angle"
Shot 3: "Same product with different lighting"
...

Return JSON matching VisualDevelopment schema.
"""
        
        try:
            max_attempts = 3
            last_error = None
            
            for attempt in range(max_attempts):
                try:
                    
                    # Describe expected JSON structure explicitly (Gemini schema bug workaround)
                    json_structure = """
Return JSON object with these fields:
{
  "concept_title": string,
  "visual_style": string,
  "color_palette": string,
  "lighting_direction": string,
  "visual_progression": string (max 200 chars),
  "shots": array of shot objects with fields:
    - shot_number: integer 1-24
    - beat: string (hook/problem/solution/proof/cta)
    - subject: string (max 80 chars)
    - composition: string (max 80 chars)
    - lighting: string (max 100 chars)
    - color_palette: string (max 80 chars)
    - mood: string (max 50 chars)
    - narrative_purpose: string (max 120 chars)
    - full_prompt: string (max 450 chars, commercial photography prompt for Imagen)
  "consistency_notes": string (max 200 chars)
}
"""
                    
                    prompt_parts = [instruction + "\n\n" + json_structure]
                    
                    # Add length constraint reminder on retry
                    if attempt > 0:
                        prompt_parts.append(
                            "\n\n⚠️ PREVIOUS RESPONSE EXCEEDED LENGTH LIMITS. "
                            "CRITICAL: narrative_purpose MAX 120 chars, consistency_notes MAX 200 chars. "
                            "Be CONCISE."
                        )
                    
                    response = call_with_retry(
                        lambda: self.client.models.generate_content(
                            model=settings.PROMO_GEMINI_MODEL,
                            contents="".join(prompt_parts),
                            config=types.GenerateContentConfig(
                                response_mime_type="application/json",
                                max_output_tokens=8192,
                                temperature=0.6,
                            ),
                        ),
                        "gemini",
                        settings.PROMO_GEMINI_MODEL,
                        "visual_developer",
                        before_attempt=lambda: self.budget.reserve("gemini", "visual_developer"),
                        max_attempts=2,
                    )
                    
                    # Parse and validate response with repair if needed
                    visual_dev = parse_gemini_response(
                        response.text,
                        VisualDevelopment,
                        allow_repair=True
                    )
                    
                    # Validate shot count
                    if len(visual_dev.shots) != shot_count:
                        log.warning(f"Requested {shot_count} shots, got {len(visual_dev.shots)}")
                    
                    log.info(f"Visual Developer created {len(visual_dev.shots)} unique shot prompts")
                    
                    return visual_dev
                    
                except ValidationError as exc:
                    last_error = exc
                    # Check if only string_too_long errors
                    string_errors = [e for e in exc.errors() if e['type'] == 'string_too_long']
                    if string_errors and attempt < max_attempts - 1:
                        log.warning(f"Visual Developer length violations (attempt {attempt + 1}/{max_attempts}), retrying...")
                        
                        # Build specific feedback for each field
                        length_feedback = "\n\n❌ PREVIOUS RESPONSE EXCEEDED LENGTH LIMITS:\n"
                        for err in string_errors[:5]:
                            field = '.'.join(str(x) for x in err['loc'])
                            current_len = len(err.get('input', ''))
                            max_len = err.get('ctx', {}).get('max_length')
                            length_feedback += f"  - {field}: {current_len} chars (MAX {max_len} chars) - SHORTEN THIS FIELD\n"
                        length_feedback += "\nGenerate a NEW response with ALL fields under their limits.\n"
                        
                        # Add to prompt for retry
                        prompt_parts.append(length_feedback)
                        continue
                    else:
                        raise
            
            if last_error:
                raise last_error
            
        except (ValidationError, json.JSONDecodeError, KeyError) as exc:
            log.error(f"Visual Developer generation failed: {type(exc).__name__}: {exc}")
            
            # In production mode, FAIL instead of using offline fallback
            if settings.FILM_MODE == "production" and settings.ALLOW_REAL_GENERATION:
                raise RuntimeError(
                    f"Visual Developer failed in production mode after {max_attempts} attempts: {exc}"
                ) from exc
            
            # Simulation mode: use offline fallback
            log.warning("Using offline visual development fallback (simulation mode only)")
            return self._offline_visual_development(concept, brand_profile, duration, storyboard)
    
    def _offline_visual_development(
        self,
        concept: CommercialConcept,
        brand_profile: BrandProfile,
        duration: int,
        storyboard: dict[str, Any] | None,
    ) -> VisualDevelopment:
        """Deterministic fallback visual development."""
        shot_count = len(storyboard["shots"]) if storyboard else (14 if duration == 30 else 8)
        
        colors = brand_profile.brand_colors if hasattr(brand_profile, "brand_colors") else {}
        primary = colors.get("primary", "#000000")
        accent = colors.get("accent", "#0099ff")
        
        # Generate basic shot prompts
        shots = []
        for i in range(shot_count):
            if i == 0:
                beat = "hook"
                subject = "Opening establishing shot"
            elif i < shot_count // 3:
                beat = "problem"
                subject = f"Problem visualization {i}"
            elif i < 2 * shot_count // 3:
                beat = "solution"
                subject = f"Solution demonstration {i - shot_count // 3}"
            elif i < shot_count - 1:
                beat = "proof"
                subject = f"Results showcase {i - 2 * shot_count // 3}"
            else:
                beat = "cta"
                subject = "Brand end card"
            
            full_prompt = (
                f"Commercial editorial photography. {subject}. "
                f"{concept.visual_style}. Sophisticated lighting. "
                f"Color palette: {primary}, {accent}. "
                f"No text, logos, or captions."
            )
            
            # Truncate narrative_purpose to max 120 chars
            shot_summary = concept.shots_summary[i] if i < len(concept.shots_summary) else 'transition'
            narrative_purpose = f"{beat} beat: {shot_summary}"
            if len(narrative_purpose) > 120:
                narrative_purpose = narrative_purpose[:117] + "..."
            
            shots.append(VisualPrompt(
                shot_number=i + 1,
                beat=beat,
                subject=subject,
                composition="medium shot" if i < shot_count - 1 else "wide frame",
                lighting="natural dramatic lighting",
                color_palette=f"{primary}, {accent}",
                mood=concept.emotional_core,
                narrative_purpose=narrative_purpose,
                full_prompt=full_prompt,
            ))
        
        return VisualDevelopment(
            concept_title=concept.title,
            visual_style=concept.visual_style,
            color_palette=f"{primary}, {accent}",
            lighting_direction="Consistent dramatic lighting with natural falloff",
            visual_progression=f"Offline fallback: {concept.narrative_strategy} progression",
            shots=shots,
            consistency_notes="Offline mode: basic visual templates applied",
        )
