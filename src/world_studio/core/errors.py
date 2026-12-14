"""Typed domain and operational errors for World Studio."""

from __future__ import annotations


class WorldStudioError(Exception):
    """Base exception for all World Studio domain and persistence errors."""


class ValidationError(WorldStudioError):
    """Raised when schema, property, range, or structural invariants fail."""


class UnitConversionError(ValidationError):
    """Raised when converting incompatible or unrecognized physical units."""


class NotFoundError(WorldStudioError):
    """Raised when a requested world, archetype, definition, instance, or snapshot is missing."""


class ConflictError(WorldStudioError):
    """Raised when an operation violates uniqueness or concurrency constraints."""


class DuplicateArchetypeVersionError(ConflictError):
    """Raised when attempting to re-register an identical archetype specification."""


class SchemaMigrationUnsupportedError(ValidationError):
    """Raised when attempting cross-archetype-version structural instance migration in M1a."""


class UndoNothingToUndoError(ConflictError):
    """Raised when the undo stack has no eligible undoable events."""


class RedoNothingToRedoError(ConflictError):
    """Raised when the redo stack has no eligible events."""


class UndoBlockedBySimulationError(ConflictError):
    """Raised when stateful simulation events touched the same target after the undo candidate."""


class ImmutableRecordError(WorldStudioError):
    """Raised when attempting to modify or delete an immutable record."""


class ForbiddenWriteError(WorldStudioError):
    """Raised when attempting a persistence write outside an active CommandBus WriteTransaction."""


class CanonicalHashMismatchError(WorldStudioError):
    """Raised when exported or imported world artifacts fail SHA-256 content verification."""


class InvalidRasterValueError(ValidationError):
    """Raised when a valid raster cell contains NaN or Infinity."""


class AssistantUnavailableError(WorldStudioError):
    """Raised when the AI assistant is unconfigured or the upstream LLM request fails."""
