"""Pydantic v2 request and proposal models for the Ecology AI authoring assistant."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from world_studio.core.types import PlanarGeometry

AssistantDomain = Literal["world", "ecology", "geography"]

AllowedProposalCommandType = Literal[
    "RegisterArchetype",
    "ActivateChunks",
    "PaintTerrainRegion",
    "CreateDefinition",
    "UpdateDefinition",
    "CreateInstance",
    "UpdateInstance",
    "UpsertSingletonInstance",
    "CreateRelationship",
]

PreviewVisualKind = Literal[
    "pasture", "livestock", "shelter", "plant", "water", "terrain", "other"
]


class AssistantStatus(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    configured: bool
    provider: str
    model: str | None = None
    available_models: list[str] = Field(default_factory=list)
    message: str = ""


class SpatialContextInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    geometry: PlanarGeometry
    label: str | None = None


class ClarificationAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    question_id: str
    question: str
    answer: str = ""


class InterpretEcologyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    domain: AssistantDomain = "ecology"
    description: str = Field(min_length=1)
    model: str | None = None
    spatial_context: SpatialContextInput | None = None
    clarification_answers: list[ClarificationAnswer] = Field(default_factory=list)
    refinement_instruction: str | None = None
    previous_proposal_summary: str | None = None


class ClarificationQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    question: str = Field(min_length=1)
    why_it_matters: str = ""
    suggested_default: str = ""


class ProposedChange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ref: str | None = None
    summary: str = Field(min_length=1)
    command_type: AllowedProposalCommandType
    payload: dict[str, Any] = Field(default_factory=dict)
    spatial_preview: PlanarGeometry | None = None
    preview_label: str | None = None
    preview_kind: PreviewVisualKind = "other"


class ValidationIssue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    step_index: int | None = None
    message: str


class CanonicalSummaryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    section: Literal[
        "geography",
        "environment",
        "ecology",
        "inhabitants",
        "settlements",
        "technology",
    ]
    summary_md: str = Field(min_length=1)


class EcologyProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    base_event_seq: int
    summary: str
    affected_sections: list[str] = Field(default_factory=list)
    changes: list[ProposedChange] = Field(default_factory=list)
    canonical_updates: list[CanonicalSummaryUpdate] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    questions: list[ClarificationQuestion] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    validation_issues: list[ValidationIssue] = Field(default_factory=list)


class ApplyEcologyProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    domain: AssistantDomain = "world"
    description: str | None = None
    description_note_id: str | None = None
    label: str = "Shape World update"
    summary: str = ""
    assumptions: list[str] = Field(default_factory=list)
    canonical_updates: list[CanonicalSummaryUpdate] = Field(default_factory=list)
    changes: list[ProposedChange] = Field(min_length=1)
