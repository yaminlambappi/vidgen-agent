"""Paid calls for cinematic mode. Simulation never imports this module's clients."""
from __future__ import annotations

import base64
import binascii
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from vidgen.config import settings
from vidgen.utils.retry import call_with_retry

from .audio_sources import AudioResponse
from .budget import Budget
from .schema import NEGATIVE, VEO_CLIP_SECONDS, CinematicError

if TYPE_CHECKING:
    from google.genai import Client

    from vidgen.providers.storage import CloudStorageProvider
    from vidgen.providers.video import VeoVideoGenerator


def client(location: str) -> Client:
    from google import genai
    from google.genai import types

    return genai.Client(
        vertexai=True, project=settings.GOOGLE_CLOUD_PROJECT, location=location,
        http_options=types.HttpOptions(
            timeout=settings.CINEMATIC_GEMINI_TIMEOUT_SECONDS * 1000,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


def gemini_json(gemini: Client, budget: Budget, prompt: str, operation: str) -> dict[str, Any]:
    from google.genai import types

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
    budget.checkpoint(operation,status="completed",model=settings.PROMO_GEMINI_MODEL,
                      prompt_version="concepts-v1.txt",
                      tokens=getattr(getattr(response,"usage_metadata",None),"total_token_count",None))
    payload = json.loads(response.text or "")
    if not isinstance(payload, dict):
        raise CinematicError("expected a JSON object")
    return payload


def list_model_names(gemini: Client) -> list[str]:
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
        "gemini-3-pro-image",
        "gemini-3.1-flash-image",
        "gemini-3.1-pro-image",
        "imagen-3.0-generate-002",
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


def _image_bytes(response: Any) -> tuple[bytes | None, str]:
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


def generate_keyframe(gemini: Client, budget: Budget, model: str, prompt: str, dest: Path,
                      operation: str, attempt: int = 1) -> None:
    from google.genai import types

    from vidgen.utils.retry import RateLimitExhausted, classify_error

    dest.parent.mkdir(parents=True, exist_ok=True)
    provider = "imagen" if model.startswith("imagen-") else "gemini_image"
    budget.reserve(provider, operation)

    def _once() -> types.GenerateImagesResponse | types.GenerateContentResponse:
        if model.startswith("imagen-"):
            generated: types.GenerateImagesResponse = gemini.models.generate_images(
                model=model, prompt=prompt,
                config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio="16:9", output_mime_type="image/jpeg"),
            )
            return generated
        config = types.GenerateContentConfig(
            response_modalities=["TEXT", "IMAGE"],
            max_output_tokens=4096,
            image_config=types.ImageConfig(aspect_ratio="16:9", image_size="1K"),
        )
        return gemini.models.generate_content(model=model, contents=prompt, config=config)

    try:
        response = _once()
    except Exception as exc:
        if classify_error(exc) == "deterministic":
            raise
        raise RateLimitExhausted(provider, model, operation, attempt, str(exc)[:200]) from exc

    if model.startswith("imagen-"):
        images = getattr(response, "generated_images", None) or []
        data = images[0].image.image_bytes if images and images[0].image else None
        note = "" if data else "imagen returned no image"
    else:
        data, note = _image_bytes(response)
        
    if data:
        dest.write_bytes(data)
        return
    raise RateLimitExhausted(provider, model, operation, attempt, note)


def render_veo_take(veo: VeoVideoGenerator, storage: CloudStorageProvider, budget: Budget, *,
                    prompt: str, dest: Path, remote: str, shot_id: str,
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
        ledger=budget,
    )
    if result.status != "completed" or not result.artifact_uri:
        raise RuntimeError(result.error or result.status)
    storage.download(result.artifact_uri, str(dest), max_bytes=180 * 1024 * 1024)
    return result.artifact_uri


def generate_voice(voice: str, language: str, line: str) -> AudioResponse:
    """Single synchronous submission. The caller owns reservation and recovery."""
    from google.cloud import texttospeech

    response = texttospeech.TextToSpeechClient().synthesize_speech(
        input=texttospeech.SynthesisInput(text=line),
        voice=texttospeech.VoiceSelectionParams(language_code=language, name=voice),
        audio_config=texttospeech.AudioConfig(
            audio_encoding=texttospeech.AudioEncoding.LINEAR16, sample_rate_hertz=48000,
        ),
        retry=None,
        timeout=120,
    )
    return AudioResponse(content=response.audio_content)


def generate_score(model: str, region: str, prompt: str) -> AudioResponse:
    """Return the original provider bytes and receipt ID without implicit resubmission."""
    with client(region) as connection:
        interactions = connection.interactions
        # In google-genai 2.20 the interactions transport maps attempts=1 to
        # one retry in addition to the initial POST. Disable that retry explicitly.
        interactions.sdk_configuration.retry_config = None
        interaction = interactions.create(
            model=model, input=prompt, stream=False,
            response_format=[{"type": "audio", "mime_type": "audio/wav", "delivery": "inline"}],
        )
        if not hasattr(interaction, "model_dump"):
            raise RuntimeError("expected a synchronous score response")
        payload = interaction.model_dump(mode="json")
    if payload.get("status") != "completed":
        return AudioResponse(content=b"", operation_id=payload.get("id"), confirmed=False)
    outputs = payload.get("outputs") or [
        step for step in payload.get("steps") or [] if step.get("type") == "model_output"
    ]
    try:
        audio = _audio_bytes(outputs)
    except binascii.Error:
        audio = None
    return AudioResponse(content=audio or b"", operation_id=payload.get("id"))


def _audio_bytes(node: Any) -> bytes | None:
    if isinstance(node, dict):
        mime = str(node.get("mime_type") or node.get("mimeType") or "")
        data = node.get("data")
        if isinstance(data, str) and mime.startswith("audio"):
            return base64.b64decode(data, validate=True)
        for value in node.values():
            found = _audio_bytes(value)
            if found:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _audio_bytes(value)
            if found:
                return found
    return None
