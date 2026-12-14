"""Text-first AI authoring assistant (Ecology vertical slice)."""

from world_studio.assistant.interpreter import (
    EcologyInterpreter,
    validate_ecology_changes,
)
from world_studio.assistant.models import (
    ApplyEcologyProposalRequest,
    AssistantDomain,
    AssistantStatus,
    ClarificationAnswer,
    ClarificationQuestion,
    EcologyProposal,
    InterpretEcologyRequest,
    ProposedChange,
    SpatialContextInput,
    ValidationIssue,
)
from world_studio.assistant.provider import LLMProvider, OpenAICompatibleProvider
from world_studio.assistant.terrain_synth import synthesize_terrain_patch_payload

__all__ = [
    "ApplyEcologyProposalRequest",
    "AssistantDomain",
    "AssistantStatus",
    "ClarificationAnswer",
    "ClarificationQuestion",
    "EcologyInterpreter",
    "EcologyProposal",
    "InterpretEcologyRequest",
    "LLMProvider",
    "OpenAICompatibleProvider",
    "ProposedChange",
    "SpatialContextInput",
    "ValidationIssue",
    "synthesize_terrain_patch_payload",
    "validate_ecology_changes",
]
