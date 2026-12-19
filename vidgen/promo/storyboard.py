"""Paid-editor storyboard schema: rapid beat-synced cuts, strict single text layer, client media only."""
from __future__ import annotations

import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .brief import Brief

BEATS = ("hook", "problem", "solution", "proof", "cta")
Motion = Literal["push_in", "pull_back", "pan_left", "pan_right", "steam", "light_sweep", "whip_pan", "static"]
Source = Literal["client_video", "image_to_video", "ken_burns_accent", "end_card"]
EditTechnique = Literal["trim", "speed_ramp", "punch_in", "match_cut", "ken_burns_accent", "fallback_crop", "end_card"]
TextLayer = Literal["headline", "captions", "none"]
SfxCue = Literal["none", "whoosh", "hit", "riser"]
Headline = Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]

MAX_HOLD_SECONDS = 3.0
MAX_HOOK_SECONDS = 1.5
MAX_KEN_BURNS_ACCENT_SECONDS = 1.0
MIN_CUTS_PER_30S = 12


def words(text: str) -> list[str]:
    cleaned = re.sub(r"\[pause\]", " ", text or "", flags=re.I)
    return [part for part in cleaned.split() if any(char.isalnum() for char in part)]


def min_cuts_for_duration(duration: int) -> int:
    return max(6, round(MIN_CUTS_PER_30S * duration / 30))


class Shot(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    beat: Literal["hook", "problem", "solution", "proof", "cta"]
    duration: float = Field(ge=0.5, le=MAX_HOLD_SECONDS)
    source: Source
    asset_index: int | None = Field(default=None, ge=1, le=8)
    motion: Motion = "push_in"
    edit_technique: EditTechnique = "trim"
    crop_variant: int = Field(default=0, ge=0, le=5)
    headline: Headline = ""
    voiceover: str = Field(default="", max_length=220)
    text_layer: TextLayer = "none"
    sfx: SfxCue = "none"
    visual: str = Field(default="", max_length=450)

    @model_validator(mode="after")
    def valid_shot(self):
        if self.headline and (not 1 <= len(self.headline.split()) <= 6 or len(self.headline.splitlines()) > 1):
            raise ValueError("headlines must be a single line of 1–6 words")
        if self.voiceover and len(self.voiceover.splitlines()) > 1:
            raise ValueError("voiceover must be a single line")
        if self.beat == "hook" and self.duration >= MAX_HOOK_SECONDS:
            raise ValueError(f"hook shot must be under {MAX_HOOK_SECONDS}s (got {self.duration}s)")
        if self.source == "ken_burns_accent" and self.duration > MAX_KEN_BURNS_ACCENT_SECONDS:
            raise ValueError(f"Ken Burns accent is allowed only up to {MAX_KEN_BURNS_ACCENT_SECONDS}s, never as a whole shot")
        if self.source in ("client_video", "image_to_video", "ken_burns_accent") and self.asset_index is None:
            raise ValueError("every visual shot must reference a 1-based client photo or video clip")
        if self.source == "end_card" and self.asset_index is not None:
            raise ValueError("the end card has no client asset index")
        if self.text_layer == "headline" and not self.headline:
            raise ValueError("text_layer='headline' requires a non-empty headline")
        if self.text_layer == "captions" and not words(self.voiceover):
            raise ValueError("text_layer='captions' requires spoken voiceover text")
        if self.source == "image_to_video" and re.search(
            r"\b(?:text (?:that reads|reading)|caption (?:with|reading)|"
            r"(?:show|display|render|spell|write|include|featuring)\s+(?:a |the )?"
            r"(?:logo|letters|price|phone number|url|website address|on-screen text))\b|https?://",
            self.visual, re.I,
        ):
            raise ValueError("visual prompts cannot ask the model to render brand or text details")
        return self


class Storyboard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shots: list[Shot] = Field(min_length=7, max_length=24)

    @model_validator(mode="after")
    def valid_structure(self):
        if self.shots[0].beat != "hook" or self.shots[0].duration >= MAX_HOOK_SECONDS:
            raise ValueError(f"first shot must be a hook under {MAX_HOOK_SECONDS}s")
        if self.shots[-1].source != "end_card" or self.shots[-1].beat != "cta":
            raise ValueError("the final shot must be a CTA end_card")
        if not 1.5 <= self.shots[-1].duration <= MAX_HOLD_SECONDS:
            raise ValueError(f"end card must last 1.5s to {MAX_HOLD_SECONDS}s")
        if any(s.source == "end_card" for s in self.shots[:-1]):
            raise ValueError("the end card must be last")
        if any(s.duration > MAX_HOLD_SECONDS for s in self.shots):
            raise ValueError(f"no shot may be held longer than {MAX_HOLD_SECONDS}s")
        # Beats must progress monotonically through BEATS.
        order = {beat: idx for idx, beat in enumerate(BEATS)}
        positions = [order[s.beat] for s in self.shots]
        if positions != sorted(positions):
            raise ValueError("beats must progress in narrative order: hook -> problem -> solution -> proof -> cta")
        return self

    def for_brief(self, brief: Brief) -> Storyboard:
        total = sum(s.duration for s in self.shots)
        if not math.isclose(total, brief.duration, abs_tol=0.05):
            raise ValueError(f"shot durations sum to {total:.2f}s, expected {brief.duration}s")
        required_cuts = min_cuts_for_duration(brief.duration)
        if len(self.shots) - 1 < required_cuts:
            raise ValueError(f"need at least {required_cuts} cuts for a {brief.duration}s ad (got {len(self.shots) - 1})")
        hook = self.shots[0]
        brand = re.sub(r"[^\w]+", " ", brief.business_name.casefold()).strip()
        for line in (hook.headline, hook.voiceover):
            phrase = re.sub(r"[^\w]+", " ", line.casefold()).strip()
            if brand and phrase and (phrase == brand or phrase.startswith(brand + " ")):
                raise ValueError("the hook must not start with the brand name")
        for shot in self.shots:
            if shot.source == "client_video":
                if brief.clips and (shot.asset_index is None or shot.asset_index > len(brief.clips)):
                    raise ValueError(f"{shot.beat} refers to a missing client video clip ({shot.asset_index})")
            elif shot.source in ("image_to_video", "ken_burns_accent"):
                if brief.images and (shot.asset_index is None or shot.asset_index > len(brief.images)):
                    raise ValueError(f"{shot.beat} refers to a missing client photo ({shot.asset_index})")
        return self


def _natural_voice_lines(brief: Brief) -> list[str]:
    """Natural, conversational spoken English with pauses marked; no ad clichés."""
    if brief.voiceover_lines:
        return [" ".join(line.split()) for line in brief.voiceover_lines]
    if not brief.language.startswith("en-"):
        return [
            brief.product_or_service,
            brief.offer,
            brief.business_name,
            brief.cta_text,
        ]
    product = brief.product_or_service.rstrip(".")
    offer = brief.offer.rstrip(".")
    return [
        "Still skipping breakfast?",
        "Mornings move fast... and you're already running late.",
        f"Stop by {brief.business_name}.",
        f"Grab {product.lower()}... made right when you order.",
        f"{offer}.",
        f"{brief.cta_text.rstrip('.')}.",
    ]


def _kinetic_headlines(brief: Brief) -> list[str]:
    if brief.headlines:
        return [" ".join(h.split()[:6])[:80] for h in brief.headlines]
    offer_short = brief.offer if len(brief.offer.split()) <= 6 else " ".join(brief.offer.split()[:5])
    return [
        "Still skipping breakfast?",
        "Mornings move fast",
        brief.product_or_service[:48],
        "Fresh. Fast. Worth it.",
        offer_short,
        brief.cta_text,
    ]


def _split_into_clauses(lines: list[str], count: int) -> list[str]:
    """Distribute voice lines across shots cleanly, leaving breathing shots silent."""
    clauses: list[str] = []
    for line in lines:
        # Split long lines on sentence breaks or pauses so each spoken shot is punchy.
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\.\.\.\s*", line) if p.strip()]
        clauses.extend(parts or [line])
    if len(clauses) >= count:
        return clauses[:count]
    # Spread clauses across shots with intentional silent visual-impact beats.
    slots = [""] * count
    step = count / max(1, len(clauses))
    for i, clause in enumerate(clauses):
        idx = min(count - 1, round(i * step))
        while idx < count and slots[idx]:
            idx += 1
        if idx < count:
            slots[idx] = clause
    return slots


def offline_plan(brief: Brief, bpm: float = 92.0) -> Storyboard:
    """Build a paid-editor beat-synced storyboard: 14 shots (13 cuts) for 30s, 8 shots (7 cuts) for 15s."""
    use_vo = brief.uses_voiceover
    has_clips = len(brief.clips) > 0
    has_images = len(brief.images) > 0

    # Template durations strictly obeying: hook < 1.5s, all shots <= 3.0s, sum == duration.
    if brief.duration == 30:
        # 14 shots = 13 cuts (>= 12 cuts per 30s). Hook = 1.25s. Max hold = 2.75s.
        # One 1.0s ken_burns_accent (if images exist), end_card = 2.50s.
        template = [
            ("hook",     1.25, "punch_in",         "push_in",     "hit"),
            ("problem",  2.00, "trim",             "pan_right",   "whoosh"),
            ("problem",  2.25, "speed_ramp",       "push_in",     "none"),
            ("problem",  2.00, "match_cut",        "pan_left",    "whoosh"),
            ("solution", 1.00, "ken_burns_accent", "push_in",     "riser"),
            ("solution", 2.50, "speed_ramp",       "pull_back",   "hit"),
            ("solution", 2.25, "punch_in",         "light_sweep", "whoosh"),
            ("solution", 2.25, "match_cut",        "pan_right",   "none"),
            ("proof",    2.25, "trim",             "steam",       "whoosh"),
            ("proof",    2.50, "speed_ramp",       "push_in",     "none"),
            ("proof",    2.25, "punch_in",         "pan_left",    "whoosh"),
            ("proof",    2.50, "match_cut",        "pull_back",   "riser"),
            ("cta",      2.50, "punch_in",         "light_sweep", "hit"),
            ("cta",      2.50, "end_card",         "light_sweep", "hit"),
        ]
    else:
        # 15s: 8 shots = 7 cuts (>= 6 cuts = 14 cuts/30s). Hook = 1.25s. Max hold = 2.25s.
        template = [
            ("hook",     1.25, "punch_in",         "push_in",     "hit"),
            ("problem",  2.00, "speed_ramp",       "pan_right",   "whoosh"),
            ("problem",  1.75, "match_cut",        "pan_left",    "none"),
            ("solution", 1.00, "ken_burns_accent", "push_in",     "riser"),
            ("solution", 2.25, "speed_ramp",       "pull_back",   "hit"),
            ("proof",    2.25, "punch_in",         "light_sweep", "whoosh"),
            ("proof",    2.25, "match_cut",        "steam",       "riser"),
            ("cta",      2.25, "end_card",         "light_sweep", "hit"),
        ]

    # Assert template sum matches brief.duration exactly.
    assert math.isclose(sum(row[1] for row in template), brief.duration, abs_tol=1e-6)

    raw_headlines = _kinetic_headlines(brief)
    spoken_slots = _split_into_clauses(_natural_voice_lines(brief), len(template) - 1) if use_vo else [""] * (len(template) - 1)
    # Keep end card silent or let final CTA line finish cleanly before/on end card.
    spoken_slots.append("")

    shots: list[Shot] = []
    for idx, (beat, dur, technique, motion, sfx) in enumerate(template):
        if technique == "end_card":
            shots.append(Shot(
                beat="cta",
                duration=dur,
                source="end_card",
                asset_index=None,
                motion=motion,
                edit_technique="end_card",
                crop_variant=0,
                headline="",
                voiceover="",
                text_layer="none",
                sfx=sfx,
            ))
            continue

        # Choose client_video or image_to_video (or ken_burns_accent <= 1.0s if image available).
        if technique == "ken_burns_accent" and has_images and dur <= MAX_KEN_BURNS_ACCENT_SECONDS:
            source: Source = "ken_burns_accent"
            asset_index = (idx % len(brief.images)) + 1 if brief.images else 1
        elif has_clips and (not has_images or idx % 2 == 0):
            source = "client_video"
            asset_index = (idx % len(brief.clips)) + 1
        else:
            source = "image_to_video"
            asset_index = (idx % len(brief.images)) + 1 if brief.images else 1
            if technique == "ken_burns_accent":
                technique = "punch_in"

        crop_variant = idx % 4
        vo_line = spoken_slots[idx] if use_vo else ""
        # Ensure hook voiceover/headline never starts with brand name.
        headline_text = raw_headlines[idx % len(raw_headlines)]
        if idx == 0:
            brand_lc = brief.business_name.casefold()
            if headline_text.casefold().startswith(brand_lc):
                headline_text = "Wait for this"
            if vo_line.casefold().startswith(brand_lc):
                vo_line = "Wait for this."

        # Enforce strictly ONE on-screen text layer at a time:
        # - If voiceover is spoken on this shot -> text_layer="captions" (headline NOT rendered)
        # - If no voiceover on this shot -> text_layer="headline" (kinetic headline) or "none"
        if use_vo:
            if vo_line:
                text_layer: TextLayer = "captions"
                shown_headline = ""
            else:
                text_layer = "headline" if idx in (0, 4, 12) else "none"
                shown_headline = headline_text if text_layer == "headline" else ""
        else:
            text_layer = "headline"
            shown_headline = headline_text

        shots.append(Shot(
            beat=beat,
            duration=dur,
            source=source,
            asset_index=asset_index,
            motion=motion,
            edit_technique=technique,
            crop_variant=crop_variant,
            headline=shown_headline,
            voiceover=vo_line,
            text_layer=text_layer,
            sfx=sfx,
            visual=f"Dynamic {motion.replace('_', ' ')} commercial shot showcasing {brief.product_or_service}, {brief.tone} lighting.",
        ))

    return Storyboard(shots=shots).for_brief(brief)
