#!/usr/bin/env python3
"""Test creative intelligence repair logic with realistic Gemini response patterns."""
import json
import sys
from pathlib import Path

# Add parent to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from pydantic import ValidationError
from vidgen.cinematic.intelligence.models import CommercialConceptSet, VisualDevelopment
from vidgen.utils.gemini_schema import parse_gemini_response

# Test case 1: CommercialConceptSet with over-length selection_rationale
test1_json = {
    "concepts": [
        {
            "title": "Concept 1",
            "logline": "A short summary of the concept",
            "narrative_strategy": "Problem-solution with visual metaphor",
            "emotional_core": "Aspiration and confidence",
            "visual_style": "Cinematic realism with modern tech aesthetic",
            "shots_summary": ["Shot 1", "Shot 2", "Shot 3", "Shot 4", "Shot 5", "Shot 6"],
            "brand_fit_rationale": "Aligns with brand personality",
            "differentiation": "Unique approach to the category",
            "production_notes": "Key requirements for execution"
        },
        {
            "title": "Concept 2",
            "logline": "Another concept summary",
            "narrative_strategy": "Before-after transformation",
            "emotional_core": "Relief and empowerment",
            "visual_style": "Documentary-inspired authenticity",
            "shots_summary": ["Shot A", "Shot B", "Shot C", "Shot D", "Shot E", "Shot F"],
            "brand_fit_rationale": "Strong alignment with audience needs",
            "differentiation": "Fresh perspective on familiar pain points",
            "production_notes": "Realistic execution requirements"
        },
        {
            "title": "Concept 3",
            "logline": "Third concept option",
            "narrative_strategy": "Lifestyle integration",
            "emotional_core": "Joy and belonging",
            "visual_style": "Warm, human-centered cinematography",
            "shots_summary": ["Intro", "Build", "Peak", "Resolution", "CTA", "End"],
            "brand_fit_rationale": "Perfectly captures brand essence",
            "differentiation": "Unexpected emotional angle",
            "production_notes": "Straightforward production needs"
        }
    ],
    "scores": [
        {"originality": 7, "audience_relevance": 8, "emotional_impact": 7, "storytelling_clarity": 8, 
         "brand_authenticity": 9, "production_feasibility": 8, "commercial_appeal": 8, 
         "total_score": 55, "rationale": "Strong all-around concept"},
        {"originality": 9, "audience_relevance": 9, "emotional_impact": 9, "storytelling_clarity": 9,
         "brand_authenticity": 9, "production_feasibility": 8, "commercial_appeal": 10,
         "total_score": 63, "rationale": "Exceptional concept with high commercial viability"},
        {"originality": 6, "audience_relevance": 7, "emotional_impact": 7, "storytelling_clarity": 7,
         "brand_authenticity": 8, "production_feasibility": 9, "commercial_appeal": 7,
         "total_score": 51, "rationale": "Solid but safe approach"}
    ],
    "selected_index": 1,
    "selection_rationale": "Concept 2, 'Another concept summary', stands out as the strongest choice for several compelling reasons. First, its originality score of 9/10 indicates a genuinely fresh creative approach that will cut through competitive clutter - essential in today's oversaturated advertising landscape where most brands default to generic templates. The concept's emotional impact (9/10) and audience relevance (9/10) scores demonstrate that it doesn't just look different for the sake of differentiation - it connects authentically with the target audience's real needs and desires. What elevates this concept further is its exceptional commercial appeal rating of 10/10, the highest possible score, which signals strong potential for measurable business impact beyond just creative awards. The storytelling clarity (9/10) ensures that even with its innovative approach, the core message remains instantly understandable - no audience confusion or creative indulgence at the expense of communication effectiveness. While production feasibility scores slightly lower at 8/10, this is still highly achievable within standard commercial production parameters and represents creative ambition rather than impracticality. The concept achieves the rare balance of being both creatively distinctive and commercially strategic, making it the clear winner for immediate production and the foundation for long-term campaign development that can deliver sustained competitive advantage through engineered creative intelligence rather than generic advertising formulas and derivative strategic intelligence."
}

print("Test 1: CommercialConceptSet with 850-char selection_rationale (limit: 800)")
print("="*70)
raw_json = json.dumps(test1_json)
print(f"Original length: {len(test1_json['selection_rationale'])} chars")

try:
    result = parse_gemini_response(raw_json, CommercialConceptSet, allow_repair=True, max_repair_attempts=2)
    print("✅ PASS: Validation succeeded after repair")
    print(f"Repaired length: {len(result.selection_rationale)} chars")
    print(f"Content: {result.selection_rationale[:100]}...")
except ValidationError as exc:
    print(f"❌ FAIL: Validation still fails after repair")
    for err in exc.errors():
        print(f"  - {err['loc']}: {err['msg']}")

print("\n")

# Test case 2: VisualDevelopment with over-length fields
test2_json = {
    "concept_title": "Test Concept",
    "visual_style": "Modern cinematic",
    "color_palette": "Dark mode with tech accents",
    "lighting_direction": "Dramatic with tech highlights",
    "visual_progression": "Building from mystery to revelation",
    "shots": [
        {
            "shot_number": 1,
            "beat": "hook",
            "subject": "AI interface",
            "composition": "Close-up",
            "lighting": "Soft tech glow",
            "color_palette": "Dark with cyan accents",
            "mood": "Mysterious",
            "narrative_purpose": "Establish intrigue",
            "full_prompt": "Commercial photo of AI interface with soft tech glow, dark background with cyan accents, mysterious mood"
        },
        {
            "shot_number": 2,
            "beat": "problem",
            "subject": "Business person",
            "composition": "Medium shot",
            "lighting": "Natural office lighting with subtle tech highlights bringing warmth and professionalism to the scene",
            "color_palette": "Professional navy and white with modern #0099ff accent touches creating visual interest and depth",
            "mood": "Contemplative",
            "narrative_purpose": "Show challenge",
            "full_prompt": "Professional commercial photography of business person in modern office"
        },
        {
            "shot_number": 3,
            "beat": "solution",
            "subject": "Product",
            "composition": "Wide shot",
            "lighting": "Bright highlight",
            "color_palette": "Clean white with green",
            "mood": "Confident",
            "narrative_purpose": "Show solution",
            "full_prompt": "Product shot with bright lighting"
        },
        {
            "shot_number": 4,
            "beat": "proof",
            "subject": "Results",
            "composition": "Close detail",
            "lighting": "Focused spot",
            "color_palette": "High contrast",
            "mood": "Satisfied",
            "narrative_purpose": "Proof point",
            "full_prompt": "Detail shot showing results"
        },
        {
            "shot_number": 5,
            "beat": "cta",
            "subject": "Brand",
            "composition": "Centered",
            "lighting": "Even illumination",
            "color_palette": "Brand colors",
            "mood": "Inviting",
            "narrative_purpose": "Call to action",
            "full_prompt": "Brand showcase with call to action"
        },
        {
            "shot_number": 6,
            "beat": "cta",
            "subject": "Logo",
            "composition": "Centered lockup",
            "lighting": "Clean key light",
            "color_palette": "Brand identity",
            "mood": "Professional",
            "narrative_purpose": "Brand recall",
            "full_prompt": "Final logo card with brand colors"
        }
    ],
    "consistency_notes": "Maintaining a dark mode aesthetic throughout all shots with consistent cyan (#00ff88) accent color, dramatic lighting creating depth and dimension, modern tech-forward composition style that feels premium and innovative, smooth transitions between shots maintaining visual flow and narrative continuity, careful attention to brand color integration in every frame, and ensuring the overall look supports the central theme of 'Clarity Unlocked' through strategic use of light, shadow, and color to guide the viewer's eye and reinforce the story's emotional beats."
}

print("Test 2: VisualDevelopment with 100+ char lighting and 220+ char consistency_notes")
print("="*70)
raw_json2 = json.dumps(test2_json)
print(f"lighting length: {len(test2_json['shots'][1]['lighting'])} chars (limit: 100)")
print(f"consistency_notes length: {len(test2_json['consistency_notes'])} chars (limit: 200)")

try:
    result2 = parse_gemini_response(raw_json2, VisualDevelopment, allow_repair=True, max_repair_attempts=2)
    print("✅ PASS: Validation succeeded after repair")
    print(f"Repaired lighting length: {len(result2.shots[1].lighting)} chars")
    print(f"Repaired consistency_notes length: {len(result2.consistency_notes)} chars")
except ValidationError as exc:
    print(f"❌ FAIL: Validation still fails after repair")
    for err in exc.errors():
        print(f"  - {err['loc']}: {err['msg']}")

print("\n" + "="*70)
print("All tests complete")
