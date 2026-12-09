"""Auteur narrative engine: one premise becomes one shot-listed sci-fi short."""
from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, Field

from vidgen.config import FRAMES, settings

SHOT_SECONDS = (5, 10)
MIN_SECONDS = 30
MAX_SECONDS = 60
MIN_SHOTS = 3
MAX_SHOTS = 12

MANDATORY_SUFFIX = (
    "Photorealistic 8k cinematic film stills, shot on 70mm IMAX, anamorphic lenses, "
    "volumetric lighting, dramatic color grading, highly detailed, no text, no watermarks, "
    "no CGI render look"
)
STYLE_LOCK = (
    "Lighting: volumetric haze, harsh neon rim lighting, anamorphic lens flares, high contrast. "
    "Composition: rule of thirds, scale contrast between tiny human figures and colossal structures, "
    "deep depth of field."
)
BASE_NEGATIVES = (
    "cartoon", "anime", "3d render", "CGI look", "video game", "text", "subtitles",
    "watermark", "logo", "vertical framing", "split screen", "black bars",
)

# Narration sits inside its own shot: a short lead after the cut, a breath before the next.
NARRATION_LEAD = 0.35
NARRATION_TAIL = 0.35
# Words per second at speaking rate 1.0 for a slow, deep narrator.
NARRATION_WPS = 2.6
MAX_WORDS = {5: 9, 10: 20}

GRAMMAR = {
    "establishing": (
        "establishing", "ultra-wide", "ultra wide", "extreme wide", "wide shot", "wide angle",
        "aerial", "extreme long", "long shot", "wide",
    ),
    "push_in": (
        "push-in", "push in", "dolly in", "dolly-in", "tracking", "track ", "forward", "creep",
    ),
    "close_up": (
        "close-up", "close up", "closeup", "macro", "extreme close", "insert",
    ),
    "reveal": (
        "reveal", "pull back", "pull-back", "pullback", "crane up", "crane-up", "rack focus",
        "rack-focus", "orbit", "tilt up", "tilt-up", "dolly out", "dolly-out",
    ),
}
_MOTION = (
    "track", "dolly", "push", "pull", "crane", "pan", "tilt", "orbit", "drift", "glide",
    "handheld", "rack focus", "rack-focus", "creep", "sweep", "rise", "descend", "float",
    "forward", "zoom",
)
_VERTICAL = (
    "9:16", "vertical video", "vertical framing", "vertical format", "portrait mode",
    "portrait orientation", "portrait framing",
)
_ON_SCREEN_TEXT = (
    "title card", "text reading", "text that reads", "on-screen text", "caption reading",
    "subtitles", "words appear", "letters spelling",
)

# The sound vocabulary the planner writes in and the engine plays.
SFX_LAYERS = {
    "impact": ("impact", "sub", "bass", "boom", "hit", "slam", "thud", "braam"),
    "horn": ("horn", "foghorn", "blare", "call"),
    "wind": ("wind", "howl", "storm", "dust", "gust", "sand"),
    "hiss": ("hiss", "hydraulic", "steam", "airlock", "pressure", "vent", "pneumatic"),
    "hum": ("hum", "mechanical", "engine", "reactor", "servo", "machine", "generator", "motor"),
    "signal": ("signal", "beep", "radio", "transmission", "ping", "sonar", "telemetry"),
    "static": ("static", "glitch", "interference", "crackle", "distortion"),
    "heartbeat": ("heartbeat", "heart", "pulse", "breath", "breathing"),
    "rumble": ("rumble", "quake", "tremor", "collapse", "debris", "thunder"),
    "alarm": ("alarm", "siren", "klaxon", "warning"),
    "shimmer": ("shimmer", "choir", "ethereal", "chime", "crystal", "resonance"),
}
SCORE_TEXTURES = ("industrial", "cosmic", "dread", "choir", "pulse", "sub_bass", "noir", "glitch", "drone")


class PlanError(ValueError):
    """The model returned a plan that cannot be filmed as specified."""


class Shot(BaseModel):
    shot_id: int
    duration_sec: int
    camera_angle: str
    narration_en: str
    veo_prompt: str
    sfx_cue: str
    start_sec: float = 0.0
    grammar: list[str] = Field(default_factory=list)
    negative_prompt: str = ""


class FilmPlan(BaseModel):
    title: str
    logline: str
    soundscape_theme: str
    shots: list[Shot]
    duration_seconds: int
    frame: str

    def schema_dict(self) -> dict[str, Any]:
        """The plan in the enforced JSON schema, without derived fields."""
        return {
            "title": self.title,
            "logline": self.logline,
            "soundscape_theme": self.soundscape_theme,
            "shots": [
                {
                    "shot_id": shot.shot_id,
                    "duration_sec": shot.duration_sec,
                    "camera_angle": shot.camera_angle,
                    "narration_en": shot.narration_en,
                    "veo_prompt": f"{shot.veo_prompt} --no {shot.negative_prompt}",
                    "sfx_cue": shot.sfx_cue,
                }
                for shot in self.shots
            ],
        }


def check_duration(duration: int) -> int:
    if not MIN_SECONDS <= int(duration) <= MAX_SECONDS or int(duration) % 5:
        raise PlanError(f"a short is {MIN_SECONDS} to {MAX_SECONDS} seconds in 5-second steps, got {duration}")
    return int(duration)


def narration_seconds(text: str, rate: float | None = None) -> float:
    spoken = rate if rate is not None else settings.TTS_SPEAKING_RATE
    if spoken <= 0:
        raise PlanError("speaking rate must be positive")
    words = len(re.findall(r"[A-Za-z0-9']+", text or ""))
    return words / (NARRATION_WPS * spoken)


def classify_camera(camera_angle: str) -> list[str]:
    lowered = f" {camera_angle.casefold()} "
    return [beat for beat, words in GRAMMAR.items() if any(word in lowered for word in words)]


def sfx_layers(cue: str) -> list[str]:
    """Up to three layers named by the cue, in vocabulary order. A cue that names none rumbles."""
    tokens = set(re.split(r"[^a-z0-9]+", (cue or "").casefold()))
    layers = [layer for layer, words in SFX_LAYERS.items() if tokens & set(words)]
    return layers[:3] or ["rumble"]


def _snake(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").casefold()).strip("_")


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _contains(text: str, phrases: tuple[str, ...]) -> str | None:
    lowered = text.casefold()
    return next((phrase for phrase in phrases if phrase in lowered), None)


_ASPECT = {
    "16:9": "Cinematic 16:9 widescreen frame.",
    "2.39:1": "Cinematic 2.39:1 anamorphic widescreen frame, subjects kept inside the central band of a 16:9 plate.",
}


def lock_veo_prompt(raw: str, camera_angle: str, frame: str) -> tuple[str, str]:
    """Carry the widescreen frame, the camera, the house look, and the mandatory suffix into every take.

    Idempotent: a locked prompt with its --no tail locks to itself.
    """
    body = _clean(raw)
    negatives = list(BASE_NEGATIVES)
    match = re.search(r"\s*--no\s+(.*)$", body, flags=re.IGNORECASE)
    if match:
        extra = [part.strip() for part in re.split(r"[,;]", match.group(1)) if part.strip()]
        for item in extra:
            if item.casefold() not in {n.casefold() for n in negatives}:
                negatives.append(item)
        body = body[:match.start()]
    camera = camera_angle.strip(" .")
    for fixed in (MANDATORY_SUFFIX, STYLE_LOCK, *_ASPECT.values(), f"Camera: {camera}."):
        body = re.sub(re.escape(fixed), "", body, flags=re.IGNORECASE)
    body = _clean(body).strip(" ,.;")
    prompt = f"{_ASPECT[frame]} Camera: {camera}. {body}. {STYLE_LOCK} {MANDATORY_SUFFIX}"
    return prompt, ", ".join(negatives)


def system_prompt(duration: int) -> str:
    vocabulary = "; ".join(f"{layer}: {', '.join(words[:4])}" for layer, words in SFX_LAYERS.items())
    caps = ", ".join(f"{seconds}s shot at most {words} words" for seconds, words in MAX_WORDS.items())
    return (
        "You are a master science-fiction director and world-builder in the line of Denis Villeneuve, "
        "Christopher Nolan, and Ridley Scott. You make high-concept short films, not trailers for "
        "products. Genre core: hard sci-fi, cosmic dread, ancient alien archaeology, cyberpunk noir, "
        "quantum anomalies, deep-space isolation, bio-mechanical futures. "
        "From the premise, write one film with one world, one protagonist group, and one escalating "
        "mystery that lands on a reveal. "
        f"The film is exactly {duration} seconds, built from shots of 5 or 10 seconds whose durations sum "
        f"to {duration}. Use between {MIN_SHOTS} and {MAX_SHOTS} shots. "
        "Shot order follows film language: shot 1 is an establishing wide; a slow push-in or tracking shot "
        "comes before the first intense close-up; the final shot is a reveal (pull back, crane up, rack "
        "focus, or orbit). Every camera_angle names the framing and a camera move. "
        "Each veo_prompt is a single continuous take for a video model: subject, action, environment, "
        "camera move, light, atmosphere, in that order. Widescreen only, never vertical. "
        "Lighting: volumetric haze, harsh neon rim light, anamorphic flares, high contrast. "
        "Composition: rule of thirds, tiny humans against colossal structures or ships, deep depth of field. "
        "Restate the same characters, costumes, and world details in every veo_prompt so the shots cut "
        "together. No on-screen text, signs, glyphs that read as letters, logos, or title cards. "
        "Narration is sparse, evocative English in the voice of a deep narrator or helmet comms. "
        f"It must fit inside its shot: {caps}. A shot may have empty narration to let the picture breathe. "
        "At least one shot is narrated. Never explain the plot; imply it. "
        "sfx_cue is snake_case built from this vocabulary so it can be played: "
        f"{vocabulary}. Add 'distant' for sounds far away. "
        "soundscape_theme is snake_case built from: " + ", ".join(SCORE_TEXTURES) + ". "
        "Return only JSON: {\"title\", \"logline\", \"soundscape_theme\", \"shots\": [{\"shot_id\", "
        "\"duration_sec\", \"camera_angle\", \"narration_en\", \"veo_prompt\", \"sfx_cue\"}]}."
    )


def user_prompt(premise: str, duration: int) -> str:
    return (
        f"Premise:\n{premise.strip()}\n\n"
        f"Direct one {duration}-second sci-fi short from this premise. Return the JSON only."
    )


def critic_system_prompt() -> str:
    return (
        "You are the director's editor reviewing a sci-fi short before any picture or voice is generated. "
        "Pass only if: the shots cut together as one world with the same characters and costumes restated; "
        "shot 1 establishes, a push-in leads to a close-up, and the last shot is a genuine reveal; "
        "there is visible scale contrast; narration implies rather than explains; each sfx_cue fits its "
        "picture; nothing asks for on-screen text, logos, or a cartoon or video-game look. "
        "Return only JSON with keys pass (boolean) and reasons (array of short strings). "
        "reasons is empty when pass is true."
    )


def critic_user_prompt(plan: FilmPlan) -> str:
    return json.dumps(plan.schema_dict(), ensure_ascii=False)


def extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            raise PlanError("model did not return JSON") from None
        try:
            data = json.loads(raw[start:end + 1])
        except json.JSONDecodeError as exc:
            raise PlanError("model JSON could not be parsed") from exc
    if not isinstance(data, dict):
        raise PlanError("model JSON must be an object")
    return data


def _shot(raw: Any, index: int, frame: str) -> Shot:
    if not isinstance(raw, dict):
        raise PlanError(f"shot {index} is not an object")
    try:
        seconds = int(raw.get("duration_sec"))
    except (TypeError, ValueError):
        raise PlanError(f"shot {index} needs duration_sec") from None
    if seconds not in SHOT_SECONDS:
        raise PlanError(f"shot {index} is {seconds}s; shots are 5 or 10 seconds")
    camera = _clean(raw.get("camera_angle"))
    narration = _clean(raw.get("narration_en"))
    action = _clean(raw.get("veo_prompt"))
    cue = _snake(raw.get("sfx_cue"))
    if not camera:
        raise PlanError(f"shot {index} needs a camera_angle")
    if not cue:
        raise PlanError(f"shot {index} needs an sfx_cue")
    positive = re.split(r"\s--no\s", action, maxsplit=1, flags=re.IGNORECASE)[0]
    if len(positive.split()) < 12:
        raise PlanError(f"shot {index} veo_prompt is too thin to film")
    vertical = _contains(f"{camera} {positive}", _VERTICAL)
    if vertical:
        raise PlanError(f"shot {index} asks for {vertical}; the film is widescreen")
    text = _contains(positive, _ON_SCREEN_TEXT)
    if text:
        raise PlanError(f"shot {index} asks for on-screen text ({text})")
    if not _contains(f"{camera} {positive}", _MOTION):
        raise PlanError(f"shot {index} has no camera move")
    if narration:
        words = len(re.findall(r"[A-Za-z0-9']+", narration))
        if words > MAX_WORDS[seconds]:
            raise PlanError(f"shot {index} narration is {words} words; a {seconds}s shot holds {MAX_WORDS[seconds]}")
        if narration_seconds(narration) > seconds - NARRATION_LEAD - NARRATION_TAIL:
            raise PlanError(f"shot {index} narration does not fit in {seconds} seconds")
    prompt, negative = lock_veo_prompt(action, camera, frame)
    return Shot(
        shot_id=index,
        duration_sec=seconds,
        camera_angle=camera,
        narration_en=narration,
        veo_prompt=prompt,
        sfx_cue=cue,
        grammar=classify_camera(camera),
        negative_prompt=negative,
    )


def _check_grammar(shots: list[Shot]) -> None:
    if "establishing" not in shots[0].grammar:
        raise PlanError("shot 1 must be an establishing wide")
    if "reveal" not in shots[-1].grammar:
        raise PlanError("the final shot must be a reveal")
    first_close = next((i for i, shot in enumerate(shots) if "close_up" in shot.grammar), None)
    if first_close is None:
        raise PlanError("the film needs an intense close-up")
    if not any("push_in" in shot.grammar for shot in shots[:first_close]):
        raise PlanError("a push-in or tracking shot must lead into the first close-up")


def parse_plan(payload: str | dict, duration: int, frame: str | None = None) -> FilmPlan:
    duration = check_duration(duration)
    frame = frame or settings.SCIFI_FRAME
    if frame not in FRAMES:
        raise PlanError(f"frame must be one of {FRAMES}")
    data = payload if isinstance(payload, dict) else extract_json(payload)
    title = _clean(data.get("title"))
    logline = _clean(data.get("logline"))
    theme = _snake(data.get("soundscape_theme"))
    if not title or not logline:
        raise PlanError("title and logline are required")
    if not theme:
        raise PlanError("soundscape_theme is required")
    raw_shots = data.get("shots")
    if not isinstance(raw_shots, list) or not MIN_SHOTS <= len(raw_shots) <= MAX_SHOTS:
        raise PlanError(f"shots must be a list of {MIN_SHOTS} to {MAX_SHOTS}")
    shots = [_shot(raw, index, frame) for index, raw in enumerate(raw_shots, start=1)]
    total = sum(shot.duration_sec for shot in shots)
    if total != duration:
        raise PlanError(f"shots sum to {total}s, the film is {duration}s")
    if not any(shot.narration_en for shot in shots):
        raise PlanError("at least one shot must be narrated")
    _check_grammar(shots)
    clock = 0.0
    for shot in shots:
        shot.start_sec = clock
        clock += shot.duration_sec
    return FilmPlan(
        title=title,
        logline=logline,
        soundscape_theme=theme,
        shots=shots,
        duration_seconds=duration,
        frame=frame,
    )


def parse_critic(payload: str | dict) -> dict[str, Any]:
    data = payload if isinstance(payload, dict) else extract_json(payload)
    reasons = data.get("reasons") or []
    if isinstance(reasons, str):
        reasons = [reasons]
    if not isinstance(reasons, list):
        raise PlanError("critic reasons must be a list")
    return {"pass": bool(data.get("pass")), "reasons": [_clean(item) for item in reasons if _clean(item)]}


_CREW = (
    "two astronauts in scuffed white EVA suits with amber visor glow, "
    "on a red desert world under a bruised violet sky"
)
OFFLINE_SHOTS = (
    (
        "Ultra-wide establishing shot, low angle, slow forward tracking",
        "The ring fell before our kind learned fire.",
        f"A colossal decayed alien ring half-buried in glowing red sand, {_CREW}, standing tiny in the "
        "foreground for scale, volumetric dust haze drifting across the frame, lens flare from a low sun "
        "--no cartoon, 3d render, text, watermark",
        "distant_deep_horn_and_wind_howl",
    ),
    (
        "Slow push-in tracking shot at shoulder height",
        "Tonight, it began to sing.",
        f"{_CREW}, walking toward a fissure in the ring's hull as cyan light pulses from deep inside, "
        "dust streaming sideways in the wind, the camera creeping forward behind them",
        "low_mechanical_hum_and_wind",
    ),
    (
        "Intense close-up on the visor, slow handheld drift",
        "Every frequency carried my name.",
        f"Close-up of one of the {_CREW}, the amber visor reflecting pulsing geometric light patterns, "
        "breath fogging the inner glass, a single bead of sweat, shallow focus",
        "radio_static_and_heartbeat",
    ),
    (
        "Macro close-up insert, slow rack focus",
        "",
        f"A gloved hand of one of the {_CREW} hovering above the ring's black surface as sand grains "
        "lift and orbit the fingertips in perfect circles, hard cyan rim light, rack focus to the hull",
        "hydraulic_hiss_and_sub_bass_impact",
    ),
    (
        "Slow dolly in, low angle",
        "We were never the first to answer.",
        f"Inside the fissure, vast hexagonal plates retract in sequence to reveal a cathedral-sized "
        f"chamber of living machinery, {_CREW}, silhouetted at its threshold, the camera dollying in",
        "mechanical_hum_and_hydraulic_hiss",
    ),
    (
        "Crane up and pull back reveal, ultra-wide",
        "We were the reply.",
        f"The camera cranes up and pulls back from {_CREW}, revealing thousands of identical rings across "
        "the planet lighting up one after another toward the curved horizon, the astronauts now specks",
        "sub_bass_impact_and_distant_horn",
    ),
)


def offline_plan(premise: str, duration: int, frame: str | None = None) -> FilmPlan:
    """Used outside production. The live path calls Gemini."""
    duration = check_duration(duration)
    long_shots = (duration - 5 * len(OFFLINE_SHOTS)) // 5
    shots = [
        {
            "shot_id": index,
            "duration_sec": 10 if index > len(OFFLINE_SHOTS) - long_shots else 5,
            "camera_angle": camera,
            "narration_en": narration,
            "veo_prompt": prompt,
            "sfx_cue": cue,
        }
        for index, (camera, narration, prompt, cue) in enumerate(OFFLINE_SHOTS, start=1)
    ]
    return parse_plan(
        {
            "title": "The Reply",
            "logline": _clean(premise) or "A buried alien ring wakes and calls the people who found it by name.",
            "soundscape_theme": "dystopian_industrial_drone_with_sub_bass",
            "shots": shots,
        },
        duration,
        frame,
    )
