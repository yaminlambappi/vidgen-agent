#!/usr/bin/env python3
"""Test the updated repair logic with known error cases."""
import json
from pydantic import BaseModel, Field, ValidationError
from vidgen.utils.gemini_schema import repair_gemini_response

# Mock storyboard Shot model
class Shot(BaseModel):
    beat: str
    duration: float = Field(ge=0.5, le=3.0)
    asset_index: int | None = Field(default=None, ge=1, le=8)
    motion: str  # Literal in real model
    edit_technique: str  # Literal in real model
    crop_variant: int = Field(default=0, ge=0, le=5)
    headline: str = Field(max_length=80)

# Test cases
test_cases = [
    {
        "name": "asset_index=0",
        "data": {"beat": "hook", "duration": 1.5, "asset_index": 0, "motion": "push_in", 
                 "edit_technique": "trim", "crop_variant": 0, "headline": "Test"},
        "expected_repair": "asset_index should be adjusted to 1"
    },
    {
        "name": "crop_variant='center'",
        "data": {"beat": "hook", "duration": 1.5, "asset_index": 1, "motion": "push_in",
                 "edit_technique": "trim", "crop_variant": "center", "headline": "Test"},
        "expected_repair": "crop_variant should be mapped to 0"
    },
    {
        "name": "string_too_long",
        "data": {"beat": "hook", "duration": 1.5, "asset_index": 1, "motion": "push_in",
                 "edit_technique": "trim", "crop_variant": 0, 
                 "headline": "This is an extremely long headline that exceeds the maximum allowed length of 80 characters and should be truncated intelligently"},
        "expected_repair": "headline should be truncated with ellipsis"
    },
]

print("Testing repair logic...")
for test in test_cases:
    print(f"\n{'='*60}")
    print(f"Test: {test['name']}")
    print(f"Expected: {test['expected_repair']}")
    
    raw_json = json.dumps(test['data'])
    
    try:
        # Try validation (should fail)
        shot = Shot.model_validate(test['data'])
        print(f"❌ Validation unexpectedly succeeded: {shot}")
    except ValidationError as exc:
        print(f"✓ Validation failed as expected")
        
        # Attempt repair
        repaired = repair_gemini_response(raw_json, Shot, exc, max_creative_repairs=2)
        
        if repaired is None:
            print(f"❌ Repair returned None")
        else:
            print(f"✓ Repair returned data")
            # Try validation again
            try:
                shot = Shot.model_validate(repaired)
                print(f"✅ Repaired data validates successfully!")
                print(f"   Repaired values: {shot.model_dump()}")
            except ValidationError as repair_exc:
                print(f"❌ Repaired data still fails validation:")
                for err in repair_exc.errors():
                    print(f"   - {err['loc']}: {err['msg']}")

print("\n" + "="*60)
print("Test complete")
