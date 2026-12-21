"""Pure statistics over workouts.

Every function takes ``now`` as a tz-aware local datetime; workout start
times (UTC) are converted to ``now.tzinfo`` before any calendar math.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from .models import Workout


@dataclass(frozen=True)
class Rolling:
    """Totals over the last 7 days."""

    volume: float
    minutes: float
    calories: int


def _starts(workouts: Iterable[Workout], now: datetime) -> list[tuple[datetime, Workout]]:
    return [
        (w.start.astimezone(now.tzinfo), w) for w in workouts if w.start is not None
    ]


def days_since_last(workouts: list[Workout], now: datetime) -> int | None:
    """Local calendar days since the most recent workout."""
    starts = [start for start, _ in _starts(workouts, now) if start <= now]
    if not starts:
        return None
    return (now.date() - max(starts).date()).days


def workouts_this_week(workouts: list[Workout], now: datetime) -> int:
    """Workouts since Monday 00:00 local (ISO week)."""
    monday = now.date() - timedelta(days=now.weekday())
    week_start = datetime.combine(monday, time.min, tzinfo=now.tzinfo)
    return sum(1 for start, _ in _starts(workouts, now) if week_start <= start <= now)


def rolling_7d(workouts: list[Workout], now: datetime) -> Rolling:
    """Volume, minutes and calories over the last 7 x 24 h."""
    window_start = now - timedelta(days=7)
    recent = [w for start, w in _starts(workouts, now) if window_start <= start <= now]
    return Rolling(
        volume=sum(w.volume for w in recent),
        minutes=sum(w.duration_s for w in recent) / 60,
        calories=sum(w.calories for w in recent),
    )


@dataclass(frozen=True)
class Day:
    """Totals for one local calendar day."""

    date: str  # ISO date, local
    volume: float
    minutes: float
    calories: int
    workouts: int


def daily(workouts: list[Workout], now: datetime, days: int = 7) -> list[Day]:
    """Per local calendar day totals for the last ``days`` days, oldest first.

    The last entry is today. Unlike a rolling total, each workout is counted
    on the day it started, so a new session never cancels out one that leaves
    the window.
    """
    first = now.date() - timedelta(days=days - 1)
    buckets: dict = {first + timedelta(days=i): [] for i in range(days)}
    for start, w in _starts(workouts, now):
        if start <= now and start.date() in buckets:
            buckets[start.date()].append(w)
    return [
        Day(
            date=d.isoformat(),
            volume=sum(w.volume for w in ws),
            minutes=sum(w.duration_s for w in ws) / 60,
            calories=sum(w.calories for w in ws),
            workouts=len(ws),
        )
        for d, ws in buckets.items()
    ]


def previous_7d(workouts: list[Workout], now: datetime) -> Rolling:
    """Totals over the 7 local days before the ones ``daily`` covers."""
    end = now.date() - timedelta(days=6)
    start = end - timedelta(days=7)
    recent = [w for s, w in _starts(workouts, now) if start <= s.date() < end]
    return Rolling(
        volume=sum(w.volume for w in recent),
        minutes=sum(w.duration_s for w in recent) / 60,
        calories=sum(w.calories for w in recent),
    )


def new_workouts(
    workouts: list[Workout],
    last_seen_id: int | None,
    last_seen_start: datetime | None,
) -> list[Workout]:
    """Workouts newer than the last seen one, oldest first.

    ``workouts`` is newest first. With no last seen id (first run) nothing is
    new. If the last seen workout is still in the list, everything before it
    is new; otherwise fall back to comparing start times. An id <= 0 is the
    empty-window marker (-1; 0 from older versions), never a real workout.
    """
    if last_seen_id is None:
        return []
    ids = [w.training_id for w in workouts]
    if last_seen_id > 0 and last_seen_id in ids:
        fresh = workouts[: ids.index(last_seen_id)]
    elif last_seen_start is not None:
        fresh = [w for w in workouts if w.start is not None and w.start > last_seen_start]
    else:
        fresh = []
    return list(reversed(fresh))
