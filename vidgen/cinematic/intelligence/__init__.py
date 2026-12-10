"""
Cinematic intelligence layer — AI creative roles for vidgen-agent V2.

Each role is a callable class that takes a Gemini client, budget, and inputs,
and returns a validated Pydantic model. Roles share client infrastructure but
have clearly defined input and output contracts.

Roles:
  BrandAnalyst           — business and audience analysis from brief
  CampaignStrategist     — campaign objectives and messaging hierarchy
  CreativeDirector       — multi-concept development with emotional hooks
  Screenwriter           — scene-level narrative and dialogue beats
  TreatmentWriter        — shot-level visual treatment with cinematography spec
  ArtDirector            — visual identity, color script, typography direction
  Cinematographer        — per-shot camera specification
  VisualMemoryManager    — cross-shot identity tracking and reference registry
  ImageCritic            — multimodal keyframe evaluation
  VideoCritic            — multimodal take evaluation with frame sampling
  ContinuitySupervisor   — cross-shot coherence checks
  CorrectionEngine       — targeted defect diagnosis and prompt revision
  FilmEditor             — edit decision list construction
  SoundDirector          — narration, music, and SFX direction
  FinalQualitySupervisor — integrated final film assessment
"""

from .models import (
    BrandProfile,
    CampaignStrategy,
    CinematicConcept,
    CinematicConceptSet,
    CommercialConcept,
    CommercialConceptScore,
    CommercialConceptSet,
    CorrectionDirective,
    EditDecisionList,
    EvaluationResult,
    ProductionBible,
    ShotSpec,
    SoundDesignPlan,
    TreatmentPlan,
    VisualDevelopment,
    VisualIdentity,
    VisualPrompt,
)
from .roles import (
    ArtDirector,
    BrandAnalyst,
    CampaignStrategist,
    Cinematographer,
    ContinuitySupervisor,
    CorrectionEngine,
    CreativeDirector,
    FilmEditor,
    FinalQualitySupervisor,
    ImageCritic,
    Screenwriter,
    SoundDirector,
    TreatmentWriter,
    VideoCritic,
    VisualMemoryManager,
)

__all__ = [
    # Models
    "BrandProfile",
    "CampaignStrategy",
    "CinematicConcept",
    "CinematicConceptSet",
    "CommercialConcept",
    "CommercialConceptScore",
    "CommercialConceptSet",
    "CorrectionDirective",
    "EditDecisionList",
    "EvaluationResult",
    "ProductionBible",
    "ShotSpec",
    "SoundDesignPlan",
    "TreatmentPlan",
    "VisualDevelopment",
    "VisualIdentity",
    "VisualPrompt",
    # Roles
    "ArtDirector",
    "BrandAnalyst",
    "CampaignStrategist",
    "Cinematographer",
    "ContinuitySupervisor",
    "CorrectionEngine",
    "CreativeDirector",
    "FilmEditor",
    "FinalQualitySupervisor",
    "ImageCritic",
    "Screenwriter",
    "SoundDirector",
    "TreatmentWriter",
    "VideoCritic",
    "VisualMemoryManager",
]
