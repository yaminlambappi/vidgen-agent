"""Evidence contracts and multimodal inspection for the cinematic critic."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from vidgen.config import settings
from vidgen.utils.evidence import digest
from vidgen.utils.media import base, probe, run
from ..journal import fingerprint
from ..schema import CinematicError

SHOT = ("identity","motion","composition","lighting","continuity","performance","intent_fulfilment","artifacts")
FILM = ("originality","narrative","emotion","cinematography","production_design","identity","performance",
        "realism_or_style","motion","voice","sound_mix","editing","engagement","purpose")
PROMPT = Path(__file__).parents[1] / "prompts/critic-v1.txt"


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True)
    seconds: float = Field(ge=0)
    evidence: str = Field(min_length=6, max_length=500)


class Score(Observation):
    score: int | None = Field(ge=0, le=10)
    status: Literal["observed","unverified","inapplicable"]


class Defect(Observation):
    type: str = Field(min_length=2)
    severity: Literal["minor","major","critical"]


class Critique(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    scores: dict[str, Score]
    defects: list[Defect]
    verdict: Literal["accept","repair","regenerate","redesign_shot","redesign_scene"]
    corrective_directive: str = Field(max_length=600)
    confidence: float = Field(ge=0, le=1)

    def passes(self, seconds: float, threshold: int, hero: bool, film: bool, voice: bool) -> bool:
        if set(self.scores) != set(FILM if film else SHOT):
            raise ValueError("incomplete rubric")
        if any(obs.seconds >= seconds for obs in [*self.scores.values(), *self.defects]):
            raise ValueError("timecode outside media")
        required = {"motion","purpose","sound_mix","editing","intent_fulfilment","composition","artifacts","continuity"}
        if voice:
            required.add("voice")
        if hero:
            required.add("identity")
        for name, item in self.scores.items():
            if item.status == "inapplicable" and name not in required and item.score is None:
                continue
            minimum = max(threshold, 8) if hero and name == "identity" else threshold
            if item.status != "observed" or item.score is None or item.score < minimum:
                return False
        return (self.verdict == "accept" and self.confidence >= .8
                and all(d.severity == "minor" for d in self.defects))


def inspect_video(path: Path, context: dict[str, Any], references: list[Path], client: Any,
                  budget: Any, *, hero: bool, threshold: int, film: bool = False,
                  voice: bool = False, start: float = 0, duration: float | None = None) -> dict[str, Any]:
    """Submit bounded audio/video proxies. No prior scoring is exposed to the second reviewer."""
    from google.genai import types

    info = probe(str(path))
    length = duration if duration is not None else float(info["video_duration"])
    if length <= 0 or length > 30.01 or start < 0 or start + length > info["video_duration"] + .05:
        raise CinematicError("invalid inspection interval")
    if film and not info["has_audio"]:
        raise CinematicError("missing final audio")
    fps = 12 if hero else 6
    source_hash = digest(path)
    with tempfile.TemporaryDirectory() as temp:
        proxy = Path(temp) / "inspection.mp4"
        run(base("-xerror","-ss",str(start),"-i",str(path),"-t",str(length),
                 "-vf",f"fps={fps},scale=768:-2","-c:v","libx264","-threads","2",
                 "-preset","fast","-crf","19","-c:a","aac","-b:a","160k",str(proxy)))
        if proxy.stat().st_size > 16_000_000:
            raise CinematicError("inspection payload exceeds local byte guard")
        media = types.Part.from_bytes(data=proxy.read_bytes(), mime_type="video/mp4")
        media.video_metadata = types.VideoMetadata(fps=fps)
        proxy_hash = digest(proxy)
    reference_parts = [types.Part.from_bytes(data=p.read_bytes(), mime_type="image/jpeg") for p in references]
    model = settings.PROMO_GEMINI_MODEL
    payload = dict(context=context, dimensions=FILM if film else SHOT, local_duration=length,
                   schema=Critique.model_json_schema())
    prompt = PROMPT.read_text() + json.dumps(payload)
    key = fingerprint([source_hash, proxy_hash, prompt, model, start, [digest(p) for p in references]])
    reviews = []
    for reviewer in range(2 if hero else 1):
        for repair in range(2):
            operation = f"review/{key}/{reviewer}/{repair}"
            budget.reserve("gemini", operation)
            response = client.models.generate_content(
                model=model, contents=[prompt, *reference_parts, media],
                config=types.GenerateContentConfig(response_mime_type="application/json",temperature=.2))
            usage = getattr(response, "usage_metadata", None)
            budget.checkpoint(operation, status="completed", model=model, prompt_version=PROMPT.name,
                              tokens=getattr(usage, "total_token_count", None))
            try:
                critique = Critique.model_validate_json(response.text or "")
                passed = critique.passes(length,threshold,hero,film,voice)
                break
            except (ValidationError, ValueError) as exc:
                if repair:
                    raise CinematicError("unverified critic schema") from exc
        reviews.append({"passed":passed, **critique.model_dump()})
    scores = [s["score"] for r in reviews for s in r["scores"].values() if s["score"] is not None]
    return dict(asset_sha256=source_hash, proxy_sha256=proxy_hash, method="video/mp4",
                audio=info["has_audio"], start=start, duration=length, requested_fps=fps,
                limitation="Bounded proxy sampling may miss events between frames.",
                reference_hashes=[digest(p) for p in references], rubric=PROMPT.name,
                evaluator=model, reviews=reviews, approval_decision=all(r["passed"] for r in reviews),
                overall_score=10 * sum(scores) / max(1,len(scores)),
                critical_defects=[d["type"] for r in reviews for d in r["defects"] if d["severity"]=="critical"],
                directives=[r["corrective_directive"] for r in reviews if not r["passed"]])


def review_cut(master: Path, state: dict[str, Any], client: Any, budget: Any) -> list[dict[str, Any]]:
    """Cover the cut without gaps. Include sequence boundaries for long-form continuity."""
    decisions = state["decisions"]
    length = float(state["request"]["duration"])
    reviews = []
    for start in range(0, int(length), 30):
        end = min(length, start + 30)
        window = [r for r in decisions if r["first"] / 24 < end and r["end"] / 24 > start]
        context = {"brief":state["request"]["story"],"intent":[r["action"] for r in window],
                   "style":state["production_bible"]["visual_identity"], "film_offset":start,
                   "voice":state.get("voice"), "sound":state["treatment"]["sound_plan"]}
        reviews.append(inspect_video(master, context, [], client, budget, hero=True, film=True,
                                     voice=bool(state.get("voice")),threshold=state["direction"]["threshold"],
                                     start=start, duration=end-start))
    return reviews
