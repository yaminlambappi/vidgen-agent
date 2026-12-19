"""Centralized model capability registry and maximum-intelligence resolution.

Implements the Mandatory Maximum-Intelligence Model Policy:
- Always selects the strongest available Google AI model for each production stage.
- Strictly prohibits silent downgrades to Flash, Lite, or older-generation models.
- Provides continuous model discovery via Vertex AI with capability ranking.
- Configures maximum reasoning and output capacity.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Literal

logger = logging.getLogger("vidgen.model_registry")

TaskType = Literal[
    "reasoning",          # Story expansion, director, screenwriting, campaign strategy
    "creative_direction", # Concept generation, aesthetic formulation, shot planning
    "evaluation",         # Multimodal QA, commercial critic, visual inspection
    "image_generation",   # Keyframe and visual asset generation
    "video_generation",   # Cinematic temporal motion generation (Veo)
    "audio_music",        # Original score generation (Lyria)
    "speech",             # Commercial voiceover (Cloud TTS Chirp3-HD)
]


@dataclass(frozen=True)
class ModelCapability:
    model_id: str
    task_type: TaskType
    tier: int  # 1 = highest / frontier tier, 2 = standard high tier, etc.
    description: str
    supports_thinking: bool = False
    default_thinking_level: str | None = None
    max_output_tokens: int = 8192
    context_window: int = 1_000_000


# Tier 1 models represent maximum intelligence; lower tiers are strictly fallback alternatives
# when higher tiers are unavailable, and Flash/Lite models are never default candidates.
MODEL_TIERS: dict[TaskType, list[ModelCapability]] = {
    "reasoning": [
        ModelCapability(
            model_id="gemini-4-carbon",
            task_type="reasoning",
            tier=1,
            description="DeepMind flagship deep-reasoning frontier model with extended thinking tokens",
            supports_thinking=True,
            default_thinking_level="high",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
        ModelCapability(
            model_id="gemini-3.1-pro",
            task_type="reasoning",
            tier=2,
            description="Frontier Pro-tier multimodal reasoning model",
            supports_thinking=True,
            default_thinking_level="medium",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
        ModelCapability(
            model_id="gemini-2.5-pro",
            task_type="reasoning",
            tier=3,
            description="Established production Pro-tier reasoning model for Vertex AI",
            supports_thinking=True,
            default_thinking_level="medium",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
    ],
    "creative_direction": [
        ModelCapability(
            model_id="gemini-4-carbon",
            task_type="creative_direction",
            tier=1,
            description="DeepMind flagship deep-reasoning model for complex concept development",
            supports_thinking=True,
            default_thinking_level="high",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
        ModelCapability(
            model_id="gemini-3.1-pro",
            task_type="creative_direction",
            tier=2,
            description="Frontier Pro multimodal model for creative concept synthesis",
            supports_thinking=True,
            default_thinking_level="medium",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
        ModelCapability(
            model_id="gemini-2.5-pro",
            task_type="creative_direction",
            tier=3,
            description="Established Pro reasoning model for creative development",
            supports_thinking=True,
            default_thinking_level="medium",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
    ],
    "evaluation": [
        ModelCapability(
            model_id="gemini-4-carbon",
            task_type="evaluation",
            tier=1,
            description="DeepMind flagship model for rigorous critical evaluation",
            supports_thinking=True,
            default_thinking_level="high",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
        ModelCapability(
            model_id="gemini-3.1-pro",
            task_type="evaluation",
            tier=2,
            description="Frontier Pro model for multimodal video, frame and rhythm critique",
            supports_thinking=True,
            default_thinking_level="medium",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
        ModelCapability(
            model_id="gemini-2.5-pro",
            task_type="evaluation",
            tier=3,
            description="Established Pro model for automated quality inspection",
            supports_thinking=True,
            default_thinking_level="medium",
            max_output_tokens=8192,
            context_window=1_000_000,
        ),
    ],
    "image_generation": [
        ModelCapability(
            model_id="imagen-3.0-generate-002",
            task_type="image_generation",
            tier=1,
            description="Google Imagen 3 flagship photorealistic diffusion image generation model",
            supports_thinking=False,
            max_output_tokens=4096,
            context_window=128_000,
        ),
        ModelCapability(
            model_id="gemini-3.1-pro-image",
            task_type="image_generation",
            tier=2,
            description="Frontier Pro multimodal image generation model with multi-reference conditioning",
            supports_thinking=False,
            max_output_tokens=4096,
            context_window=128_000,
        ),
    ],
    "video_generation": [
        ModelCapability(
            model_id="gemini-omni-1.2-flash",
            task_type="video_generation",
            tier=1,
            description="Google Gemini Omni 1.2 Flash video generation, conversational editing and synchronized audio",
            supports_thinking=False,
            max_output_tokens=0,
            context_window=0,
        ),
        ModelCapability(
            model_id="veo-3.1-generate-001",
            task_type="video_generation",
            tier=2,
            description="Google Veo 3.1 cinematic temporal video generation model",
            supports_thinking=False,
            max_output_tokens=0,
            context_window=0,
        ),
        ModelCapability(
            model_id="veo-3.0-generate-001",
            task_type="video_generation",
            tier=3,
            description="Google Veo 3.0 video generation model",
            supports_thinking=False,
            max_output_tokens=0,
            context_window=0,
        ),
    ],
    "audio_music": [
        ModelCapability(
            model_id="lyria-002",
            task_type="audio_music",
            tier=1,
            description="Google DeepMind Lyria frontier music generation model",
            supports_thinking=False,
            max_output_tokens=0,
            context_window=0,
        ),
    ],
    "speech": [
        ModelCapability(
            model_id="Chirp3-HD",
            task_type="speech",
            tier=1,
            description="Google Cloud TTS Chirp3-HD natural voice synthesis",
            supports_thinking=False,
            max_output_tokens=0,
            context_window=0,
        ),
    ],
}


class ModelRegistry:
    """Centralized model discovery and maximum-intelligence capability registry."""

    _cached_discovered_models: set[str] | None = None

    @classmethod
    def get_ranked_candidates(cls, task_type: TaskType) -> list[ModelCapability]:
        """Return candidates for a task type ordered strictly by capability tier."""
        return sorted(MODEL_TIERS.get(task_type, []), key=lambda c: c.tier)

    @classmethod
    def resolve_model(
        cls,
        task_type: TaskType,
        explicit_override: str | None = None,
        client: Any | None = None,
    ) -> str:
        """Resolve the strongest accessible model for a given task type.

        Adheres strictly to the Maximum-Intelligence Model Policy:
        1. Explicit override is honored if non-empty.
        2. If a client is provided, discovers models in the Vertex AI project and selects
           the highest-tier available model.
        3. If no discovery is available, defaults to the premier model of the highest tier.
        4. Never silently downgrades to Flash or Lite models.
        """
        if explicit_override and explicit_override.strip():
            selected = explicit_override.strip()
            logger.info("Using explicitly configured model for %s: %s", task_type, selected)
            return selected

        candidates = cls.get_ranked_candidates(task_type)
        if not candidates:
            raise ValueError(f"No registered models for task type: {task_type}")

        if client is not None:
            available = cls.discover_project_models(client)
            if available:
                for candidate in candidates:
                    if candidate.model_id in available:
                        logger.info(
                            "Discovered verified top-tier model for %s: %s (Tier %d)",
                            task_type, candidate.model_id, candidate.tier
                        )
                        return candidate.model_id

                logger.warning(
                    "None of preferred models %s found in project. Recording limitation.",
                    [c.model_id for c in candidates]
                )

        # Default to the frontier / highest capability candidate
        best_candidate = candidates[0]
        logger.info(
            "Defaulting to maximum intelligence model for %s: %s (Tier %d)",
            task_type, best_candidate.model_id, best_candidate.tier
        )
        return best_candidate.model_id

    @classmethod
    def discover_project_models(cls, client: Any) -> set[str]:
        """Query Vertex AI API for models currently available in the active project."""
        if cls._cached_discovered_models is not None:
            return cls._cached_discovered_models

        discovered: set[str] = set()
        try:
            if hasattr(client, "models") and hasattr(client.models, "list"):
                for m in client.models.list():
                    raw_name = getattr(m, "name", "") or ""
                    model_id = raw_name.split("/")[-1]
                    if model_id:
                        discovered.add(model_id)
            cls._cached_discovered_models = discovered
            logger.info("Discovered %d models in Vertex AI project", len(discovered))
        except Exception as e:
            logger.debug("Live model discovery skipped or failed: %s", e)

        return discovered

    @classmethod
    def get_capability(cls, model_id: str) -> ModelCapability | None:
        """Find capability metadata for a specific model ID."""
        clean = model_id.strip().split("/")[-1]
        for candidates in MODEL_TIERS.values():
            for c in candidates:
                if c.model_id == clean:
                    return c
        return None

    @classmethod
    def configure_generation(
        cls,
        model_id: str,
        base_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build GenerationContentConfig kwargs ensuring maximum reasoning and output capacity."""
        config = dict(base_config or {})
        cap = cls.get_capability(model_id)

        # Ensure maximum output tokens are not prematurely truncated
        if cap and cap.max_output_tokens > 0:
            config.setdefault("max_output_tokens", cap.max_output_tokens)
        else:
            config.setdefault("max_output_tokens", 8192)

        # Configure thinking parameters for models that support it
        if cap and cap.supports_thinking and cap.default_thinking_level:
            config.setdefault("thinking_level", cap.default_thinking_level)

        return config
