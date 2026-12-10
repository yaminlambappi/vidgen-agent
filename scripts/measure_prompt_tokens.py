#!/usr/bin/env python3
"""Measure actual storyboard prompt token consumption."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from google import genai
from google.genai import types
from vidgen.config import settings

client = genai.Client(
    vertexai=True,
    project=settings.GOOGLE_CLOUD_PROJECT,
    location=settings.PROMO_GEMINI_LOCATION,
)

# Simulate a full storyboard prompt with all creative intelligence
long_prompt = """Create a fast-paced paid-editor 15s ad storyboard with at least 7 shots (>= 6 cuts). Beats progress in order: hook, problem, solution, proof, cta. Hook shot MUST be under 1.5 seconds. NO shot may be held longer than 3.0 seconds. Every visual shot MUST use client media: source='client_video' (from client clips) or source='image_to_video' (from client photos). source='ken_burns_accent' is allowed ONLY for <= 1.0s. Final shot MUST be source='end_card' (1.5s to 3.0s) with text_layer='none'. Use edit_technique across shots: trim, speed_ramp, punch_in, match_cut. Assign cut SFX (sfx: whoosh, hit, riser, none) on key transitions and the drop. Voiceover is OFF (music + kinetic text mode). Leave voiceover empty on all shots, and set text_layer='headline' with punchy 1-6 word headlines (or 'none' on the end_card). Brand intelligence (from the client brief): the audience's pain points are Time constraints; Need for quality; Value for money. Their desires are Efficiency; Quality; Trust. Emotional triggers to use: Aspiration; Confidence; Belonging. Brand personality: Sophisticated, innovative, precise, tech-forward. Write voiceover and headlines that speak to these pains and desires specifically. CREATIVE CONCEPT (selected by Creative Director): Title: 'Engineered Intelligence'. Strategy: Problem-solution with visual metaphor showing the gap between AI access and AI application, resolved through LamLab's engineering approach. Emotional core: Confidence and strategic advantage. Visual style: Dark, tech-forward cinematography with architectural precision and strategic data visualization. Shot progression: Dark screen with AI symbols floating chaotically; Business leader analyzing overwhelming data streams; LamLab engineer architecting AI solution with precision; Data flowing into organized strategic framework; Real-world business transformation in action; Company achieving competitive advantage; LamLab branding with strategic positioning. Build a storyboard that EXECUTES THIS CONCEPT, not a generic template. VISUAL DEVELOPMENT PLAN (from Visual Developer): Use these SPECIFIC shot descriptions, not generic 'showcasing product' templates: Shot 1 (hook): Chaotic AI symbols. Composition: Wide establishing. Lighting: Low-key with scattered tech glows. Purpose: Establish the problem of AI chaos | Shot 2 (problem): Business leader at data dashboard. Composition: Medium close-up. Lighting: Blue screen glow with side fill. Purpose: Show audience pain point | Shot 3 (problem): Overwhelming data visualization. Composition: Over-shoulder screen detail. Lighting: Harsh digital light with high contrast. Purpose: Amplify the problem | Shot 4 (solution): LamLab engineer at workstation. Composition: Profile medium shot. Lighting: Clean key light with green accent. Purpose: Introduce the solution provider | Shot 5 (solution): Clean architectural framework. Composition: Wide establishing. Lighting: Bright, organized illumination. Purpose: Show transformation | Shot 6 (proof): Successful business outcome. Composition: Medium shot. Lighting: Natural confident lighting. Purpose: Proof of transformation | Shot 7 (cta): End card with LamLab branding. Composition: Centered lockup. Lighting: Clean presentation lighting. Purpose: Call to action and brand recall. Each shot must have a DISTINCT subject as specified. Never start the hook with the brand name. Never invent testimonials, metrics, or discounts. 

Return JSON object with field 'shots' containing array of shot objects. Each shot has fields: beat, duration, source, asset_index, motion, edit_technique, crop_variant, headline, voiceover, visual, text_layer, sfx."""

print("Measuring storyboard prompt tokens...")
print(f"Prompt length: {len(long_prompt)} chars")
print()

# Count tokens without generating
response = client.models.count_tokens(
    model=settings.PROMO_GEMINI_MODEL,
    contents=long_prompt,
)

print(f"Token count: {response.total_tokens}")
print(f"Tokens available for response: {6144 - response.total_tokens} (max: 6144)")
print()

if response.total_tokens > 4000:
    print("⚠️  Prompt consumes significant tokens, may cause truncation")
else:
    print("✅ Prompt size reasonable")
