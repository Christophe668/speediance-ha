"""Data models and parsing for Speediance API responses."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import logging
import math
from datetime import datetime, timezone
from typing import Any

_LOGGER = logging.getLogger(__name__)
_MS_THRESHOLD = 1e12


@dataclass(frozen=True)
class Workout:
    """One completed training session."""

    training_id: int
    title: str
    kind: str
    start: datetime | None
    duration_s: int
    calories: int
    volume: float
    raw_type: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _int(value: Any, default: int = 0) -> int:
    num = _num(value)
    return default if num is None else int(num)


def _kind(raw_type: int) -> str:
    if raw_type == 5:
        return "program"
    if raw_type in (2, 6):
        return "course"
    if raw_type >= 1:
        return "free"
    return ""


def _start(record: dict[str, Any]) -> datetime | None:
    for key in ("startTimestamp", "endTimestamp"):
        ts = _num(record.get(key))
        if ts:
            if ts > _MS_THRESHOLD:
                ts /= 1000
            try:
                return datetime.fromtimestamp(ts, tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                return None
    return None


def parse_workouts(data: Any) -> list[Workout]:
    """Parse a userTrainingDataRecord payload, newest first."""
    if not isinstance(data, list):
        return []
    workouts: list[Workout] = []
    for record in data:
        if not isinstance(record, dict):
            continue
        training_id = _int(record.get("trainingId") or record.get("id"))
        if not training_id:
            _LOGGER.debug("Skipping workout record without an id")
            continue
        raw_type = _int(record.get("type"))
        workouts.append(
            Workout(
                training_id=training_id,
                title=str(record.get("title") or "Workout"),
                kind=_kind(raw_type),
                start=_start(record),
                duration_s=_int(record.get("trainingTime")),
                calories=_int(record.get("calorie")),
                volume=_num(record.get("totalCapacity")) or 0.0,
                raw_type=raw_type,
            )
        )
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    workouts.sort(key=lambda w: w.start or epoch, reverse=True)
    return workouts
