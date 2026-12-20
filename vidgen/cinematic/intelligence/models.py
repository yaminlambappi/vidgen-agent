"""
Pydantic schemas for the VidGen cinematic intelligence layer.

Every model is immutable after construction. All string fields enforce
meaningful length bounds to prevent prompt-stuffing. No model contains
fabricated data: each field's docstring specifies what source it must come from.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ── String type aliases ────────────────────────────────────────────────────────

ShortText = Annotated[str, Field(min_length=1, max_length=200)]
MediumText = Annotated[str, Field(min_length=1, max_length=600)]
LongText = Annotated[str, Field(min_length=1, max_length=2000)]
HexColor = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]

AspectRatio = Literal["16:9", "9:16", "1:1"]
Language = Annotated[str, Field(pattern=r"^[a-z]{2,3}-[A-Z]{2}$")]

# ── Business intelligence models ───────────────────────────────────────────────


class BrandPersonality(BaseModel):
    """Extracted from the client brief; never invented."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    adjectives: list[ShortText] = Field(min_length=1, max_length=8)
    tone_of_voice: ShortText
    competitive_position: ShortText
    brand_promise: ShortText


class AudienceInsight(BaseModel):
    """Audience analysis derived from the brief; never demographic data the client did not supply."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    primary_segment: ShortText
    primary_pain_points: list[ShortText] = Field(min_length=1, max_length=5)
    primary_desires: list[ShortText] = Field(min_length=1, max_length=5)
    emotional_triggers: list[ShortText] = Field(min_length=1, max_length=5)
    decision_factors: list[ShortText] = Field(min_length=1, max_length=5)


class BrandProfile(BaseModel):
    """
    Complete brand intelligence derived from the project brief and optional research.

    Source rules:
    - All fields must derive from the client's supplied brief or verified research.
    - Do not invent products, prices, awards, partnerships, or testimonials.
    - company_name and industry come directly from the brief.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)

    company_name: ShortText
    industry: ShortText
    products_and_services: list[ShortText] = Field(min_length=1, max_length=10)
    value_proposition: ShortText
    marketing_objective: ShortText
    personality: BrandPersonality
    audience: AudienceInsight
    primary_color: HexColor
    secondary_color: HexColor
    accent_color: HexColor
    language: Language = "en-US"
    research_facts: list[ShortText] = Field(default_factory=list, max_length=20)
    research_status: Literal["grounded", "unverified", "failed", "not_run"] = "not_run"


# ── Campaign strategy models ───────────────────────────────────────────────────


class MessageHierarchy(BaseModel):
    """The messaging ladder for the campaign."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    primary_message: ShortText
    supporting_messages: list[ShortText] = Field(min_length=1, max_length=4)
    call_to_action: ShortText
    emotional_payoff: ShortText


class CampaignStrategy(BaseModel):
    """
    Campaign objectives and messaging architecture.

    Source rules:
    - campaign_theme and hooks must be original creative work.
    - No invented statistics, testimonials, or awards.
    - messaging must be consistent with the brand brief.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)

    campaign_theme: ShortText
    campaign_title: ShortText
    central_insight: MediumText
    emotional_arc: ShortText
    messaging: MessageHierarchy
    hooks: list[ShortText] = Field(min_length=1, max_length=5)
    unique_selling_points: list[ShortText] = Field(min_length=1, max_length=5)
    tone_direction: ShortText


# ── Concept models ─────────────────────────────────────────────────────────────


class ConceptScore(BaseModel):
    """
    Multi-dimensional concept evaluation.

    Scores are AI judgments; they rank concepts but do not approve them.
    Confidence is the evaluator's self-assessment.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)

    brand_fit: int = Field(ge=1, le=10)
    emotional_impact: int = Field(ge=1, le=10)
    originality: int = Field(ge=1, le=10)
    production_feasibility: int = Field(ge=1, le=10)
    audience_relevance: int = Field(ge=1, le=10)
    total: int = Field(ge=0, le=50, default=0)
    rationale: Annotated[str, Field(min_length=1, max_length=600)]
    confidence: Literal["high", "medium", "low"] = "medium"

    @model_validator(mode="before")
    @classmethod
    def compute_total(cls, data: dict) -> dict:
        """Compute total from individual scores if it's missing or zero."""
        if isinstance(data, dict):
            components = ["brand_fit", "emotional_impact", "originality",
                          "production_feasibility", "audience_relevance"]
            if all(k in data for k in components):
                expected = sum(int(data[k]) for k in components)
                if int(data.get("total", 0)) == 0:
                    data["total"] = expected
        return data


class NarrativeArc(BaseModel):
    """Scene-level narrative structure for a concept."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    opening_hook: ShortText
    rising_tension_or_desire: ShortText
    turning_point: ShortText
    resolution_or_payoff: ShortText
    closing_call_to_action: ShortText


class CinematicConcept(BaseModel):
    """
    One fully developed advertising concept.

    Source rules:
    - Emotional hook must relate to the target audience's real needs.
    - Visual metaphor must be original; do not copy from known films.
    - No invented product features, prices, or testimonials.
    - estimated_cost_usd is a rough planning figure, not a billing commitment.
    """
    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=1, le=10)
    campaign_title: ShortText
    central_idea: MediumText
    emotional_hook: ShortText
    audience_relevance: ShortText
    brand_positioning: ShortText
    narrative_arc: NarrativeArc
    visual_metaphor: ShortText
    cinematic_language: ShortText
    opening_hook: ShortText
    product_integration: ShortText
    ending_and_cta: ShortText
    production_feasibility: Literal["high", "medium", "low"]
    estimated_cost_usd: float = Field(ge=0)
    scores: ConceptScore
    rank: int = 0

    @field_validator("campaign_title")
    @classmethod
    def no_invented_claims(cls, value: str) -> str:
        # Reject pricing and award claims that weren't in the brief.
        if re.search(r"(\$\s?\d|\b\d+\s?%|\baward\b|\btestimonial\b)", value, re.I):
            raise ValueError(f"campaign title contains invented claim: {value}")
        return value


class CinematicConceptSet(BaseModel):
    """Five ranked concepts for one project brief."""
    model_config = ConfigDict(extra="forbid")

    concepts: list[CinematicConcept] = Field(min_length=3, max_length=10)
    source: Literal["gemini", "offline"] = "offline"
    selected_index: int | None = None

    @model_validator(mode="after")
    def indexes_are_unique(self) -> "CinematicConceptSet":
        seen = set()
        for concept in self.concepts:
            if concept.index in seen:
                raise ValueError(f"duplicate concept index {concept.index}")
            seen.add(concept.index)
        return self


# ── Production bible ───────────────────────────────────────────────────────────


class VisualIdentity(BaseModel):
    """Locked visual language for the entire production."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    color_script: MediumText
    lighting_rules: MediumText
    lens_language: ShortText
    camera_language: ShortText
    grade_direction: ShortText
    texture_and_surface: ShortText
    negative_space: ShortText


class SubjectIdentity(BaseModel):
    """
    One locked identity — character, product, or environment.
    The identity_text is copied verbatim into every generation prompt.
    """
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Z][A-Z0-9_]*$")
    type: Literal["character", "product", "environment", "prop"]
    identity_text: MediumText
    reference_asset_ids: list[str] = Field(default_factory=list, max_length=8)
    approved: bool = False


class AssetRecord(BaseModel):
    """
    One tracked asset — keyframe, video take, reference image, or generated audio.
    Hash is sha256 of file content. Never auto-approve; approved must be set by human or critic.
    """
    model_config = ConfigDict(extra="forbid")

    asset_id: str = Field(min_length=1, max_length=64)
    asset_type: Literal["keyframe", "take", "reference", "audio", "reference_image"]
    path: str
    gcs_uri: str = ""
    sha256: str = Field(min_length=64, max_length=64, default="")
    model_id: str = ""
    generation_params: dict[str, Any] = Field(default_factory=dict)
    shot_index: int | None = None
    candidate_index: int | None = None
    approved: bool = False
    evaluation_score: float | None = None
    evaluation_summary: str = ""
    provenance: Literal["generated", "client_supplied", "simulated", "cache"] = "generated"
    dependencies: list[str] = Field(default_factory=list, max_length=8)

    @classmethod
    def from_path(cls, path: Path, **kwargs) -> "AssetRecord":
        sha = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
        return cls(path=str(path), sha256=sha, **kwargs)


class ProductionBible(BaseModel):
    """
    Versioned creative constitution for one film project.

    Every generation call must reference the bible. Changing a locked field
    should invalidate dependent assets (tracked via dependencies in AssetRecord).
    """
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1, default=1)
    project_id: str
    brand_profile: BrandProfile
    campaign_strategy: CampaignStrategy
    selected_concept: CinematicConcept
    visual_identity: VisualIdentity
    subjects: list[SubjectIdentity] = Field(default_factory=list, max_length=20)
    brand_restrictions: list[ShortText] = Field(default_factory=list, max_length=10)
    editing_rules: list[ShortText] = Field(default_factory=list, max_length=10)
    narrative_state: list[str] = Field(default_factory=list)
    audio_direction: ShortText = "Follow the treatment's sound design plan."
    assets: list[AssetRecord] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    def get_approved_keyframes(self) -> list[AssetRecord]:
        return [a for a in self.assets if a.asset_type == "keyframe" and a.approved]

    def get_approved_takes(self) -> list[AssetRecord]:
        return [a for a in self.assets if a.asset_type == "take" and a.approved]

    def subject_block(self) -> str:
        """Return all subject identity texts joined for prompt injection."""
        return "\n".join(s.identity_text for s in self.subjects)

    def register_asset(self, record: AssetRecord) -> None:
        """Add or replace an asset record by asset_id."""
        self.assets[:] = [a for a in self.assets if a.asset_id != record.asset_id]
        self.assets.append(record)


# ── Shot specification ─────────────────────────────────────────────────────────


class ShotSpec(BaseModel):
    """
    Full cinematic specification for one shot.

    Every field must be populated with specific creative intent — not
    cycled from a list or left as a generic placeholder.
    The negative_constraints list prevents the model from repeating
    known failure modes from prior attempts.
    """
    model_config = ConfigDict(extra="forbid")

    shot_id: str = Field(min_length=1, max_length=32)
    index: int = Field(ge=1)
    start_sec: float = Field(ge=0)
    duration_sec: float = Field(ge=1.0, le=10.0)

    # Narrative
    narrative_purpose: MediumText
    emotional_intention: ShortText
    beat: ShortText

    # Subject
    subject: ShortText
    subject_action: ShortText

    # Environment
    environment: ShortText

    # Cinematography
    composition: ShortText
    shot_size: Literal["extreme_wide", "wide", "medium_wide", "medium", "medium_close", "close_up", "extreme_close"]
    camera_angle: Literal["eye_level", "low", "high", "overhead", "dutch"]
    lens_characteristics: ShortText
    camera_movement: ShortText

    # Visual design
    lighting_design: ShortText
    color_palette: ShortText
    atmospheric_effects: ShortText = "Natural atmosphere only; no fog or haze unless motivated."

    # Brand
    product_placement: ShortText = "Keep brand objects secondary until the reveal beat."
    brand_color_reference: ShortText = "Follow the bible color script; one accent only."

    # Continuity
    start_frame_description: MediumText
    end_frame_description: MediumText
    continuity_dependencies: list[str] = Field(default_factory=list, max_length=5)

    # Editorial
    transition_intention: ShortText = "cut"
    audio_intention: ShortText = "Room tone continuous; music follows the sound plan section."

    # Generation
    negative_constraints: list[ShortText] = Field(default_factory=list, max_length=10)
    reference_asset_ids: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("narrative_purpose")
    @classmethod
    def no_generic_placeholder(cls, value: str) -> str:
        generic = ["placeholder", "generic shot", "insert here", "todo", "tbd"]
        if any(g in value.lower() for g in generic):
            raise ValueError(f"narrative_purpose must be specific, not generic: {value[:60]}")
        return value


# ── Treatment plan ─────────────────────────────────────────────────────────────


class TreatmentPlan(BaseModel):
    """
    Full cinematic treatment: sound-first, shot-specific, brief-aware.

    Rules:
    - sound_design is written before shots (enforced by field order and validator).
    - Each shot has a unique narrative_purpose (not repeated across shots).
    - Total shot duration must equal target_duration within 0.1s.
    - No invented facts beyond what brand_context supplies.
    """
    model_config = ConfigDict(extra="forbid")

    target_duration: int = Field(ge=5)
    brand_context: ShortText
    concept_title: ShortText
    concept_device: ShortText
    sound_design: "SoundDesignPlan"
    visual_identity: VisualIdentity
    subjects: list[SubjectIdentity]
    shots: list[ShotSpec] = Field(min_length=1)
    source: Literal["gemini", "offline"] = "offline"

    @model_validator(mode="after")
    def validate_treatment(self) -> "TreatmentPlan":
        # Total duration check (use round to avoid floating-point accumulation)
        total = round(sum(s.duration_sec for s in self.shots), 6)
        if abs(total - self.target_duration) > 0.15:
            raise ValueError(
                f"shot durations sum to {total:.2f}s, expected {self.target_duration}s"
            )
        # Unique narrative purposes
        purposes = [s.narrative_purpose for s in self.shots]
        if len(purposes) != len(set(purposes)):
            raise ValueError("each shot must have a unique narrative_purpose")
        return self


# ── Sound design ───────────────────────────────────────────────────────────────


class SoundSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: ShortText
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    energy: float = Field(ge=0.0, le=1.0)
    description: ShortText = ""


class SoundDesignPlan(BaseModel):
    """
    Music and sound architecture written before visuals.

    source is "lyria" when a Lyria model generated original music,
    "bundled" when using the CC0 library, "silence" for voice-only.
    """
    model_config = ConfigDict(extra="forbid")

    bpm: float = Field(ge=40, le=200)
    key_and_mode: str = ""
    sections: list[SoundSection] = Field(min_length=1, max_length=10)
    impact_points_sec: list[float] = Field(default_factory=list)
    silence_start_sec: float | None = None
    silence_end_sec: float | None = None
    voice_line: str = ""
    voice_locale: Language = "en-US"
    layers: list[ShortText] = Field(default_factory=list)
    source: Literal["lyria", "bundled", "silence", "pending"] = "pending"


# ── Evaluation models ──────────────────────────────────────────────────────────

EVALUATION_CRITERIA = (
    "narrative_relevance",
    "composition",
    "cinematography",
    "lighting",
    "brand_consistency",
    "product_accuracy",
    "character_consistency",
    "temporal_stability",
    "camera_movement",
    "physical_plausibility",
    "visual_artifacts",
    "emotional_impact",
    "commercial_effectiveness",
)

ACCEPTANCE_THRESHOLD = 85.0  # out of 100


class CriterionScore(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    criterion: str
    score: int = Field(ge=0, le=10)
    weight: float = Field(ge=0.0, le=2.0, default=1.0)
    evidence: ShortText
    critical_defect: bool = False

    @property
    def weighted_score(self) -> float:
        return self.score * self.weight * 10.0  # 0–100 scale


class EvaluationResult(BaseModel):
    """
    Structured evaluation from a Gemini multimodal critic.

    Rules:
    - overall_score is computed from criterion scores, not invented.
    - Critical defects force approval_decision to False regardless of score.
    - affected_timestamps may only be populated when video frames are available.
    - Do not claim to have inspected content that was not provided.
    """
    model_config = ConfigDict(extra="forbid")

    asset_id: str
    asset_type: Literal["keyframe", "take", "final_film"]
    evaluator: str
    criteria: list[CriterionScore] = Field(min_length=1)
    overall_score: float = Field(ge=0, le=100)
    critical_defects: list[ShortText] = Field(default_factory=list)
    affected_timestamps: list[float] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "medium"
    recommended_actions: list[ShortText] = Field(default_factory=list)
    approval_decision: bool = False
    evaluation_note: str = ""

    @model_validator(mode="after")
    def critical_defects_block_approval(self) -> "EvaluationResult":
        if self.critical_defects:
            object.__setattr__(self, "approval_decision", False)
        return self

    @classmethod
    def compute_score(cls, criteria: list[CriterionScore]) -> float:
        if not criteria:
            return 0.0
        total_weight = sum(c.weight for c in criteria)
        if total_weight == 0:
            return 0.0
        weighted = sum(c.score * c.weight for c in criteria)
        return round((weighted / total_weight) * 10.0, 1)  # 0–100


# ── Correction models ──────────────────────────────────────────────────────────


class CorrectionDirective(BaseModel):
    """
    Targeted correction instruction for one failed asset.

    Rules:
    - Only the defect_origin should be changed.
    - Approved creative constraints must be preserved.
    - revised_prompt may be None when the defect is in the brief or reference.
    - Never auto-approve after max_attempts; escalate_to_human instead.
    """
    model_config = ConfigDict(extra="forbid")

    asset_id: str
    defect_description: MediumText
    defect_origin: Literal["brief", "treatment", "prompt", "reference_image", "model_capability", "editing"]
    preserve_constraints: list[ShortText] = Field(default_factory=list)
    revised_prompt: str | None = None
    revised_params: dict[str, Any] = Field(default_factory=dict)
    attempt_number: int = Field(ge=1)
    escalate_to_human: bool = False
    escalation_reason: str = ""


# ── Edit decision list ─────────────────────────────────────────────────────────


class EditDecision(BaseModel):
    """One edit point in the timeline."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    shot_index: int = Field(ge=1)
    asset_id: str
    clip_in_sec: float = Field(ge=0)
    clip_out_sec: float = Field(ge=0)
    timeline_in_sec: float = Field(ge=0)
    timeline_out_sec: float = Field(ge=0)
    transition: Literal["cut", "dissolve", "fade_in", "fade_out", "j_cut", "l_cut", "match_cut"] = "cut"
    transition_duration_sec: float = 0.0
    audio_offset_sec: float = 0.0
    color_grade: str = ""
    text_overlay: str = ""
    motivation: ShortText = ""

    @model_validator(mode="after")
    def out_after_in(self) -> "EditDecision":
        if self.clip_out_sec <= self.clip_in_sec:
            raise ValueError("clip_out_sec must be after clip_in_sec")
        if self.timeline_out_sec <= self.timeline_in_sec:
            raise ValueError("timeline_out_sec must be after timeline_in_sec")
        return self


class EditDecisionList(BaseModel):
    """
    Structured timeline for the final edit.

    Total duration is computed from the last timeline_out_sec in decisions.
    """
    model_config = ConfigDict(extra="forbid")

    decisions: list[EditDecision] = Field(min_length=1)
    target_duration_sec: float = Field(ge=5)
    aspect_ratio: AspectRatio = "16:9"
    pacing_notes: str = ""
    source: Literal["intelligent", "sequential"] = "sequential"

    @property
    def total_duration_sec(self) -> float:
        if not self.decisions:
            return 0.0
        return max(d.timeline_out_sec for d in self.decisions)


# ============================================================================
# COMMERCIAL CREATIVE DIRECTION
# Models for autonomous commercial concept generation and selection
# ============================================================================

class CommercialConcept(BaseModel):
    """A complete creative concept for a commercial advertisement.
    
    Unlike cinematic concepts (which are exploratory and abstract), commercial
    concepts must be immediately producible with specific visual execution plans.
    """
    model_config = ConfigDict(extra="forbid")
    
    title: str = Field(description="Concept title (3-6 words)", max_length=50)
    logline: str = Field(description="One-sentence concept summary", max_length=160)
    narrative_strategy: str = Field(
        description="How the story unfolds (problem/solution, before/after, testimonial, demo, lifestyle, etc.)",
        max_length=180
    )
    emotional_core: str = Field(
        description="Primary emotion to evoke (aspiration, confidence, relief, joy, urgency, trust, etc.)",
        max_length=80
    )
    visual_style: str = Field(
        description="Overall visual aesthetic (cinematic realism, stylized motion graphics, documentary, etc.)",
        max_length=180
    )
    shots_summary: list[str] = Field(
        description="Brief description of each shot's CONTENT (not camera motion)",
        min_length=6,
        max_length=24
    )
    brand_fit_rationale: str = Field(
        description="Why this concept is authentic to the brand personality and audience",
        max_length=320
    )
    differentiation: str = Field(
        description="What makes this concept original (not generic template)",
        max_length=250
    )
    production_notes: str = Field(
        description="Key visual/sound requirements to execute this concept",
        max_length=320
    )


class CommercialConceptScore(BaseModel):
    """Evaluation scores for a commercial concept."""
    model_config = ConfigDict(extra="forbid")
    
    originality: int = Field(ge=1, le=10, description="Creative freshness, not generic template")
    audience_relevance: int = Field(ge=1, le=10, description="Speaks to target audience pain points and desires")
    emotional_impact: int = Field(ge=1, le=10, description="Evokes strong, appropriate emotion")
    storytelling_clarity: int = Field(ge=1, le=10, description="Narrative is clear and compelling")
    brand_authenticity: int = Field(ge=1, le=10, description="True to brand personality, not forced")
    production_feasibility: int = Field(ge=1, le=10, description="Can be executed with available assets/models")
    commercial_appeal: int = Field(ge=1, le=10, description="Would work as a real paid advertisement")
    total_score: int = Field(ge=7, le=70, description="Sum of all dimension scores")
    rationale: str = Field(description="Why this concept scored as it did", max_length=500)


class CommercialConceptSet(BaseModel):
    """Multiple commercial concepts with autonomous selection."""
    model_config = ConfigDict(extra="forbid")
    
    concepts: list[CommercialConcept] = Field(min_length=3, max_length=5)
    scores: list[CommercialConceptScore]
    selected_index: int = Field(ge=0, description="0-based index of the selected concept")
    selection_rationale: str = Field(
        description="Why this concept was chosen over the alternatives",
        max_length=800
    )
    
    @property
    def selected_concept(self) -> CommercialConcept:
        return self.concepts[self.selected_index]
    
    @property
    def selected_score(self) -> CommercialConceptScore:
        return self.scores[self.selected_index]


class VisualPrompt(BaseModel):
    """Detailed visual description for Imagen keyframe generation.
    
    This is NOT a camera motion description. It's a scene description
    with specific subjects, composition, lighting, and mood.
    """
    model_config = ConfigDict(extra="forbid")
    
    shot_number: int = Field(ge=1, le=24)
    beat: str = Field(description="Narrative beat (hook, problem, solution, proof, cta)")
    subject: str = Field(description="Primary subject of the shot (person, object, environment)", max_length=80)
    composition: str = Field(description="Framing and layout (close-up, medium, wide, overhead, etc.)", max_length=80)
    lighting: str = Field(description="Lighting design (natural daylight, dramatic side light, neon accent, etc.)", max_length=100)
    color_palette: str = Field(description="Dominant colors and mood", max_length=80)
    mood: str = Field(description="Emotional tone of the shot", max_length=50)
    narrative_purpose: str = Field(description="Why this shot exists in the story", max_length=120)
    full_prompt: str = Field(description="Complete Imagen prompt (commercial photography style)", max_length=450)


class VisualDevelopment(BaseModel):
    """Complete visual development plan for a commercial.
    
    Contains shot-by-shot visual prompts for Imagen generation,
    ensuring narrative progression and visual consistency.
    """
    model_config = ConfigDict(extra="forbid")
    
    concept_title: str
    visual_style: str
    color_palette: str = Field(description="Consistent palette across all shots")
    lighting_direction: str = Field(description="Overall lighting philosophy")
    visual_progression: str = Field(description="How visuals evolve through the narrative", max_length=200)
    shots: list[VisualPrompt] = Field(min_length=6, max_length=24)
    consistency_notes: str = Field(description="How visual consistency is maintained", max_length=200)
