"""Cinematic story planning for text-to-video ads. Veo 3.1 renders 8-second segments; the last one is trimmed."""
from __future__ import annotations

import math

from pydantic import BaseModel, Field, model_validator

from .research import Dossier

SEGMENT_SECONDS = 8  # Veo 3.1 text-to-video clip length
MIN_DURATION = 8
MAX_DURATION = 180
NEGATIVE_PROMPT = (
    "text, lettering, captions, subtitles, logos, brand badges, emblems, watermarks, readable signage, "
    "license plates with legible text, warping, flickering, morphing, jump cuts, frozen frames, "
    "cartoon look, CGI look, distorted anatomy, extra limbs"
)
STYLE_RULES = (
    "Photorealistic commercial cinematography, 35mm anamorphic lens, natural motion throughout every frame, "
    "consistent subject and palette across the whole film. No on-screen text, logos, badges, or watermarks."
)


class Segment(BaseModel):
    index: int = Field(ge=1)
    beat: str = Field(min_length=1, max_length=40)
    camera: str = Field(min_length=1, max_length=120)
    veo_prompt: str = Field(min_length=20, max_length=900)


class AdStory(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    logline: str = Field(min_length=1, max_length=240)
    style_bible: str = Field(min_length=20, max_length=600)
    segments: list[Segment] = Field(min_length=1, max_length=40)

    @model_validator(mode="after")
    def sequential(self):
        if [s.index for s in self.segments] != list(range(1, len(self.segments) + 1)):
            raise ValueError("segment indexes must be 1..N in order")
        return self


def validate_duration(duration: int) -> int:
    if not isinstance(duration, int) or not MIN_DURATION <= duration <= MAX_DURATION:
        raise ValueError(f"duration must be an integer from {MIN_DURATION} to {MAX_DURATION} seconds, got {duration}")
    return duration


def segment_count(duration: int) -> int:
    return math.ceil(validate_duration(duration) / SEGMENT_SECONDS)


def segment_seconds(duration: int) -> list[int]:
    """Length of each segment as delivered: 8s each, the final one trimmed to the remainder."""
    count = segment_count(duration)
    return [SEGMENT_SECONDS] * (count - 1) + [duration - SEGMENT_SECONDS * (count - 1)]


def plan_prompt(dossier: Dossier, duration: int) -> str:
    count = segment_count(duration)
    return (
        f"Direct a cinematic {duration}-second promotional film for the business below. "
        f"Write exactly {count} segments (each segment is one continuous {SEGMENT_SECONDS}-second Veo take; "
        "the last one is trimmed). Use a clear arc: hook, reveal, detail, lifestyle, payoff, closing frame. "
        "Each veo_prompt is one continuous shot: subject, action, environment, camera move, light, atmosphere. "
        "Restate the same subject, palette, and setting details in every veo_prompt so the cuts match. "
        "Never render text, logos, or brand badges. Respect claims_to_avoid. Only use facts from verified_facts. "
        "Return JSON: {title, logline, style_bible, segments: [{index, beat, camera, veo_prompt}]}.\n"
        f"Business research: {dossier.model_dump_json(exclude={'user_brief'})}\n"
        f"Client brief: {dossier.user_brief}"
    )


def check_story(story: AdStory, duration: int) -> AdStory:
    if len(story.segments) != segment_count(duration):
        raise ValueError(f"story has {len(story.segments)} segments, expected {segment_count(duration)}")
    return story


def offline_story(dossier: Dossier, duration: int) -> AdStory:
    """Deterministic fallback used in simulation and when planning is unavailable. Uses only the client's words."""
    count = segment_count(duration)
    subject = dossier.business if dossier.business else "the brand"
    beats = [
        ("hook", "slow establishing push-in"),
        ("reveal", "low-angle reveal with a lateral glide"),
        ("detail", "macro slow pan across a key detail"),
        ("lifestyle", "tracking shot through an everyday moment"),
        ("payoff", "rising camera sweep to a wide hero frame"),
        ("closing", "gentle pull-back that settles into stillness"),
    ]
    segments = []
    for i in range(1, count + 1):
        beat, camera = beats[min(i - 1, len(beats) - 1)]
        segments.append(Segment(
            index=i, beat=beat, camera=camera,
            veo_prompt=(f"{subject}, {dossier.user_brief[:200]}. {beat.capitalize()}: {camera}. "
                        "Warm cinematic light, shallow depth of field, realistic motion."),
        ))
    return AdStory(
        title=f"{subject} film", logline=dossier.user_brief[:240] or subject,
        style_bible=f"Cinematic, aspirational, realistic. Tone: {dossier.tone_notes or 'premium and confident'}.",
        segments=segments,
    )


def veo_prompt_for(story: AdStory, segment: Segment) -> str:
    return f"{segment.veo_prompt} Style: {story.style_bible} {STYLE_RULES}"
