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


def _image_bytes(response) -> tuple[bytes | None, str]:
    """Pull the first real image out of a Gemini response, plus any text the model sent instead."""
    notes: list[str] = []
    images: list[tuple[bool, bytes]] = []
    parts = list(getattr(response, "parts", None) or [])
    for candidate in getattr(response, "candidates", None) or []:
        reason = getattr(candidate, "finish_reason", None)
        if reason:
            notes.append(f"finish={reason}")
        content = getattr(candidate, "content", None)
        parts.extend(getattr(content, "parts", None) or [])
    seen: set[int] = set()
    for part in parts:
        if id(part) in seen:
            continue
        seen.add(id(part))
        text = getattr(part, "text", None)
        if text:
            notes.append(str(text).replace("\n", " ")[:160])
        blob = getattr(part, "inline_data", None)
        data = getattr(blob, "data", None) if blob is not None else None
        mime = (getattr(blob, "mime_type", None) or "") if blob is not None else ""
        if data and (not mime or mime.startswith("image/")):
            images.append((bool(getattr(part, "thought", False)), data))
    if images:
        images.sort(key=lambda item: item[0])
        return images[0][1], ""
    return None, " ".join(notes)[:240] or "image model returned no image"


def generate_keyframe(gemini, budget, model: str, prompt: str, dest: Path, operation: str) -> None:
    from google.genai import types

    from vidgen.utils.retry import RateLimitExhausted, classify_error

    dest.parent.mkdir(parents=True, exist_ok=True)
    provider = "imagen" if model.startswith("imagen-") else "gemini_image"
    budget.reserve(provider, operation)

    def _once(attempt: int):
        if model.startswith("imagen-"):
            return gemini.models.generate_images(
                model=model, prompt=prompt,
                config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio="16:9", output_mime_type="image/jpeg"),
            )
        # 2K is requested first. Later attempts drop the size and disable thinking so the image is not crowded out.
        image_config = {"aspect_ratio": "16:9"}
        if attempt < 3 and settings.CINEMATIC_IMAGE_SIZE:
            image_config["image_size"] = settings.CINEMATIC_IMAGE_SIZE
        config = dict(
            response_modalities=["TEXT", "IMAGE"],
            max_output_tokens=8192,
            image_config=types.ImageConfig(**image_config),
        )
        if attempt < 3:
            config["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        return gemini.models.generate_content(model=model, contents=prompt, config=types.GenerateContentConfig(**config))

    last = "no attempt"
    for attempt in range(1, 5):
        try:
            response = _once(attempt)
        except Exception as exc:
            if classify_error(exc) == "deterministic" and "thinking" not in str(exc).lower():
                raise
            last = str(exc)[:200]
            if attempt == 4:
                raise RateLimitExhausted(provider, model, operation, attempt, last) from exc
            print(f"[keyframe] {operation} waiting 20s ({last})", flush=True)
            time.sleep(20)
            continue
        if model.startswith("imagen-"):
            images = getattr(response, "generated_images", None) or []
            data = images[0].image.image_bytes if images and images[0].image else None
            note = "" if data else "imagen returned no image"
        else:
            data, note = _image_bytes(response)
        if data:
            dest.write_bytes(data)
            return
        last = note
        if attempt == 4:
            raise RateLimitExhausted(provider, model, operation, attempt, last)
        print(f"[keyframe] {operation} waiting 20s ({last})", flush=True)
        time.sleep(20)
    raise RateLimitExhausted(provider, model, operation, 4, last)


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
