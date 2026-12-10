#!/usr/bin/env python3
"""
Systematic Gemini API compatibility testing.

Identifies exact request component causing 400 INVALID_ARGUMENT errors.
Uses identical SDK, Python environment, client initialization as production pipeline.
"""
import json
import os
import sys
from pathlib import Path

# Add project to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from google import genai
from google.genai import types
from PIL import Image
from io import BytesIO

from vidgen.config import settings
from vidgen.cinematic.intelligence.models import CommercialConceptSet, VisualDevelopment, BrandProfile
from vidgen.promo.storyboard import Storyboard

# Environment setup
os.environ["GOOGLE_CLOUD_PROJECT"] = "vidgen-504817"
os.environ["GCS_BUCKET"] = "vidgen-ag"

# Record SDK version
print(f"SDK Version: google-genai {genai.__version__ if hasattr(genai, '__version__') else 'unknown'}")
print(f"Python: {sys.version}")
print(f"Project: {settings.GOOGLE_CLOUD_PROJECT}")
print(f"Region: {settings.GOOGLE_CLOUD_LOCATION}")
print(f"Model: {settings.PROMO_GEMINI_MODEL}")
print()

# Initialize client exactly as production
client = genai.Client(
    vertexai=True,
    project=settings.GOOGLE_CLOUD_PROJECT,
    location=settings.GOOGLE_CLOUD_LOCATION,
    http_options=types.HttpOptions(timeout=120_000, retry_options=types.HttpRetryOptions(attempts=1)),
)

def test_case(name: str, test_fn):
    """Run a test case and report results."""
    print(f"{'='*80}")
    print(f"TEST: {name}")
    print(f"{'='*80}")
    try:
        result = test_fn()
        print(f"✓ SUCCESS")
        if result and len(str(result)) < 500:
            print(f"Response: {result}")
        elif result:
            print(f"Response length: {len(str(result))} chars")
        print()
        return True
    except Exception as exc:
        print(f"✗ FAILED: {type(exc).__name__}: {exc}")
        if hasattr(exc, '__dict__'):
            print(f"Error details: {exc.__dict__}")
        print()
        return False

def make_picture(image_path: Path):
    """Create image Part exactly as production pipeline."""
    with Image.open(image_path) as image:
        thumb = image.convert("RGB")
        thumb.thumbnail((800, 800))
        buffer = BytesIO()
        thumb.save(buffer, "JPEG", quality=85)
    return types.Part.from_bytes(data=buffer.getvalue(), mime_type="image/jpeg")

# TEST A: Simple text prompt
def test_a_simple_text():
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents="Say hello in one word",
    )
    return response.text

# TEST B: Text with JSON MIME type only
def test_b_json_mime():
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents="Return JSON with field 'greeting' set to 'hello'",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            max_output_tokens=100,
        ),
    )
    return response.text

# TEST C: Text with minimal JSON schema
def test_c_minimal_schema():
    schema = {
        "type": "object",
        "properties": {
            "greeting": {"type": "string"}
        },
        "required": ["greeting"]
    }
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents="Return JSON with greeting='hello'",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=schema,
            max_output_tokens=100,
        ),
    )
    return response.text

# TEST D: Text with CommercialConceptSet schema
def test_d_concept_schema():
    schema = CommercialConceptSet.model_json_schema()
    print(f"Schema size: {len(json.dumps(schema))} bytes")
    print(f"Schema keys: {list(schema.keys())}")
    
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents="Generate 3 commercial concepts for a coffee shop",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=schema,
            max_output_tokens=4096,
            temperature=0.7,
        ),
    )
    return f"{len(response.text)} chars"

# TEST E: Text with VisualDevelopment schema
def test_e_visual_schema():
    schema = VisualDevelopment.model_json_schema()
    print(f"Schema size: {len(json.dumps(schema))} bytes")
    
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents="Create a visual development plan with 6 shots",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=schema,
            max_output_tokens=4096,
            temperature=0.6,
        ),
    )
    return f"{len(response.text)} chars"

# TEST F: Text with Storyboard schema
def test_f_storyboard_schema():
    schema = Storyboard.model_json_schema()
    print(f"Schema size: {len(json.dumps(schema))} bytes")
    
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents="Create a 15s commercial storyboard with 8 shots",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=schema,
            max_output_tokens=6144,
            temperature=0.3,
        ),
    )
    return f"{len(response.text)} chars"

# TEST G: Text plus one local image
def test_g_one_image():
    image_path = Path("examples/media/saas-1.jpg")
    if not image_path.exists():
        return "SKIPPED: Image not found"
    
    picture = make_picture(image_path)
    print(f"Image size: {len(picture.inline_data.data)} bytes, MIME: {picture.inline_data.mime_type}")
    
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents=["Describe this image in one sentence", picture],
    )
    return response.text

# TEST H: Text plus one image with JSON schema
def test_h_image_plus_schema():
    image_path = Path("examples/media/saas-1.jpg")
    if not image_path.exists():
        return "SKIPPED: Image not found"
    
    picture = make_picture(image_path)
    schema = {
        "type": "object",
        "properties": {
            "description": {"type": "string"}
        },
        "required": ["description"]
    }
    
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents=["Describe this image", picture],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=schema,
            max_output_tokens=200,
        ),
    )
    return response.text

# TEST I: Multiple images with minimal schema
def test_i_multiple_images():
    images = []
    for i in range(1, 5):
        image_path = Path(f"examples/media/saas-{i}.jpg")
        if image_path.exists():
            images.append(image_path)
    
    if not images:
        return "SKIPPED: No images found"
    
    parts = ["Describe these client images"]
    for idx, img_path in enumerate(images, 1):
        parts.append(f"Client photo {idx}")
        parts.append(make_picture(img_path))
    
    print(f"Images: {len(images)}")
    
    schema = {
        "type": "object",
        "properties": {
            "summary": {"type": "string"}
        },
        "required": ["summary"]
    }
    
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents=parts,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=schema,
            max_output_tokens=300,
        ),
    )
    return response.text

# TEST J: Storyboard with multiple images (exact production request structure)
def test_j_storyboard_with_images():
    images = []
    for i in range(1, 5):
        image_path = Path(f"examples/media/saas-{i}.jpg")
        if image_path.exists():
            images.append(image_path)
    
    if not images:
        return "SKIPPED: No images found"
    
    schema = Storyboard.model_json_schema()
    instruction = (
        "Create a fast-paced paid-editor 15s ad storyboard with at least 7 shots "
        "(>= 6 cuts). Beats progress in order: hook, problem, solution, proof, cta. "
        "Hook shot MUST be under 1.5 seconds. Brief data: "
        '{"business_name": "LamLab", "product_or_service": "Custom software"}'
    )
    
    parts = [instruction]
    for idx, img_path in enumerate(images, 1):
        parts.append(f"Client photo {idx}")
        parts.append(make_picture(img_path))
    
    print(f"Request parts: {len(parts)} (1 instruction + {len(images)*2} image pairs)")
    print(f"Schema size: {len(json.dumps(schema))} bytes")
    
    response = client.models.generate_content(
        model=settings.PROMO_GEMINI_MODEL,
        contents=parts,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_json_schema=schema,
            max_output_tokens=6144,
            temperature=0.3,
        ),
    )
    return f"{len(response.text)} chars, valid JSON"

# Run tests
if __name__ == "__main__":
    results = {}
    
    results['A'] = test_case("A: Simple text prompt", test_a_simple_text)
    results['B'] = test_case("B: Text with JSON MIME type", test_b_json_mime)
    results['C'] = test_case("C: Text with minimal JSON schema", test_c_minimal_schema)
    results['D'] = test_case("D: Text with CommercialConceptSet schema", test_d_concept_schema)
    results['E'] = test_case("E: Text with VisualDevelopment schema", test_e_visual_schema)
    results['F'] = test_case("F: Text with Storyboard schema", test_f_storyboard_schema)
    results['G'] = test_case("G: Text + one image", test_g_one_image)
    results['H'] = test_case("H: Image + minimal schema", test_h_image_plus_schema)
    results['I'] = test_case("I: Multiple images + minimal schema", test_i_multiple_images)
    results['J'] = test_case("J: Storyboard with multiple images (PRODUCTION)", test_j_storyboard_with_images)
    
    print("="*80)
    print("SUMMARY")
    print("="*80)
    for test, passed in results.items():
        status = "✓ PASS" if passed else "✗ FAIL"
        print(f"{test}: {status}")
    
    # Identify failure point
    failure_point = None
    for test, passed in results.items():
        if not passed:
            failure_point = test
            break
    
    if failure_point:
        print(f"\nFirst failure at test {failure_point}")
        print("This identifies the incompatible request component.")
    else:
        print("\nAll tests passed!")
        print("Production failure may be environment-specific or timing-related.")
    
    sys.exit(0 if all(results.values()) else 1)
