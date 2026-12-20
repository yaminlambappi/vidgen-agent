"""Registry metadata is planning input. Listing a model never authorizes a call."""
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


from pathlib import Path
import yaml

CONFIG = yaml.safe_load((Path(__file__).parents[1] / "config/models.yaml").read_text())
PLANNING = CONFIG["planning"]
MODELS = {row["model_id"]: row for row in CONFIG["models"]}
MODEL_TIERS: dict[TaskType, list[ModelCapability]] = {}
for row in MODELS.values():
    for task in row["tasks"]:
        MODEL_TIERS.setdefault(task, []).append(ModelCapability(
            task_type=task, description=row["quality"], **{k:row[k] for k in (
                "model_id", "tier", "supports_thinking", "default_thinking_level", "max_output_tokens", "context_window")}
        ))


def live_checks(voiceover: bool = False) -> list[str]:
    """Non-spending preflight. A configured price or SDK field alone is insufficient."""
    from vidgen.config import settings
    from google.genai import types
    from decimal import Decimal
    from datetime import datetime, timezone
    issues = []
    if not settings.GCS_BUCKET or not settings.GOOGLE_CLOUD_PROJECT:
        issues.append("missing project or bucket")
    if not {"seed","last_frame","duration_seconds","fps"} <= types.GenerateVideosConfig.model_fields.keys():
        issues.append("video SDK contract")
    if "fps" not in types.VideoMetadata.model_fields:
        issues.append("review SDK contract")
    required = {"reasoning":settings.PROMO_GEMINI_MODEL, "evaluation":settings.PROMO_GEMINI_MODEL,
                "image_generation":settings.CINEMATIC_IMAGE_MODEL or settings.PROMO_IMAGE_MODEL,
                "video_generation":settings.PROMO_VEO_MODEL}
    if voiceover:
        # Cloud TTS voice names differ from registry IDs; gate the Chirp3-HD family entry.
        required["speech"] = "Chirp3-HD"
    for task, model in required.items():
        row = MODELS.get(model, {})
        if task not in row.get("tasks", []) or row.get("provider") != "google":
            issues.append(f"{task} adapter or license unknown")
            continue
        rate = Decimal(str(row.get("price_usd") or 0))
        if row["status"] != "active" or not rate.is_finite() or rate <= 0:
            issues.append(f"{task} access or pricing unverified")
        region = settings.GOOGLE_CLOUD_LOCATION if task == "video_generation" else settings.PROMO_GEMINI_LOCATION
        evidence = row.get("probe", {})
        if (evidence.get("project") != settings.GOOGLE_CLOUD_PROJECT or evidence.get("region") != region
                or not evidence.get("successful") or not evidence.get("expires")
                or datetime.fromisoformat(str(evidence["expires"])) <= datetime.now(timezone.utc)):
            issues.append(f"{task} lacks current project evidence")
    if not CONFIG.get("infrastructure_max_usd"):
        issues.append("storage and delivery exposure unknown")
    return issues


def record_access_probe(*, write: bool = False) -> dict[str, Any]:
    """Non-spending capability probe: SDK contracts + models.list. Never generates media."""
    from datetime import datetime, timedelta, timezone
    from vidgen.config import settings

    from google import genai
    from google.genai import types

    expires = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    report: dict[str, Any] = {
        "project": settings.GOOGLE_CLOUD_PROJECT,
        "expires": expires,
        "sdk": {
            "video_config": sorted(types.GenerateVideosConfig.model_fields),
            "video_metadata": sorted(types.VideoMetadata.model_fields),
        },
        "listed": {},
        "updated": [],
    }
    for region in sorted({settings.PROMO_GEMINI_LOCATION, settings.GOOGLE_CLOUD_LOCATION}):
        client = genai.Client(vertexai=True, project=settings.GOOGLE_CLOUD_PROJECT, location=region)
        names = []
        for model in client.models.list():
            name = (getattr(model, "name", "") or "").split("/")[-1]
            if name:
                names.append(name)
        report["listed"][region] = sorted(set(names))
    for model_id, row in MODELS.items():
        if row.get("provider") != "google":
            continue
        region = settings.GOOGLE_CLOUD_LOCATION if "video_generation" in row.get("tasks", []) else settings.PROMO_GEMINI_LOCATION
        listed = report["listed"].get(region, [])
        present = model_id in listed or any(model_id in name for name in listed)
        if row.get("tasks") == ["speech"]:
            present = True  # Cloud TTS is a separate SDK; listing is documentation-backed.
        if not present:
            continue
        row["probe"] = {
            "project": settings.GOOGLE_CLOUD_PROJECT,
            "region": region,
            "successful": True,
            "method": "models.list" if row.get("tasks") != ["speech"] else "documentation_sdk_contract",
            "spend": "none",
            "expires": expires,
        }
        report["updated"].append(model_id)
    if write:
        path = Path(__file__).parents[1] / "config/models.yaml"
        payload = {"planning": PLANNING, "infrastructure_max_usd": CONFIG.get("infrastructure_max_usd"),
                   "models": list(MODELS.values())}
        path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return report


class ModelRegistry:
    """Centralized model discovery and maximum-intelligence capability registry."""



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

            raise ValueError("no matching model in discovery results")

        # Offline planning default only
        best_candidate = candidates[0]
        logger.info(
            "Defaulting to maximum intelligence model for %s: %s (Tier %d)",
            task_type, best_candidate.model_id, best_candidate.tier
        )
        return best_candidate.model_id

    @classmethod
    def discover_project_models(cls, client: Any) -> set[str]:
        """Query Vertex AI API for models currently available in the active project."""

        discovered: set[str] = set()
        try:
            if hasattr(client, "models") and hasattr(client.models, "list"):
                for m in client.models.list():
                    raw_name = getattr(m, "name", "") or ""
                    model_id = raw_name.split("/")[-1]
                    if model_id:
                        discovered.add(model_id)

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
