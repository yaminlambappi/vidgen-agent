"""Concept, treatment, and cost planning. Automated numbers rank options. They do not approve them."""
from __future__ import annotations

import hashlib
import re
from typing import Any

from pydantic import BaseModel, Field

from vidgen.config import settings
from vidgen.model_registry import PLANNING

VEO_CLIP_SECONDS = PLANNING["seconds"]
MIN_WINDOW = 1.5
MAX_WINDOW = 4.0
MIN_DURATION = 5
CANDIDATES_PER_SHOT = 4
TAKES_PER_SHOT = 4
HERO_TAKES = 6

DEVICES = (
    "impossible_camera",
    "match_cut",
    "scale_shift",
    "dream_transition",
    "light_atmosphere",
)
ROLES = ("environment", "macro", "hands", "silhouette", "object", "atmosphere")
EMOTION_LEXICON = frozenset(
    "quiet reverent tender calm warm cold dawn dusk grief hope joy fear proud lonely "
    "precise gentle fierce still breath light dark morning night home work hands heat silence".split()
)
CLAIM_RE = re.compile(
    r"(\$\s?\d|\b\d+\s?%|\b(award|awards|winner|testimonial|rated|best-seller|bestseller|guaranteed|#1)\b)",
    re.I,
)
LIKENESS_RE = re.compile(
    r"\b(celebrity|looks like|in the likeness of|portrait of [A-Z][\w]+|real person)\b",
    re.I,
)
REFERENCES = (
    "Set shot scale, pace and lighting by the subject and emotional beat. "
    "Do not copy a scene, character, costume, line, or score from any film."
)
NEGATIVE = (
    "readable text, subtitles, captions, logos, watermarks, signage, brand names, "
    "celebrity, likeness of a real person, identifiable face, dialogue, speaking, "
    "close-up of a mouth, extra fingers, warped anatomy, flicker, jump cut, cartoon, "
    "price tag, award, testimonial"
)


class CinematicError(ValueError):
    pass


class CinematicRequest(BaseModel):
    company: str = Field(default="", max_length=80)
    story: str = Field(min_length=1, max_length=2000)
    tone: str = Field(min_length=2, max_length=160)
    duration: int = Field(strict=True)
    url: str = ""
    cta: str = ""
    logo: str = ""
    square: bool = False
    stems: bool = False
    burn_captions: bool = False
    voiceover: bool = False
    letterbox: bool = True
    seed: int = 0
    budget_usd: float | None = None

    def locked(self) -> dict[str, Any]:
        data = self.model_dump()
        data.pop("budget_usd", None)
        return data


class ConceptScore(BaseModel):
    originality: int = Field(ge=1, le=5)
    emotional_payoff: int = Field(ge=1, le=5)
    producibility: int = Field(ge=1, le=5)
    total: int
    emotion_lexicon_hits: int
    method: str


class Concept(BaseModel):
    index: int = Field(ge=1, le=5)
    device: str
    title: str
    emotional_idea: str
    visual_device: str
    reveal: str
    final_image: str
    scores: ConceptScore
    rank: int = 0


class SubjectLock(BaseModel):
    id: str
    text: str


class StyleBible(BaseModel):
    look: str
    lens: str
    color_script: str
    lighting: str
    motifs: str


class SoundSection(BaseModel):
    name: str
    start: float
    end: float
    energy: float


class SoundPlan(BaseModel):
    bpm: float
    sections: list[SoundSection]
    impact_points: list[float]
    silence: dict[str, float]
    layers: list[str]
    written_before_visuals: bool = True


class ShotPlan(BaseModel):
    index: int
    start: float
    duration: float
    section: str
    role: str
    scene: int = 1
    intent: str = ""
    bible_refs: list[str] = Field(default_factory=list)
    hero: bool = False
    continuity: str = "cut"
    focal_x: float
    focal_y: float
    action: str
    speed_ramp: bool = False


class Treatment(BaseModel):
    sound_plan: SoundPlan
    style_bible: StyleBible
    subjects: list[SubjectLock]
    shots: list[ShotPlan]
    references: str = REFERENCES
    device: str


def validate_duration(duration: int) -> int:
    if isinstance(duration, bool) or not isinstance(duration, int) or duration < MIN_DURATION:
        raise CinematicError(f"duration must be an integer of at least {MIN_DURATION} seconds, got {duration}")
    return duration


def validate_request(data: dict[str, Any]) -> CinematicRequest:
    try:
        request = CinematicRequest.model_validate(data)
    except Exception as exc:
        raise CinematicError(str(exc)) from exc
    validate_duration(request.duration)
    if not request.story.strip(" .!?\n\t"):
        raise CinematicError("story must describe a subject")
    if request.burn_captions and not request.voiceover:
        raise CinematicError("burned captions require narration")
    if request.logo:
        from pathlib import Path
        from PIL import Image
        logo = Path(request.logo)
        if not logo.is_file() or logo.stat().st_size > 20_000_000:
            raise CinematicError("supply a local logo image under 20 MB")
        with Image.open(logo, formats=["JPEG", "PNG", "WEBP"]) as image:
            image.verify()
    if request.url and not request.url.startswith(("http://", "https://")):
        raise CinematicError("url must start with http:// or https://")
    assert_no_invented_claims(request.cta, request.story + " " + request.company)
    if request.seed <= 0:
        digest = hashlib.sha256(f"{request.company}|{request.story}|{request.tone}".encode()).hexdigest()
        request.seed = int(digest[:8], 16) or 1
    return request


def job_budget(override: float | None = None) -> float:
    if override is not None:
        amount = float(override)
    else:
        amount = float(settings.CINEMATIC_JOB_BUDGET_USD)
    if amount < 0 or amount != amount or amount == float("inf"):
        raise CinematicError("cinematic budget must be a finite nonnegative dollar amount")
    return amount


def assert_no_invented_claims(text: str, source: str) -> None:
    """Reject prices, awards, testimonials, and likenesses that the client did not supply."""
    for pattern, label in ((CLAIM_RE, "claim"), (LIKENESS_RE, "likeness")):
        for match in pattern.finditer(text or ""):
            token = match.group(0)
            if token.casefold() not in source.casefold():
                raise CinematicError(f"invented {label} not present in the client's words: {token}")


def _clamp(value: int, lo: int = 1, hi: int = 5) -> int:
    return max(lo, min(hi, int(value)))


def _sentences(story: str) -> list[str]:
    parts = [part.strip(" \n\t\"'") for part in re.split(r"(?<=[.!?])\s+|\n+", story.strip()) if part.strip()]
    return parts or [story.strip()]


def first_sentence(story: str) -> str:
    return _sentences(story)[0].rstrip(".")


def last_sentence(story: str) -> str:
    return _sentences(story)[-1].rstrip(".")


def lexicon_hits(story: str, tone: str) -> int:
    tokens = set(re.findall(r"[a-z]+", f"{story} {tone}".lower()))
    return len(tokens & EMOTION_LEXICON)


def score_concept(device_index: int, hits: int) -> ConceptScore:
    """Device priors plus a count of emotion words in the client's own text. A rank, not a verdict."""
    originality = (5, 4, 4, 5, 3)[device_index]
    emotion = (4, 5, 3, 4, 5)[device_index]
    producibility = (3, 4, 3, 2, 5)[device_index]
    if hits >= 3:
        emotion += 1
    elif hits == 0:
        emotion -= 1
    originality_s = _clamp(originality)
    emotion_s = _clamp(emotion)
    producibility_s = _clamp(producibility)
    return ConceptScore(
        originality=originality_s,
        emotional_payoff=emotion_s,
        producibility=producibility_s,
        total=originality_s + emotion_s + producibility_s,
        emotion_lexicon_hits=hits,
        method=(
            "Rank only. Originality, emotional payoff, and producibility are device priors "
            "adjusted by how many words in the client's story and tone sit in a fixed emotion lexicon. "
            "This is not a judgment that the film will work."
        ),
    )


def rank_concepts(concepts: list[Concept]) -> list[Concept]:
    ordered = sorted(concepts, key=lambda item: (-item.scores.total, -item.scores.originality, item.index))
    for rank, concept in enumerate(ordered, 1):
        concept.rank = rank
    return concepts


def _materials(story: str) -> tuple[str, str, str]:
    """Opening, middle, and closing lines taken whole from the client's story."""
    sentences = [part.rstrip(".") for part in _sentences(story)]
    opening = sentences[0]
    closing = sentences[-1]
    middle = sentences[1] if len(sentences) > 2 else (sentences[-1] if len(sentences) > 1 else opening)
    return opening, middle, closing


def offline_concepts(request: CinematicRequest) -> list[Concept]:
    opening, middle, closing = _materials(request.story)
    tone = request.tone.strip().rstrip(".")
    hits = lexicon_hits(request.story, request.tone)
    devices = (
        (
            "Threshold",
            f"Being let in before anyone else. The tone is {tone}. It begins as: {opening}.",
            f"Impossible move: one continuous camera path goes through the opening in “{opening}” "
            f"and on into “{middle}.” No physical rig can fly that path in a single shot.",
            f"The path arrives inside the story's own image: {middle}.",
            f"The shot holds. {closing}.",
        ),
        (
            "Same curve",
            f"Two images in the story are one gesture. The tone is {tone}.",
            f"Match cut: a shape inside “{middle}” is the same shape as “{opening}.” "
            "The cut is the transformation. No dissolve and no new object.",
            f"After the cut, {opening} reads as the same gesture seen a second time.",
            f"Then the film stops moving. {closing}.",
        ),
        (
            "Hand and horizon",
            f"How small one careful thing is against the larger room. The tone is {tone}.",
            f"Scale shift: “{opening}” fills the frame, then “{middle}” is small enough to sit in anonymous hands. "
            "The cut carries the change of size. No identifiable face.",
            "The large view and the small view are the same subject. Nothing new is introduced.",
            f"The small scale is the one that remains. {closing}.",
        ),
        (
            "Through the light",
            f"A passage from one moment of this story to the next. The tone is {tone}. There is no geographical join.",
            f"Dreamlike transition: heat, breath, or haze inside “{middle}” carries the frame away from “{opening}.” "
            "Light is the only bridge.",
            "The change was already in the story. The light does not open a new place.",
            f"The passage ends on a held image. {closing}.",
        ),
        (
            "Only the light",
            f"Light, not a face, finishes the story. The tone is {tone}.",
            f"Light and atmosphere: the frame stays in shadow until the light in “{middle}” "
            f"reaches what “{opening}” already contained.",
            "What was dark becomes visible. No second subject arrives.",
            f"The last light holds. {closing}.",
        ),
    )
    concepts = []
    for index, (title, emotion, device_text, reveal, final_image) in enumerate(devices):
        concept = Concept(
            index=index + 1,
            device=DEVICES[index],
            title=title,
            emotional_idea=emotion,
            visual_device=device_text,
            reveal=reveal,
            final_image=final_image,
            scores=score_concept(index, hits),
        )
        blob = " ".join((concept.title, concept.emotional_idea, concept.visual_device, concept.reveal, concept.final_image))
        assert_no_invented_claims(blob, request.story + " " + request.tone + " " + request.company)
        concepts.append(concept)
    if len({item.device for item in concepts}) != 5:
        raise CinematicError("concepts must use five distinct visual devices")
    return rank_concepts(concepts)


def concept_prompt(request: CinematicRequest) -> str:
    from pathlib import Path
    import json
    from .direction import direct
    return (Path(__file__).parent / "prompts/concepts-v1.txt").read_text() + json.dumps({
        "story":request.story, "tone":request.tone, "company":request.company,
        "duration":request.duration, "direction":direct(request).model_dump(), "devices":DEVICES,
    })


def accept_model_concepts(payload: dict[str, Any], request: CinematicRequest) -> list[Concept]:
    rows = payload.get("concepts") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) != 5:
        raise CinematicError("concept model must return exactly 5 concepts")
    hits = lexicon_hits(request.story, request.tone)
    concepts = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise CinematicError("concept row must be an object")
        device = str(row.get("device") or "")
        if device not in DEVICES:
            raise CinematicError(f"unknown visual device {device}")
        concept = Concept(
            index=index + 1,
            device=device,
            title=str(row.get("title") or f"Concept {index + 1}")[:80],
            emotional_idea=str(row.get("emotional_idea") or ""),
            visual_device=str(row.get("visual_device") or ""),
            reveal=str(row.get("reveal") or ""),
            final_image=str(row.get("final_image") or ""),
            scores=score_concept(DEVICES.index(device), hits),
        )
        if min(len(concept.emotional_idea), len(concept.visual_device), len(concept.reveal), len(concept.final_image)) < 12:
            raise CinematicError("each concept needs an emotional idea, a visual device, a reveal, and a final image")
        blob = " ".join((concept.title, concept.emotional_idea, concept.visual_device, concept.reveal, concept.final_image))
        assert_no_invented_claims(blob, request.story + " " + request.tone + " " + request.company)
        concepts.append(concept)
    if len({item.device for item in concepts}) != 5:
        raise CinematicError("concepts must use five distinct visual devices")
    return rank_concepts(concepts)


def bpm_for(tone: str) -> float:
    text = tone.lower()
    if any(word in text for word in ("quiet", "reverent", "tender", "calm", "still", "gentle")):
        return 72.0
    if any(word in text for word in ("bold", "urgent", "energetic", "fierce")):
        return 108.0
    return 88.0


def color_script_for(tone: str) -> str:
    text = tone.lower()
    if any(word in text for word in ("quiet", "reverent", "tender", "calm", "gentle", "precise")):
        return "Cool shadow, one warm practical, a limited palette. The warm light is earned, not spread over the frame."
    if any(word in text for word in ("bold", "urgent", "energetic", "fierce")):
        return "Harder contrast, still a limited palette: deep neutral, one saturated accent, no rainbow lighting."
    return "A restrained palette, one accent motivated by a practical source, shadows left dark."


def allocate_shots(duration: int, bpm: float, pace: float = 3.2) -> list[dict[str, Any]]:
    """Shot lengths between 1.5s and 4.0s that sum to the film. Boundaries prefer the beat, then the drop."""
    total = int(duration) * 1000
    lo, hi = 1500, 4000
    target = round(pace * 1000)
    count = max(1, int(round(total / target)))
    while total / count > hi:
        count += 1
    while count > 1 and total / count < lo:
        count -= 1
    base, remainder = divmod(total, count)
    spans = [base + (1 if i < remainder else 0) for i in range(count)]
    if any(span < lo or span > hi for span in spans):
        raise CinematicError(f"cannot divide {duration}s into shots of {MIN_WINDOW}-{MAX_WINDOW}s")
    bounds = [0]
    for span in spans:
        bounds.append(bounds[-1] + span)
    beat = max(1, int(round(60000 / bpm)))
    for index in range(1, len(bounds) - 1):
        nearest = int(round(bounds[index] / beat) * beat)
        _try_move(bounds, index, nearest - bounds[index], lo, hi)
    drop = int(round(duration * 0.62 * 1000))
    if len(bounds) > 2:
        nearest_index = min(range(1, len(bounds) - 1), key=lambda item: abs(bounds[item] - drop))
        _try_move(bounds, nearest_index, drop - bounds[nearest_index], lo, hi)
    if bounds[-1] != total:
        raise CinematicError("shot lengths do not sum to the film duration")
    shots = []
    for index in range(len(bounds) - 1):
        start_frame = round(bounds[index] * settings.FPS / 1000)
        end_frame = round(bounds[index+1] * settings.FPS / 1000)
        shots.append({"start": start_frame / settings.FPS, "duration": (end_frame-start_frame) / settings.FPS})
    if abs(sum(shot["duration"] for shot in shots) - duration) > 0.001:
        raise CinematicError("shot lengths do not sum to the film duration")
    return shots


def _try_move(bounds: list[int], index: int, delta: int, lo: int, hi: int) -> None:
    if delta == 0:
        return
    left = bounds[index] - bounds[index - 1]
    right = bounds[index + 1] - bounds[index]
    if lo <= left + delta <= hi and lo <= right - delta <= hi:
        bounds[index] += delta


def sound_plan_for(duration: int, tone: str) -> SoundPlan:
    bpm = bpm_for(tone)
    drop = round(duration * 0.62, 3)
    silence_start = round(max(0.0, drop - 0.7), 3)
    resolve = round(duration * 0.82, 3)
    sparse_end = round(duration * 0.22, 3)
    sections = [
        SoundSection(name="sparse", start=0.0, end=sparse_end, energy=0.25),
        SoundSection(name="build", start=sparse_end, end=silence_start, energy=0.55),
        SoundSection(name="silence", start=silence_start, end=drop, energy=0.0),
        SoundSection(name="drop", start=drop, end=resolve, energy=1.0),
        SoundSection(name="resolve", start=resolve, end=float(duration), energy=0.35),
    ]
    return SoundPlan(
        bpm=bpm,
        sections=sections,
        impact_points=[drop, resolve],
        silence={"start": silence_start, "end": drop},
        layers=[
            "ambience: low room tone, muted inside the silence window",
            "foley: one soft impact on the first impact point",
            "whooshes: build-section cuts only",
            "riser: ends as the silence starts",
            "impact: hit on the drop",
            "silence: music and effects muted from silence.start to silence.end",
            "music: original score if a Lyria model is available on the project, otherwise the bundled CC0 library, shaped to this tempo map",
            "voiceover: off unless requested; if on, one short line from the client's story in the resolve",
        ],
    )


def _section_at(start: float, duration: float, plan: SoundPlan) -> str:
    mid = start + duration / 2
    for section in plan.sections:
        if section.start <= mid < section.end or (section.end == plan.sections[-1].end and mid <= section.end):
            return section.name
    return plan.sections[-1].name


def subject_locks(story: str) -> list[SubjectLock]:
    clause = first_sentence(story)
    closing = last_sentence(story)
    return [
        SubjectLock(id="place", text=f"PLACE: {clause}. No signage, no readable lettering, no logos, no identifiable faces."),
        SubjectLock(id="hands", text="HANDS: Anonymous hands cropped above the wrist, no jewelry, no watch, no tattoos, no recognizable person."),
        SubjectLock(
            id="object",
            text=f"OBJECT: One unbranded object taken only from the client's story, with no label and no invented function. Story words: {closing}.",
        ),
        SubjectLock(id="air", text="AIR: Visible atmosphere only — haze, heat, or dust in motivated light. No particles that form letters."),
    ]


def style_bible_for(tone: str, device: str) -> StyleBible:
    motifs = {
        "impossible_camera": "A path through a gap that a dolly cannot take. The move is the idea.",
        "match_cut": "One repeated curve, seen twice, joined only by the cut.",
        "scale_shift": "The same object at two scales, with anonymous hands as the human anchor.",
        "dream_transition": "Light or haze as the only transition. No geographical establish.",
        "light_atmosphere": "Exposure itself is the action. The subject arrives with the light.",
    }[device]
    return StyleBible(
        look="Tactile photographic surfaces, fine grain, materials that look handled. No plastic surface, no copied film still.",
        lens="35mm and 50mm for the human-scale anchor. A wider frame only when the scale contrast needs it. No signature flare copied from a known film.",
        color_script=color_script_for(tone),
        lighting="One motivated practical source, a readable direction, shadow left dark enough to matter.",
        motifs=motifs,
    )


def assign_continuity(shots: list[ShotPlan], device: str) -> None:
    for shot in shots:
        shot.continuity = "cut"
        shot.speed_ramp = False
    hero = next(shot for shot in shots if shot.hero)
    hero.speed_ramp = True
    if device == "match_cut":
        if hero.index < len(shots):
            hero.continuity = "first_last"
        elif len(shots) > 1:
            shots[hero.index - 2].continuity = "first_last"
    elif device == "impossible_camera":
        target = hero if hero.index > 1 else shots[min(1, len(shots) - 1)]
        if target.index > 1:
            target.continuity = "extend"
    elif device == "dream_transition" and len(shots) > 1:
        shots[0].continuity = "first_last"


def build_treatment(request: CinematicRequest, concept: Concept) -> Treatment:
    plan = sound_plan_for(request.duration, request.tone)
    raw = allocate_shots(request.duration, plan.bpm)
    drop = plan.silence["end"]
    focals = ((0.33, 0.42), (0.68, 0.46), (0.42, 0.62), (0.62, 0.34), (0.28, 0.55), (0.74, 0.58))
    clause = first_sentence(request.story)
    shots: list[ShotPlan] = []
    for index, item in enumerate(raw, 1):
        focal = focals[(index - 1) % len(focals)]
        role = ROLES[(index - 1) % len(ROLES)]
        shot = ShotPlan(
            index=index,
            start=item["start"],
            duration=item["duration"],
            section=_section_at(item["start"], item["duration"], plan),
            role=role,
            hero=item["start"] <= drop < item["start"] + item["duration"] - 1e-9,
            focal_x=focal[0],
            focal_y=focal[1],
            action=(
                f"{role.capitalize()} only. {concept.visual_device} "
                f"The frame stays with the client's story: {clause}. "
                "No spoken dialogue, no readable text, no identifiable face."
            ),
        )
        if not MIN_WINDOW - 0.001 <= shot.duration <= MAX_WINDOW + 0.001:
            raise CinematicError(f"shot {index} duration {shot.duration} is outside {MIN_WINDOW}-{MAX_WINDOW}s")
        shots.append(shot)
    if sum(1 for shot in shots if shot.hero) != 1:
        nearest = min(shots, key=lambda shot: abs((shot.start + shot.duration / 2) - drop))
        for shot in shots:
            shot.hero = shot.index == nearest.index
    assign_continuity(shots, concept.device)
    treatment = Treatment(
        sound_plan=plan,
        style_bible=style_bible_for(request.tone, concept.device),
        subjects=subject_locks(request.story),
        shots=shots,
        device=concept.device,
    )
    blob = treatment.model_dump_json()
    assert_no_invented_claims(blob, request.story + " " + request.tone + " " + request.company)
    return treatment


def subject_block(treatment: Treatment) -> str:
    return "\n".join(subject.text for subject in treatment.subjects)


def image_prompt(treatment: Treatment, shot: ShotPlan, candidate: int) -> str:
    variations = (
        "Wider field, the subject small, more air around it.",
        "Closer material detail, still not a face and not a label.",
        "Lower camera, more shadow, one practical light from the side.",
        "Higher angle, the subject against a larger empty field.",
    )
    style = treatment.style_bible
    guidance = _shot_knowledge(treatment, shot)
    return (
        f"{subject_block(treatment)}\n"
        f"Look: {style.look}\n"
        f"Lens: {style.lens}\n"
        f"Color: {style.color_script}\n"
        f"Light: {style.lighting}\n"
        f"Motif: {style.motifs}\n"
        f"Shot {shot.index}, role {shot.role}. {shot.action}\n"
        f"Variation {candidate}: {variations[candidate - 1]}\n"
        f"{guidance}"
        "Do not render lettering. Do not depict a real person's likeness. Do not reproduce a scene from any existing film."
    )


def motion_prompt(treatment: Treatment, shot: ShotPlan, take: int, mode: str) -> str:
    motions = (
        "Almost still, then one precise move that finishes before the cut.",
        "A continuous lateral glide with a stable horizon.",
        "Move through atmosphere so particles pass the lens.",
        "A gentle rise, the subject staying anchored in the frame.",
        "An orbit no physical head could complete, without warping the subject.",
        "A hold, a breath, then a move whose shape matches the coming cut.",
    )
    bridge = {
        "first_last": "Begin on the first frame and arrive on the last frame in one continuous move.",
        "extend": "Continue the motion from the supplied clip without resetting the scene.",
        "image_to_video": "Animate the supplied frame. Do not jump to a new scene.",
    }[mode]
    guidance = _shot_knowledge(treatment, shot)
    return (
        f"{subject_block(treatment)}\n"
        f"{shot.action}\n"
        f"Motion take {take}: {motions[(take - 1) % len(motions)]} {bridge}\n"
        f"Style: {treatment.style_bible.look} {treatment.style_bible.lighting}\n"
        f"{guidance}"
        "No dialogue, no readable text, no logos, no identifiable face."
    )


def _shot_knowledge(treatment: Treatment, shot: ShotPlan) -> str:
    """Retrieve one knowledge passage only for hero or reveal beats — never dump theory into every prompt."""
    if not shot.hero and shot.section not in ("drop", "silence"):
        return ""
    from .intelligence.knowledge import detect_category, knowledge_block
    category = detect_category(f"{treatment.device} {shot.action} {shot.role} {shot.intent or ''}")
    topics = [shot.role, shot.intent or shot.section, "material", "restraint", "reveal"]
    block = knowledge_block(category, topics=topics, max_entries=1)
    return f"{block}\n" if block else ""


def generation_mode(shot: ShotPlan, take: int, *, has_next: bool, has_previous: bool) -> str:
    if shot.continuity == "first_last" and has_next:
        return "first_last"
    if shot.continuity == "extend" and has_previous and take % 2 == 0:
        return "extend"
    return "image_to_video"


def take_count(shot: ShotPlan) -> int:
    return HERO_TAKES if shot.hero else TAKES_PER_SHOT


def seed_for(base_seed: int, shot: int, take: int) -> int:
    return (int(base_seed) + shot * 1009 + take * 9176) % 2_000_000_000 or 1


def plan_cost(n_shots: int, *, lyria: bool = True, speech_chars: int = 0) -> dict[str, Any]:
    from decimal import Decimal, ROUND_CEILING

    from vidgen.model_registry import CONFIG

    if n_shots < 1:
        raise CinematicError("a film needs at least one shot")
    takes = HERO_TAKES + TAKES_PER_SHOT * (n_shots - 1)
    veo_seconds = takes * VEO_CLIP_SECONDS
    rate = float(settings.PROMO_VEO_USD_PER_SECOND)
    image_usd = float(settings.PROMO_IMAGE_USD)
    gemini_usd = float(settings.PROMO_GEMINI_MAX_USD)
    image_calls = n_shots * CANDIDATES_PER_SHOT
    gemini_calls = 4 + image_calls + takes + HERO_TAKES + 2
    lyria_usd = float(settings.CINEMATIC_LYRIA_USD) if lyria else 0.0
    veo_cost = veo_seconds * rate
    image_cost = image_calls * image_usd
    gemini_cost = gemini_calls * gemini_usd
    speech = Decimal(str(settings.PROMO_TTS_USD_PER_CHAR)) * speech_chars if speech_chars else Decimal(0)
    infrastructure = Decimal(str(CONFIG.get("infrastructure_max_usd") or 0))
    if not speech.is_finite() or speech < 0 or not infrastructure.is_finite() or infrastructure < 0:
        raise CinematicError("invalid speech or infrastructure estimate")
    total = sum((Decimal(str(x)) for x in (veo_cost, image_cost, gemini_cost, lyria_usd)), speech)
    reserve = total / Decimal(3)
    ceiling = (total + reserve + infrastructure).quantize(Decimal(".01"), rounding=ROUND_CEILING)
    return {
        "shots": n_shots,
        "keyframe_candidates_per_shot": CANDIDATES_PER_SHOT,
        "takes_per_shot": TAKES_PER_SHOT,
        "hero_takes": HERO_TAKES,
        "veo_takes": takes,
        "veo_seconds_if_submitted": veo_seconds,
        "veo_usd_per_second": rate,
        "planned_veo_usd": round(veo_cost, 2),
        "planned_image_usd": round(image_cost, 2),
        "planned_gemini_usd": round(gemini_cost, 2),
        "planned_lyria_usd": round(lyria_usd, 2),
        "speech_characters": speech_chars,
        "planned_speech_usd": float(speech),
        "infrastructure_reserve_usd": float(infrastructure) if infrastructure else None,
        "repair_reserve_usd": float(reserve.quantize(Decimal(".01"))),
        "worst_case_usd": float(ceiling),
        "image_calls": image_calls,
        "gemini_calls": gemini_calls,
        "note": (
            "Includes configured generation rates, a 25% repair allocation for generation and the configured "
            "infrastructure reserve when available. Unverified costs block live work. Actual billing may differ."
        ),
    }


def fits_budget(estimate: dict[str, Any], limit: float) -> bool:
    return float(estimate["worst_case_usd"]) <= float(limit) + 1e-9


def treatment_markdown(treatment: Treatment, concept: Concept) -> str:
    sound = treatment.sound_plan
    lines = [
        f"# Sound plan ({sound.bpm:g} bpm)",
        "",
        "Written before the pictures. The cut rhythm follows this map.",
        "",
    ]
    for section in sound.sections:
        lines.append(f"- {section.name}: {section.start:.2f}s–{section.end:.2f}s, energy {section.energy:.2f}")
    lines.append(f"- Silence: {sound.silence['start']:.2f}s–{sound.silence['end']:.2f}s")
    lines.append("- Impacts: " + ", ".join(f"{point:.2f}s" for point in sound.impact_points))
    lines.append("")
    lines.extend(f"- {layer}" for layer in sound.layers)
    style = treatment.style_bible
    lines += [
        "",
        "# Style bible",
        "",
        f"Look: {style.look}",
        f"Lens: {style.lens}",
        f"Color script: {style.color_script}",
        f"Lighting: {style.lighting}",
        f"Motifs: {style.motifs}",
        "",
        "# Subject locks",
        "",
        "These descriptions are copied verbatim into every image and motion prompt.",
        "",
    ]
    lines.extend(f"- {subject.text}" for subject in treatment.subjects)
    lines += ["", "# Shots", "", f"Concept: {concept.title} ({concept.device}). One hero shot.", ""]
    for shot in treatment.shots:
        hero = " HERO" if shot.hero else ""
        lines.append(
            f"- Shot {shot.index}{hero} {shot.start:.2f}s–{shot.start + shot.duration:.2f}s "
            f"({shot.duration:.2f}s, {shot.section}, {shot.role}, {shot.continuity}, "
            f"focal {shot.focal_x:.2f},{shot.focal_y:.2f})"
        )
        lines.append(f"  {shot.action}")
    lines += ["", "# References", "", treatment.references, ""]
    return "\n".join(lines)


def concepts_markdown(concepts: list[Concept], estimate: dict[str, Any], limit: float) -> str:
    lines = [
        "# Concepts",
        "",
        "Automated scores rank these. Nothing is selected.",
        "",
        f"Planned worst case ${estimate['worst_case_usd']:.2f} against a ${limit:.2f} hard cap. "
        f"Fits: {str(fits_budget(estimate, limit)).lower()}.",
        "",
    ]
    for concept in sorted(concepts, key=lambda item: item.rank):
        scores = concept.scores
        lines += [
            f"## Rank {concept.rank} — concept {concept.index}: {concept.title}",
            "",
            f"Device: {concept.device}",
            f"Emotional idea: {concept.emotional_idea}",
            f"Visual device: {concept.visual_device}",
            f"Reveal: {concept.reveal}",
            f"Final image: {concept.final_image}",
            f"Scores: originality {scores.originality}, emotional payoff {scores.emotional_payoff}, "
            f"producibility {scores.producibility}, total {scores.total}.",
            scores.method,
            "",
        ]
    return "\n".join(lines)


def frame_geometry(src_w: int, src_h: int, dst_w: int, dst_h: int, fx: float, fy: float, zoom: float = 1.0) -> tuple[int, int, int, int]:
    """Scale-to-cover size and the crop origin for a focal point. Focal 0.5 is centered; other values are not."""
    fx = min(1.0, max(0.0, fx))
    fy = min(1.0, max(0.0, fy))
    zoom = max(1.0, zoom)
    cover = max(dst_w / src_w, dst_h / src_h) * zoom
    scale_w = max(dst_w, int(round(src_w * cover / 2) * 2))
    scale_h = max(dst_h, int(round(src_h * cover / 2) * 2))
    if scale_w < dst_w or scale_h < dst_h:
        scale_w = max(scale_w, dst_w + (dst_w % 2))
        scale_h = max(scale_h, dst_h + (dst_h % 2))
    slack_x = max(0, scale_w - dst_w)
    slack_y = max(0, scale_h - dst_h)
    left = int(round(slack_x * fx))
    top = int(round(slack_y * fy))
    left = min(left, slack_x)
    top = min(top, slack_y)
    return scale_w, scale_h, left, top
