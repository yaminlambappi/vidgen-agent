#!/usr/bin/env python3
"""Diagnose Gemini JSON generation issues with detailed response metadata."""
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

# Minimal storyboard request to test JSON generation
prompt = """Generate a JSON storyboard with 6 shots for a 15-second commercial.
Structure:
{
  "shots": [
    {
      "beat": "hook",
      "duration": 1.5,
      "source": "image_to_video",
      "asset_index": 1,
      "motion": "push_in",
      "edit_technique": "trim",
      "crop_variant": 0,
      "headline": "Test",
      "voiceover": "",
      "text_layer": "headline",
      "sfx": "none",
      "visual": "Description"
    }
  ]
}
Return ONLY valid JSON, no markdown."""

print("Testing Gemini JSON generation...")
print(f"Model: {settings.PROMO_GEMINI_MODEL}")
print(f"Max tokens: 6144")
print()

response = client.models.generate_content(
    model=settings.PROMO_GEMINI_MODEL,
    contents=prompt,
    config=types.GenerateContentConfig(
        response_mime_type="application/json",
        max_output_tokens=6144,
        temperature=0.3,
    ),
)

print("=== Response Metadata ===")
print(f"Finish reason: {response.candidates[0].finish_reason}")
print(f"Token count (prompt): {response.usage_metadata.prompt_token_count}")
print(f"Token count (candidates): {response.usage_metadata.candidates_token_count}")
print(f"Token count (total): {response.usage_metadata.total_token_count}")

if hasattr(response.usage_metadata, 'cached_content_token_count'):
    print(f"Token count (cached): {response.usage_metadata.cached_content_token_count}")

print(f"\nResponse length: {len(response.text)} chars")
print(f"Safety ratings: {response.candidates[0].safety_ratings}")

print("\n=== Response Content (first 500 chars) ===")
print(response.text[:500])

print("\n=== Response Content (last 200 chars) ===")
print(response.text[-200:])

# Try to parse
import json
try:
    data = json.loads(response.text)
    print("\n✅ Valid JSON")
    print(f"Shots count: {len(data.get('shots', []))}")
except json.JSONDecodeError as exc:
    print(f"\n❌ JSON Parse Error: {exc}")
    print(f"Error position: line {exc.lineno}, col {exc.colno}, char {exc.pos}")
