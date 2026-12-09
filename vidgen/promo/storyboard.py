"""Storyboard schema shared by Gemini and the local fallback."""
from __future__ import annotations

import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .brief import Brief

BEATS = ("hook", "problem", "solution", "proof", "cta")
Motion = Literal["push_in", "pull_back", "pan_left", "pan_right", "steam", "light_sweep", "static"]
Source = Literal["photo", "clip", "animate", "keyframe", "b_roll", "end_card"]
Headline = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


def words(text: str) -> list[str]:
    return [part for part in text.split() if any(char.isalnum() for char in part)]


class Shot(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    beat: Literal["hook", "problem", "solution", "proof", "cta"]
    duration: float = Field(ge=1, le=20)
    source: Source
    asset_index: int | None = Field(default=None, ge=1, le=8)
    motion: Motion
    headline: Headline
    voiceover: str = Field(min_length=1, max_length=220)
    visual: str = Field(default="", max_length=450)

    @model_validator(mode="after")
    def valid_shot(self):
        if not 1 <= len(self.headline.split()) <= 6 or not words(self.voiceover):
            raise ValueError("headlines must be 1–6 words and voiceover must contain speech")
        if self.beat == "hook" and len(words(self.voiceover)) > 5:
            raise ValueError("the two-second hook can carry at most five spoken words")
        if len(self.headline.splitlines()) > 1 or len(self.voiceover.splitlines()) > 1:
            raise ValueError("headlines and voiceover must each be a single line")
        if self.source in ("photo", "clip") and self.asset_index is None:
            raise ValueError("client media needs a 1-based asset_index")
        if self.source in ("b_roll", "keyframe", "end_card") and self.asset_index is not None:
            raise ValueError("generated material and the end card have no client asset index")
        if self.source in ("keyframe", "b_roll") or (self.source == "animate" and self.asset_index is None):
            if not self.visual:
                raise ValueError("generated keyframes or b-roll need a visual description")
        if self.source in ("b_roll", "keyframe", "animate") and re.search(
            r"\b(?:text (?:that reads|reading)|caption (?:with|reading)|"
            r"(?:show|display|render|spell|write|include|featuring)\s+(?:a |the )?"
            r"(?:logo|letters|price|phone number|url|website address|on-screen text))\b|https?://",
            self.visual, re.I,
        ):
            raise ValueError("visual prompts cannot ask the model to render brand or text details")
        return self


class Storyboard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shots: list[Shot] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def valid_structure(self):
        if tuple(s.beat for s in self.shots) != BEATS:
            raise ValueError("use exactly these beats in order: hook, problem, solution, proof, cta")
        if self.shots[0].duration != 2:
            raise ValueError("the hook must occupy the first two seconds")
        if self.shots[-1].source != "end_card" or self.shots[-1].duration < 2:
            raise ValueError("the last shot must be an end card lasting at least two seconds")
        if any(s.source == "end_card" for s in self.shots[:-1]):
            raise ValueError("the end card must be last")
        if any(s.source == "b_roll" and s.beat not in ("problem", "proof") for s in self.shots):
            raise ValueError("text-to-video is limited to secondary b-roll")
        if self.shots[2].source not in ("photo", "clip", "animate") or self.shots[2].asset_index is None:
            raise ValueError("the product hero must come from client media")
        return self

    def for_brief(self, brief: Brief) -> Storyboard:
        if not math.isclose(sum(s.duration for s in self.shots), brief.duration, abs_tol=0.001):
            raise ValueError("shot durations must sum to the requested ad duration")
        hook = self.shots[0]
        brand = re.sub(r"[^\w]+", " ", brief.business_name.casefold()).strip()
        for line in (hook.headline, hook.voiceover):
            phrase = re.sub(r"[^\w]+", " ", line.casefold()).strip()
            if brand and (phrase == brand or phrase.startswith(brand + " ")):
                raise ValueError("the hook must not start with the brand name")
        for shot in self.shots:
            count = len(brief.clips if shot.source == "clip" else brief.images)
            if shot.asset_index is not None and shot.asset_index > count:
                raise ValueError(f"{shot.beat} refers to a missing {shot.source} asset")
        return self


def offline_plan(brief: Brief) -> Storyboard:
    """Use supplied facts and general calls to action when Gemini is unavailable."""
    english = brief.language.startswith("en-")
    copy = ["Ready for more?", f"Looking for {brief.product_or_service.rstrip('.')}?",
            f"Meet {brief.business_name}.", brief.offer, brief.cta_text]
    if not english:
        question = " ".join(brief.product_or_service.split()[:4]) + "?"
        copy = [question, brief.product_or_service, brief.business_name, brief.offer, brief.cta_text]
    if not brief.voiceover_lines and copy[0].casefold().startswith(brief.business_name.casefold()):
        copy[0] = "Take a look." if english else brief.offer.split()[0] + "?"
    lines = brief.voiceover_lines or copy
    headings = brief.headlines or [
        lines[0], "Need a better option?" if english else lines[1], brief.product_or_service,
        (brief.offer if len(brief.offer.split()) <= 6 or not english else "See the offer"), brief.cta_text,
    ]
    durations = (2, 3, 4, 3, 3) if brief.duration == 15 else (2, 7, 8, 8, 5)
    shots = []
    for i, beat in enumerate(BEATS):
        source = "photo"
        index = i % len(brief.images) + 1
        motion = ("push_in", "pan_right", "pull_back", "pan_left", "static")[i]
        if brief.clips and beat in ("hook", "solution"):
            source, index = "clip", (i // 2) % len(brief.clips) + 1
        if beat == "cta":
            source, index = "end_card", None
        headline = " ".join(headings[i].split()[:6])[:80]
        shots.append(Shot(beat=beat, duration=durations[i], source=source, asset_index=index,
                          motion=motion, headline=headline, voiceover=" ".join(lines[i].split())))
    return Storyboard(shots=shots).for_brief(brief)
