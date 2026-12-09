"""Paid calls for cinematic mode. Simulation never imports this module's clients."""
from __future__ import annotations

import time
from pathlib import Path

from vidgen.config import settings
from vidgen.utils.retry import call_with_retry

from .schema import NEGATIVE, VEO_CLIP_SECONDS


def client(location: str):
    from google import genai
    from google.genai import types

    return genai.Client(
        vertexai=True, project=settings.GOOGLE_CLOUD_PROJECT, location=location,
        http_options=types.HttpOptions(timeout=120_000, retry_options=types.HttpRetryOptions(attempts=1)),
    )


def gemini_json(gemini, budget, prompt: str, operation: str) -> dict:
    from google.genai import types

    from vidgen.scifi.scifi_planner import extract_json

    response = call_with_retry(
        lambda: gemini.models.generate_content(
            model=settings.PROMO_GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.7,
                max_output_tokens=8192,
            ),
        ),
        "gemini", settings.PROMO_GEMINI_MODEL, operation, max_attempts=2,
        before_attempt=lambda: budget.reserve("gemini", operation),
    )
    return extract_json(response.text or "")


def list_model_names(gemini) -> list[str]:
    names = []
    for model in gemini.models.list():
        name = (getattr(model, "name", "") or "").split("/")[-1]
        if name:
            names.append(name)
    return names


def choose_image_model(names: list[str]) -> str:
    configured = settings.CINEMATIC_IMAGE_MODEL.strip()
    if configured:
        return configured
    preferences = (
        "gemini-3.1-pro-image",
        "gemini-3-pro-image",
        "imagen-4",
        "gemini-3.1-flash-image",
        "imagen-3.0",
        "imagen-3",
    )
    for preference in preferences:
        for name in names:
            if preference in name:
                return name
    return settings.PROMO_IMAGE_MODEL


def choose_music_model(names: list[str]) -> str | None:
    configured = settings.CINEMATIC_MUSIC_MODEL.strip()
    if configured:
        return configured
    found = [name for name in names if "lyria" in name.lower()]
    found.sort(key=lambda name: (0 if "pro" in name else 1, name))
    return found[0] if found else None


def choose_upscale_model(names: list[str]) -> str | None:
    configured = settings.CINEMATIC_UPSCALE_MODEL.strip()
    if configured:
        return configured
    found = [name for name in names if "upscale" in name.lower()]
    return found[0] if found else None


def generate_keyframe(gemini, budget, model: str, prompt: str, dest: Path, operation: str) -> None:
    from google.genai import types

    from vidgen.utils.retry import RateLimitExhausted, classify_error

    dest.parent.mkdir(parents=True, exist_ok=True)
    provider = "imagen" if model.startswith("imagen-") else "gemini_image"
    budget.reserve(provider, operation)

    def _once():
        if model.startswith("imagen-"):
            return gemini.models.generate_images(
                model=model, prompt=prompt,
                config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio="16:9", output_mime_type="image/jpeg"),
            )
        return gemini.models.generate_content(
            model=model, contents=prompt,
            config=types.GenerateContentConfig(
                response_modalities=["TEXT", "IMAGE"],
                max_output_tokens=4096,
                image_config=types.ImageConfig(aspect_ratio="16:9", image_size=settings.CINEMATIC_IMAGE_SIZE),
            ),
        )

    response = None
    last = "no attempt"
    for attempt in range(1, 5):
        try:
            response = _once()
            break
        except Exception as exc:
            if classify_error(exc) == "deterministic":
                raise
            last = str(exc)[:200]
            if attempt == 4:
                raise RateLimitExhausted(provider, model, operation, attempt, last) from exc
            print(f"[keyframe] {operation} waiting 20s", flush=True)
            time.sleep(20)
    if model.startswith("imagen-"):
        dest.write_bytes(response.generated_images[0].image.image_bytes)
        return
    for part in response.parts or []:
        if not part.thought and part.inline_data and (part.inline_data.mime_type or "").startswith("image/"):
            dest.write_bytes(part.inline_data.data)
            return
    raise RuntimeError("image model returned no image")


def render_veo_take(veo, storage, budget, *, prompt: str, dest: Path, remote: str, shot_id: str,
                    seed: int, first: str | None, last: str | None, extend: str | None) -> str:
    result = veo.generate_shot(
        prompt=prompt, output_uri=remote, duration=VEO_CLIP_SECONDS, shot_id=shot_id,
        aspect_ratio="16:9", generate_audio=False, negative_prompt=NEGATIVE, seed=seed,
        resolution=settings.CINEMATIC_VEO_RESOLUTION,
        compression_quality=settings.CINEMATIC_VEO_COMPRESSION, fps=24,
        first_frame=None if extend else first,
        last_frame=None if extend else last,
        extend_video=extend,
        timeout_seconds=settings.PROMO_VEO_TIMEOUT_SECONDS,
        before_submit=lambda: budget.reserve("veo", shot_id, VEO_CLIP_SECONDS),
    )
    if result.status != "completed" or not result.artifact_uri:
        raise RuntimeError(result.error or result.status)
    storage.download(result.artifact_uri, str(dest), max_bytes=180 * 1024 * 1024)
    return result.artifact_uri


def generate_score(gemini, budget, model: str, prompt: str, dest: Path) -> None:
    """Ask a Lyria model for original music. Raises if the response has no audio bytes."""
    import base64

    def _call():
        return gemini.interactions.create(model=model, input=prompt, response_modalities=["audio"])

    interaction = call_with_retry(
        _call, "lyria", model, "score", max_attempts=1,
        before_attempt=lambda: budget.reserve("lyria", "score", 1),
    )
    audio = _audio_bytes(interaction, base64)
    if not audio:
        raise RuntimeError("music model returned no audio bytes")
    dest.write_bytes(audio)


def _audio_bytes(interaction, base64) -> bytes | None:
    payload = interaction.model_dump(mode="json") if hasattr(interaction, "model_dump") else {}
    return _walk(payload, base64)


def _walk(node, base64) -> bytes | None:
    if isinstance(node, dict):
        mime = str(node.get("mime_type") or node.get("mimeType") or "")
        data = node.get("data")
        if isinstance(data, str) and mime.startswith("audio"):
            return base64.b64decode(data)
        for value in node.values():
            found = _walk(value, base64)
            if found:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _walk(value, base64)
            if found:
                return found
    return None
