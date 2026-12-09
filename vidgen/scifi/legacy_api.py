"""Sci-fi film agent over HTTP. POST /generate runs the same single path as cli.py."""
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from vidgen.cli import CostGuardTripped, generate
from vidgen.config import settings
from vidgen.scifi.scifi_planner import MAX_SECONDS, MIN_SECONDS, PlanError
from vidgen.utils.media import IntegrityError, QualityError

app = FastAPI(title="Sci-Fi Film Agent", version="5.0.0")


class GenerateRequest(BaseModel):
    premise: str = Field(..., min_length=3, max_length=4000)
    duration_seconds: int | None = Field(None, ge=MIN_SECONDS, le=MAX_SECONDS, multiple_of=5)
    seed: int | None = None


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": "Sci-Fi Film Agent",
        "film_mode": settings.FILM_MODE,
        "allow_real_generation": settings.ALLOW_REAL_GENERATION,
        "veo_model": settings.VEO_MODEL,
        "gemini_model": settings.GEMINI_MODEL,
        "frame": settings.SCIFI_FRAME,
        "resolution": f"{settings.WIDTH}x{settings.HEIGHT}",
        "fps": settings.FPS,
    }


@app.post("/generate")
def generate_film(payload: GenerateRequest):
    try:
        result = generate(payload.premise, duration=payload.duration_seconds, seed=payload.seed)
    except (PlanError, QualityError, IntegrityError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except CostGuardTripped as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)[:500]) from exc
    return result.model_dump()
