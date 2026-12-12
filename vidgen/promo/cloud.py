"""Paid integrations. Budget reservations run inside the shared retry wrapper."""
from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

from PIL import Image
from google import genai
from google.genai import types
from pydantic import ValidationError

from vidgen.config import settings
from vidgen.providers.video import VeoVideoGenerator
from vidgen.utils.retry import call_with_retry
from vidgen.utils.gemini_schema import parse_gemini_response

from .budget import Budget
from .brief import Brief
from .qa import Review, valid_scores
from .storyboard import Shot, Storyboard

IMAGE_RULES = (
    "Commercial editorial photography, natural textures and realistic light, crisp subject detail. "
    "Keep the primary subject central with room for portrait, square and landscape crops. "
    "Use blank surfaces and unbranded props. Exclude all lettering, captions, graphics, "
    "logos, signs, prices, numbers, addresses and watermarks."
)
MOTION = {
    "push_in": "a dynamic smooth push-in", "pull_back": "a smooth pull-back",
    "pan_left": "a crisp leftward camera glide", "pan_right": "a crisp rightward camera glide",
    "steam": "naturally rising steam with subtle camera drift", "light_sweep": "natural shifting light with gentle camera motion",
    "whip_pan": "an energetic lateral camera sweep", "static": "a subtle handheld camera drift",
}


class Cloud:
    def __init__(self, budget: Budget, storage):
        self.budget = budget
        self.storage = storage
        self.client = self._client(settings.PROMO_GEMINI_LOCATION)
        self.imagen_client = None
        self.video = None

    @staticmethod
    def _client(location):
        return genai.Client(
            vertexai=True, project=settings.GOOGLE_CLOUD_PROJECT, location=location,
            http_options=types.HttpOptions(timeout=120_000, retry_options=types.HttpRetryOptions(attempts=1)),
        )

    def _json(self, parts, schema: type, operation: str) -> dict:
        # Use Gemini structured output with explicit schema
        # Build JSON schema from Pydantic model
        from vidgen.utils.gemini_schema import simplify_schema_for_gemini
        
        json_schema = simplify_schema_for_gemini(schema.model_json_schema())
        
        max_generation_attempts = 3
        last_error = None
        
        for attempt in range(max_generation_attempts):
            try:
                response = call_with_retry(
                    lambda: self.client.models.generate_content(
                        model=settings.PROMO_GEMINI_MODEL, contents=parts,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=json_schema,
                            max_output_tokens=6144,
                            temperature=0.3,
                        ),
                    ),
                    "gemini", settings.PROMO_GEMINI_MODEL, operation, max_attempts=2,
                    before_attempt=lambda: self.budget.reserve("gemini", operation),
                )
                
                # Parse with minimal mechanical repair only
                result = parse_gemini_response(
                    response.text,
                    schema,
                    allow_repair=True
                )
                
                return result.model_dump()
                
            except json.JSONDecodeError as exc:
                last_error = exc
                if attempt < max_generation_attempts - 1:
                    import logging
                    log = logging.getLogger(__name__)
                    log.warning(f"Malformed JSON (attempt {attempt + 1}/{max_generation_attempts}), retrying...")
                    continue
                else:
                    raise
            except ValidationError as exc:
                last_error = exc
                
                # Check if errors are only string_too_long
                string_errors = [e for e in exc.errors() if e['type'] == 'string_too_long']
                if string_errors and len(string_errors) == len(exc.errors()) and attempt < max_generation_attempts - 1:
                    # Re-prompt with length constraints
                    import logging
                    log = logging.getLogger(__name__)
                    log.warning(f"String length violations, re-prompting with constraints...")
                    
                    constraint_msg = "\n\nIMPORTANT LENGTH CONSTRAINTS:\n"
                    for err in string_errors[:3]:
                        field = '.'.join(str(x) for x in err['loc'])
                        max_len = err['ctx']['max_length']
                        constraint_msg += f"- {field}: MAXIMUM {max_len} characters (you exceeded this)\n"
                    
                    # Add constraint message to prompt
                    if isinstance(parts, list):
                        parts = parts + [constraint_msg]
                    else:
                        parts = [parts, constraint_msg]
                    continue
                
                if attempt < max_generation_attempts - 1:
                    import logging
                    log = logging.getLogger(__name__)
                    log.warning(f"Validation failed (attempt {attempt + 1}/{max_generation_attempts}), retrying...")
                    continue
                else:
                    # In production, FAIL - no silent fallback
                    raise
        
        raise last_error if last_error else RuntimeError("JSON generation failed")

    @staticmethod
    def _picture(path: Path):
        with Image.open(path) as image:
            thumb = image.convert("RGB")
            thumb.thumbnail((800, 800))
            buffer = BytesIO()
            thumb.save(buffer, "JPEG", quality=85)
        return types.Part.from_bytes(data=buffer.getvalue(), mime_type="image/jpeg")

    def plan(self, brief: Brief, images: tuple[Path, ...], posters: tuple[Path, ...],
             brand_context: dict | None = None,
             creative_concept: Any | None = None,
             visual_plan: Any | None = None) -> Storyboard:
        facts = brief.model_dump(exclude={"logo", "images", "clips"})
        min_cuts = 12 if brief.duration == 30 else 6
        voice_rule = (
            "Write natural, conversational spoken English with contractions, short sentences, marked pauses (...), "
            "and zero ad clichés. On spoken shots set text_layer='captions' and leave headline empty; "
            "on silent visual shots set text_layer='headline' (1-6 words) or 'none'. NEVER show both."
            if brief.uses_voiceover else
            "Voiceover is OFF (music + kinetic text mode). Leave voiceover empty on all shots, "
            "and set text_layer='headline' with punchy 1-6 word headlines (or 'none' on the end_card)."
        )
        
        # Brand intelligence from the intelligence layer's BrandAnalyst, when available.
        brand_block = ""
        if brand_context:
            audience = brand_context.get("audience") or {}
            personality = brand_context.get("personality") or {}
            pains = "; ".join(audience.get("primary_pain_points", [])[:3])
            desires = "; ".join(audience.get("primary_desires", [])[:3])
            triggers = "; ".join(audience.get("emotional_triggers", [])[:3])
            adjectives = ", ".join(personality.get("adjectives", [])[:4])
            if pains or desires or triggers:
                brand_block = (
                    " Brand intelligence (from the client brief): the audience's pain points are "
                    f"{pains}. Their desires are {desires}. Emotional triggers to use: {triggers}. "
                    f"Brand personality: {adjectives}. "
                    "Write voiceover and headlines that speak to these pains and desires specifically. "
                )
        
        # Creative concept guidance from CommercialCreativeDirector
        concept_block = ""
        if creative_concept:
            concept_block = (
                f" CREATIVE CONCEPT (selected by Creative Director): "
                f"Title: '{creative_concept.title}'. "
                f"Strategy: {creative_concept.narrative_strategy}. "
                f"Emotional core: {creative_concept.emotional_core}. "
                f"Visual style: {creative_concept.visual_style}. "
                f"Shot progression: {'; '.join(creative_concept.shots_summary[:8])}. "
                "Build a storyboard that EXECUTES THIS CONCEPT, not a generic template. "
            )
        
        # Visual development guidance from VisualDeveloper
        visual_block = ""
        if visual_plan and hasattr(visual_plan, 'shots'):
            shot_descriptions = []
            for vp in visual_plan.shots[:8]:
                shot_descriptions.append(
                    f"Shot {vp.shot_number} ({vp.beat}): {vp.subject}. "
                    f"Composition: {vp.composition}. Lighting: {vp.lighting}. "
                    f"Purpose: {vp.narrative_purpose}"
                )
            visual_block = (
                " VISUAL DEVELOPMENT PLAN (from Visual Developer): "
                "Use these SPECIFIC shot descriptions, not generic 'showcasing product' templates: "
                + " | ".join(shot_descriptions) + ". "
                "Each shot must have a DISTINCT subject as specified. "
            )
        
        instruction = (
            f"Create a fast-paced paid-editor {brief.duration}s ad storyboard with at least {min_cuts + 1} shots "
            f"(>= {min_cuts} cuts). Beats progress in order: hook, problem, solution, proof, cta. "
            "Hook shot MUST be under 1.5 seconds. NO shot may be held longer than 3.0 seconds. "
            "Every visual shot MUST use client media: source='client_video' (from client clips) or "
            "source='image_to_video' (from client photos). source='ken_burns_accent' is allowed ONLY for <= 1.0s. "
            "Final shot MUST be source='end_card' (1.5s to 3.0s) with text_layer='none'. "
            "Use edit_technique across shots: trim, speed_ramp, punch_in, match_cut. "
            "Assign cut SFX (sfx: whoosh, hit, riser, none) on key transitions and the drop. "
            f"{voice_rule} "
            f"{brand_block} "
            f"{concept_block} "
            f"{visual_block} "
            "Never start the hook with the brand name. Never invent testimonials, metrics, or discounts. "
            "\n\nSTRICT FIELD CONSTRAINTS:\n"
            "- motion: MUST be EXACTLY one of: push_in, pull_back, pan_left, pan_right, steam, light_sweep, whip_pan, static\n"
            "  DO NOT use: zoom_in, zoom_out, pan_up, pan_down, none, or any variants\n"
            "- edit_technique: MUST be one of: trim, speed_ramp, punch_in, match_cut, ken_burns_accent, fallback_crop, end_card\n"
            "- crop_variant: INTEGER 0-5 (crop position: 0=center, 1=left, 2=right, etc). NOT '16:9' or any string\n"
            "- asset_index: INTEGER >= 1 (1-based index of client photos/clips)\n"
            "- text_layer: MUST be one of: headline, captions, none\n"
            "- sfx: MUST be one of: none, whoosh, hit, riser\n"
            "- beat: MUST be one of: hook, problem, solution, proof, cta\n"
            "- source: MUST be one of: client_video, image_to_video, ken_burns_accent, end_card\n"
            "- headline: string, max 80 chars\n"
            "- voiceover: string, max 220 chars\n"
            "- visual: string, max 450 chars\n"
            "\nReturn ONLY valid JSON with 'shots' array. Brief data: " + json.dumps(facts, ensure_ascii=False)
        )
        parts = [instruction]
        for label, batch in (("photo", images), ("clip", posters)):
            for index, path in enumerate(batch, 1):
                parts.extend([f"Client {label} {index}", self._picture(path)])
        data = self._json(parts, Storyboard, "storyboard")
        return Storyboard.model_validate(data).for_brief(brief)

    def keyframe(self, shot: Shot, brief: Brief, dest: Path, aspect: str, index: int, notes: str = "") -> None:
        prompt = (f"{IMAGE_RULES} Mood: {brief.tone}. "
                  f"Palette: {brief.brand_colors.primary}, {brief.brand_colors.secondary}, {brief.brand_colors.accent}. "
                  f"Scene: {shot.visual}. {notes}")
        model = settings.PROMO_IMAGE_MODEL
        operation = f"keyframe/{index}"
        if model.startswith("imagen-"):
            if self.imagen_client is None:
                self.imagen_client = self._client(settings.GOOGLE_CLOUD_LOCATION)

            def generate_image():
                return self.imagen_client.models.generate_images(
                    model=model, prompt=prompt,
                    config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio=aspect, output_mime_type="image/jpeg"),
                )

            response = call_with_retry(
                generate_image, "imagen", model, operation, max_attempts=2,
                before_attempt=lambda: self.budget.reserve("imagen", operation),
            )
            dest.write_bytes(response.generated_images[0].image.image_bytes)
            return

        response = call_with_retry(
            lambda: self.client.models.generate_content(
                model=model, contents=prompt,
                config=types.GenerateContentConfig(
                    response_modalities=["TEXT", "IMAGE"], max_output_tokens=4096,
                    image_config=types.ImageConfig(aspect_ratio=aspect, image_size="1K"),
                ),
            ),
            "gemini-image", model, operation, max_attempts=2,
            before_attempt=lambda: self.budget.reserve("gemini_image", operation),
        )
        for part in response.parts or []:
            if not part.thought and part.inline_data and (part.inline_data.mime_type or "").startswith("image/"):
                dest.write_bytes(part.inline_data.data)
                return
        raise ValueError("image generation returned no image")

    def review(self, frames: dict[int, list[Path]], context: str, *, stage: str) -> dict:
        if not frames:
            return {}
        parts = [
            f"Review {stage} for a commercial ad. Return exactly one score per supplied shot index. "
            "For each rubric dimension use 5 for excellent and 1 for unusable, with a specific reason. "
            "Assess anatomy/artifacts, flicker/warping across frames, relevance, real-footage realism, "
            "unwanted text/watermarks produced by AI, and brand safety. Score temporal issues from the "
            "frames or a supplied video. Use 5 when there is no evidence of temporal issues in a still. "
            "Authentic lettering in supplied client footage is expected. Compositor overlays and branding "
            "are expected and should never lower scores. Assess only the source imagery. " + context
        ]
        for index, files in frames.items():
            parts += [f"Shot index {index}", *(self._picture(file) for file in files)]
        return valid_scores(self._json(parts, Review, f"qa/{stage}"), set(frames))

    def take(self, shot: Shot, index: int, keyframe: Path | None, dest: Path, remote: str,
             aspect: str, seconds: int, attempt: int, correction: str) -> None:
        if self.storage is None:
            raise RuntimeError("Veo output requires GCS")
        if keyframe is None:
            raise ValueError("image-to-video requires a client photo first frame")
        if self.video is None:
            self.video = VeoVideoGenerator()
            self.video.model = settings.PROMO_VEO_MODEL
        clip_seconds = 4  # 3-5s per Veo I2V clip (Veo 3.1 supports 4s)
        prompt = (f"One continuous dynamic commercial take with {MOTION.get(shot.motion, 'smooth camera motion')}. {IMAGE_RULES} "
                  "Natural real-world motion throughout every frame; keep anatomy, textures, and lighting stable.")
        if correction:
            prompt += f" Preserve the original framing and address these visual defects: {correction[:400]}"
        result = self.video.generate_shot(
            prompt=prompt, output_uri=remote, duration=clip_seconds, shot_id=f"promo-{index}-{attempt}",
            aspect_ratio=aspect, generate_audio=False, first_frame=str(keyframe),
            negative_prompt="text, lettering, captions, logos, watermarks, warping, flickering, morphing, frozen frames, jump cuts",
            resolution="1080p", timeout_seconds=settings.PROMO_VEO_TIMEOUT_SECONDS,
            before_submit=lambda: self.budget.reserve("veo", f"take/{index}/{attempt}", clip_seconds),
        )
        if result.status != "completed" or not result.artifact_uri:
            raise RuntimeError(f"Veo {result.status}: {result.error}")
        self.storage.download(result.artifact_uri, str(dest), max_bytes=120 * 1024 * 1024)
