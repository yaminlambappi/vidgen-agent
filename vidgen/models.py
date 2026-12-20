"""Unified data models for VidGen filmmaking pipeline."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class FilmBrief(BaseModel):
    """Expanded film brief from user prompt."""
    
    prompt: str = Field(description="Original user prompt")
    duration: int = Field(ge=5, le=120, description="Target duration in seconds")
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    language: str = "en-US"
    
    # Expanded creative direction
    subject: str | None = None
    audience: str | None = None
    emotional_intent: str | None = None
    visual_approach: str | None = None
    

class Shot(BaseModel):
    """Individual shot specification."""
    
    shot_id: int
    duration: float
    prompt: str = Field(description="Veo generation prompt")
    cinematography: str | None = None
    narrative_purpose: str | None = None
    

class FilmManifest(BaseModel):
    """Complete production manifest."""
    
    prompt: str
    brief: FilmBrief
    treatment: dict
    shots: list[Shot]
    final_video: str
    evaluation: dict
    cost_usd: float


# Legacy model for provider compatibility
class GenerationJob(BaseModel):
    """Video generation job specification."""
    job_id: str
    prompt: str
    duration: int
    status: str = "pending"
    artifact_uri: str | None = None
    error: str | None = None
