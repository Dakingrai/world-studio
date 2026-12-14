"""World clock, custom astronomical calendar mapping, season derivation, and PRNG seeding."""

from __future__ import annotations

import hashlib
import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from world_studio.core.errors import ValidationError
from world_studio.core.types import EpistemicState, ProvenanceValue


class WorldClockState(BaseModel):
    """Persisted monotonic world simulation clock and auto-snapshot retention policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    world_id: str
    current_tick: int = Field(default=0, ge=0)
    seconds_per_tick: float = Field(default=86400.0, gt=0.0)
    is_paused: bool = True
    prng_seed: int
    prng_step_counter: int = Field(default=0, ge=0)
    scheduled_events: list[dict[str, Any]] = Field(default_factory=list)
    auto_snapshot_interval_ticks: int | None = Field(default=None, ge=1)
    auto_snapshot_keep_recent: int = Field(default=10, ge=1)
    auto_snapshot_keep_one_per_season: bool = True


class CalendarReadout(BaseModel):
    """Resolved world-local calendar timestamp for a given clock state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    current_tick: int
    elapsed_seconds: float
    epistemic_state: EpistemicState
    year: int | None = None
    day_of_year: int | None = None
    day_fraction: float | None = None
    time_of_day_s: float | None = None
    active_season_id: str | None = None
    active_season_name: str | None = None


def validate_season_list(seasons: list[dict[str, Any]], *, days_per_year: float) -> None:
    """Validate an ordered, non-overlapping season partition covering [0, days_per_year)."""
    if days_per_year <= 0.0 or not math.isfinite(days_per_year):
        raise ValidationError("days_per_year must be positive and finite")
    if not seasons:
        raise ValidationError("Season list cannot be empty when defined")

    seen_ids: set[str] = set()
    cursor = 0.0
    tol = 1e-6
    for idx, entry in enumerate(seasons):
        if not isinstance(entry, dict):
            raise ValidationError(f"Season entry #{idx} must be a dict")
        sid = entry.get("season_id")
        name = entry.get("name")
        start = entry.get("start_day_of_year")
        dur = entry.get("duration_days")
        if not isinstance(sid, str) or not sid:
            raise ValidationError(f"Season entry #{idx} missing valid 'season_id'")
        if sid in seen_ids:
            raise ValidationError(f"Duplicate season_id '{sid}'")
        seen_ids.add(sid)
        if not isinstance(name, str) or not name:
            raise ValidationError(f"Season '{sid}' missing valid 'name'")
        if not isinstance(start, (int, float)) or not isinstance(dur, (int, float)):
            raise ValidationError(
                f"Season '{sid}' requires numeric start_day_of_year and duration_days"
            )
        if dur <= 0.0:
            raise ValidationError(f"Season '{sid}' duration_days must be > 0")
        if abs(float(start) - cursor) > tol:
            raise ValidationError(
                f"Season '{sid}' starts at day {start}, expected contiguous start at {cursor}"
            )
        cursor += float(dur)

    if abs(cursor - days_per_year) > 1e-4:
        raise ValidationError(
            f"Total season duration {cursor} does not equal days_per_year {days_per_year}"
        )


def derive_seasons_from_astronomy(
    *,
    days_per_year: float,
    axial_tilt_deg: float,
    reference_latitude_deg: float,
) -> list[dict[str, Any]]:
    """Derive canonical season definitions from axial tilt, latitude, and orbital year length.

    Used when a calendar singleton archetype marks 'seasons' as derived rather than authored.
    """
    if days_per_year <= 0.0:
        raise ValidationError("days_per_year must be > 0")
    if not (-90.0 <= reference_latitude_deg <= 90.0):
        raise ValidationError("reference_latitude_deg must be within [-90, 90]")
    if not (-90.0 <= axial_tilt_deg <= 90.0):
        raise ValidationError("axial_tilt_deg must be within [-90, 90]")

    # Negligible axial tilt or near-equatorial uniformity -> single perennial season
    if abs(axial_tilt_deg) < 0.5:
        return [
            {
                "season_id": "perennial",
                "name": "Perennial",
                "start_day_of_year": 0.0,
                "duration_days": float(days_per_year),
                "temp_offset_factor": 0.0,
            }
        ]

    quarter = float(days_per_year) / 4.0
    # Orbital day 0 is northern vernal equinox; southern hemisphere is shifted by half an orbit.
    hemisphere_sign = 1.0 if reference_latitude_deg >= 0.0 else -1.0
    tilt_sign = 1.0 if axial_tilt_deg >= 0.0 else -1.0
    effective_sign = hemisphere_sign * tilt_sign

    if effective_sign >= 0.0:
        ordered = [
            ("spring", "Spring", 0.0),
            ("summer", "Summer", 1.0),
            ("autumn", "Autumn", 0.0),
            ("winter", "Winter", -1.0),
        ]
    else:
        ordered = [
            ("autumn", "Autumn", 0.0),
            ("winter", "Winter", -1.0),
            ("spring", "Spring", 0.0),
            ("summer", "Summer", 1.0),
        ]

    result: list[dict[str, Any]] = []
    cursor = 0.0
    for i, (sid, label, factor) in enumerate(ordered):
        dur = quarter if i < 3 else (float(days_per_year) - cursor)
        result.append(
            {
                "season_id": sid,
                "name": label,
                "start_day_of_year": 0.0 if cursor == 0.0 else cursor,
                "duration_days": dur,
                "temp_offset_factor": 0.0 if factor == 0.0 else factor,
            }
        )
        cursor += dur
    return result


def resolve_calendar_readout(
    clock: WorldClockState,
    calendar_properties: dict[str, ProvenanceValue] | None = None,
    *,
    day_length_pv: ProvenanceValue | None = None,
    days_per_year_pv: ProvenanceValue | None = None,
    seasons_pv: ProvenanceValue | None = None,
) -> CalendarReadout:
    """Resolve current_tick into world calendar time using resolved singleton semantic values."""
    elapsed_s = float(clock.current_tick) * float(clock.seconds_per_tick)
    day_len_pv = (
        day_length_pv
        if day_length_pv is not None
        else (calendar_properties.get("day_length_seconds") if calendar_properties else None)
    )
    year_days_pv = (
        days_per_year_pv
        if days_per_year_pv is not None
        else (calendar_properties.get("days_per_year") if calendar_properties else None)
    )
    resolved_seasons_pv = (
        seasons_pv
        if seasons_pv is not None
        else (calendar_properties.get("seasons") if calendar_properties else None)
    )
    if (
        day_len_pv is None
        or year_days_pv is None
        or day_len_pv.epistemic_state == EpistemicState.UNKNOWN
        or year_days_pv.epistemic_state == EpistemicState.UNKNOWN
        or not isinstance(day_len_pv.value, (int, float))
        or not isinstance(year_days_pv.value, (int, float))
    ):
        return CalendarReadout(
            current_tick=clock.current_tick,
            elapsed_seconds=elapsed_s,
            epistemic_state=EpistemicState.UNKNOWN,
        )

    day_len_s = float(day_len_pv.value)
    days_per_year = float(year_days_pv.value)
    if day_len_s <= 0.0 or days_per_year <= 0.0:
        raise ValidationError("Calendar day_length_seconds and days_per_year must be > 0")

    total_days = elapsed_s / day_len_s
    year = int(math.floor(total_days / days_per_year))
    day_within_year_float = total_days - (year * days_per_year)
    # Guard floating-point rounding near boundary
    if day_within_year_float >= days_per_year:
        day_within_year_float = 0.0
        year += 1
    day_of_year = int(math.floor(day_within_year_float))
    day_fraction = day_within_year_float - day_of_year
    time_of_day_s = day_fraction * day_len_s

    active_season_id: str | None = None
    active_season_name: str | None = None
    if (
        resolved_seasons_pv is not None
        and resolved_seasons_pv.epistemic_state != EpistemicState.UNKNOWN
        and isinstance(resolved_seasons_pv.value, list)
    ):
        for entry in resolved_seasons_pv.value:
            if isinstance(entry, dict):
                start = float(entry.get("start_day_of_year", 0.0))
                dur = float(entry.get("duration_days", 0.0))
                if start <= day_within_year_float < start + dur:
                    active_season_id = str(entry.get("season_id"))
                    active_season_name = str(entry.get("name"))
                    break

    return CalendarReadout(
        current_tick=clock.current_tick,
        elapsed_seconds=elapsed_s,
        epistemic_state=EpistemicState.DERIVED,
        year=year,
        day_of_year=day_of_year,
        day_fraction=0.0 if day_fraction == 0.0 else day_fraction,
        time_of_day_s=0.0 if time_of_day_s == 0.0 else time_of_day_s,
        active_season_id=active_season_id,
        active_season_name=active_season_name,
    )


def ticks_until_calendar_target(
    clock: WorldClockState,
    target: Literal["next_day", "next_season"],
    *,
    day_length_pv: ProvenanceValue | None,
    days_per_year_pv: ProvenanceValue | None,
    seasons_pv: ProvenanceValue | None = None,
) -> int:
    """Compute ticks >= 1 required to reach the next orbital day or next season boundary."""
    if (
        day_length_pv is None
        or day_length_pv.epistemic_state == EpistemicState.UNKNOWN
        or not isinstance(day_length_pv.value, (int, float))
    ):
        raise ValidationError(
            f"Cannot step until '{target}' because calendar 'day_length' fundamental is unknown"
        )
    day_len_s = float(day_length_pv.value)
    if day_len_s <= 0.0:
        raise ValidationError("Calendar day_length must be > 0")

    elapsed_s = float(clock.current_tick) * float(clock.seconds_per_tick)
    if target == "next_day":
        next_day_index = math.floor(elapsed_s / day_len_s + 1e-9) + 1
        target_s = next_day_index * day_len_s
        rem_s = max(0.0, target_s - elapsed_s)
        return max(1, int(math.ceil(rem_s / float(clock.seconds_per_tick) - 1e-9)))

    # target == "next_season"
    if (
        days_per_year_pv is None
        or days_per_year_pv.epistemic_state == EpistemicState.UNKNOWN
        or not isinstance(days_per_year_pv.value, (int, float))
        or seasons_pv is None
        or seasons_pv.epistemic_state == EpistemicState.UNKNOWN
        or not isinstance(seasons_pv.value, list)
        or not seasons_pv.value
    ):
        raise ValidationError(
            "Cannot step until 'next_season' because calendar 'days_per_year' or 'seasons' is unknown"
        )

    days_per_year = float(days_per_year_pv.value)
    total_days = elapsed_s / day_len_s
    year = int(math.floor(total_days / days_per_year))
    day_in_year = total_days - year * days_per_year
    if day_in_year >= days_per_year:
        day_in_year = 0.0
        year += 1

    seasons = [e for e in seasons_pv.value if isinstance(e, dict)]
    if len(seasons) <= 1:
        # Single perennial season -> advance to start of next orbital year
        target_total_days = (year + 1) * days_per_year
    else:
        next_start_in_year: float | None = None
        for entry in seasons:
            s_start = float(entry.get("start_day_of_year", 0.0))
            if s_start > day_in_year + 1e-9 and (
                next_start_in_year is None or s_start < next_start_in_year
            ):
                next_start_in_year = s_start
        if next_start_in_year is not None:
            target_total_days = year * days_per_year + next_start_in_year
        else:
            first_start = min(float(e.get("start_day_of_year", 0.0)) for e in seasons)
            target_total_days = (year + 1) * days_per_year + first_start

    rem_s = max(0.0, target_total_days * day_len_s - elapsed_s)
    return max(1, int(math.ceil(rem_s / float(clock.seconds_per_tick) - 1e-9)))


def derive_substream_seed(
    world_seed: int,
    scope: str,
    *,
    tick: int = 0,
    coords: tuple[int, int] | None = None,
) -> int:
    """Derive a deterministic 63-bit non-negative PRNG seed independent of execution order."""
    coord_part = f"{coords[0]}:{coords[1]}" if coords is not None else "global"
    material = f"ws-prng-v1|{world_seed}|{scope}|tick={tick}|coord={coord_part}".encode()
    digest = hashlib.sha256(material).digest()
    return int.from_bytes(digest[:8], byteorder="little", signed=False) & ((1 << 63) - 1)
