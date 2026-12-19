"""Tests for the Centralized Model Capability Registry."""
import pytest
from vidgen.model_registry import ModelRegistry, MODEL_TIERS


def test_registry_candidates_ordered_by_tier():
    for task_type in ["reasoning", "creative_direction", "evaluation", "image_generation", "video_generation"]:
        candidates = ModelRegistry.get_ranked_candidates(task_type)
        assert len(candidates) > 0
        tiers = [c.tier for c in candidates]
        assert tiers == sorted(tiers), f"Candidates for {task_type} are not strictly sorted by tier"


def test_registry_resolves_override():
    custom = "custom-pro-model"
    resolved = ModelRegistry.resolve_model("reasoning", explicit_override=custom)
    assert resolved == custom


def test_registry_resolves_default_maximum_intelligence():
    resolved = ModelRegistry.resolve_model("reasoning")
    assert resolved == "gemini-4-carbon"

    img_resolved = ModelRegistry.resolve_model("image_generation")
    assert img_resolved == "imagen-3.0-generate-002"

    video_resolved = ModelRegistry.resolve_model("video_generation")
    assert video_resolved == "gemini-omni-1.2-flash"


def test_registry_generation_config_thinking():
    config = ModelRegistry.configure_generation("gemini-4-carbon")
    assert config.get("thinking_level") == "high"
    assert config.get("max_output_tokens") == 8192
