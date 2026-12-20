"""Apply format and subject decisions to the existing shot and Bible contracts."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from .intelligence.knowledge import detect_category, retrieve
from .intelligence.models import ProductionBible
from .intelligence.roles import Screenwriter
from .schema import CinematicRequest, ShotPlan, Treatment, _sentences, allocate_shots, _section_at, assign_continuity


class Direction(BaseModel):
    genre: str
    reason: str
    arc: list[str]
    camera: str
    sound: str
    risk: str
    pace: float = Field(ge=1.5, le=4)
    threshold: int = Field(ge=6, le=10)
    category: str
    guidance: dict[str, str]


def direct(request: CinematicRequest) -> Direction:
    profiles = yaml.safe_load((Path(__file__).parents[2] / "config/profiles.yaml").read_text())
    text = (request.story + " " + request.tone).lower()
    genre = next((g for g, row in profiles.items() if re.search(r"\b(?:" + row[0] + r")\b", text)), None)
    reason = "explicit genre cue" if genre else "inferred from brand and duration"
    genre = genre or ("product" if request.company else "feature" if request.duration > 600 else "short")
    _, arc, camera, sound, risk, pace, threshold = profiles[genre]
    category = detect_category(text)
    advice = retrieve(category, max_entries=1)[0]
    return Direction(genre=genre, reason=f"{reason}. Use {camera} to protect against {risk}.",
                     arc=arc.split(" / "), camera=camera, sound=sound, risk=risk, pace=pace,
                     threshold=threshold, category=category, guidance={
                         **advice, "source":"vidgen/cinematic/intelligence/knowledge.py", "license":"original in-house",
                         "version":"1", "decision":"hero framing"})


def compile_shots(state: dict[str, Any], request: CinematicRequest, treatment: Treatment) -> None:
    direction = Direction.model_validate(state["direction"])
    bible = ProductionBible.model_validate(state["production_bible"])
    bible.audio_direction = direction.sound
    state["script"] = Screenwriter()(bible, bible.selected_concept)
    beats = _sentences(request.story)
    slots = allocate_shots(request.duration, treatment.sound_plan.bpm, direction.pace)
    originals = treatment.shots
    drop = treatment.sound_plan.silence["end"]
    hero = min(range(len(slots)), key=lambda i: abs(slots[i]["start"] - drop))
    shots: list[ShotPlan] = []
    scenes: dict[int, dict[str, Any]] = {}
    for i, slot in enumerate(slots):
        ratio = i / max(1, len(slots) - 1)
        beat = round(ratio * (len(beats)-1))
        shot = originals[round(ratio * (len(originals)-1))].model_copy(deep=True)
        if shots and shot.index == originals[round((i-1) / (len(slots)-1) * (len(originals)-1))].index:
            shot.role = "reaction insert"
            shot.action = f"Show the consequence of {beats[beat]} from the same side of the axis. Hold through the reaction."
        shot.index = i + 1
        shot.start, shot.duration = slot["start"], slot["duration"]
        shot.hero = i == hero
        shot.section = _section_at(shot.start, shot.duration, treatment.sound_plan)
        shot.speed_ramp = False
        act = min(2, int(3 * ratio))
        scene = int(shot.start // 30) + 1
        if scene not in scenes:
            scenes[scene] = dict(act=act+1, sequence=1+(scene-1)//4, scene=scene, shots=[])
        scenes[scene]["shots"].append(i+1)
        shot.scene = scene
        shot.bible_refs = [subject.id for subject in bible.subjects]
        shot.intent = direction.arc[act]
        if shot.hero:
            shot.focal_x = .5
        detail = direction.guidance["content"] if shot.hero else ""
        shot.action = (f"{beats[beat]} {shot.intent.capitalize()} through {shot.role}. "
                       f"{direction.camera}. {shot.action} {detail}").strip()
        shots.append(shot)
    treatment.shots = shots
    treatment.device = state["concepts"][state["selected_concept"]-1]["device"]
    assign_continuity(shots, treatment.device)
    state["scenes"] = list(scenes.values())
    bible.narrative_state = beats
    state["production_bible"] = bible.model_dump()
    state["treatment"] = treatment.model_dump()
