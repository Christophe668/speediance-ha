"""Tests for pure statistics helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.speediance.models import Workout
from custom_components.speediance.stats import (
    Rolling,
    daily,
    days_since_last,
    new_workouts,
    previous_7d,
    rolling_7d,
    workouts_this_week,
)

BRUSSELS = ZoneInfo("Europe/Brussels")


def wk(
    training_id: int,
    start: datetime | None,
    *,
    duration_s: int = 600,
    calories: int = 50,
    volume: float = 100.0,
) -> Workout:
    return Workout(
        training_id=training_id,
        title=f"W{training_id}",
        kind="free",
        start=start.astimezone(UTC) if start else None,
        duration_s=duration_s,
        calories=calories,
        volume=volume,
        raw_type=1,
    )


def local(*args: int) -> datetime:
    return datetime(*args, tzinfo=BRUSSELS)


def test_sunday_late_workout_counts_in_its_week():
    # Sunday 23:30 Brussels = 22:30 UTC, still Sunday in both zones; but the
    # ISO week must be computed in local time, Monday 00:00.
    workouts = [wk(1, local(2026, 12, 6, 23, 30))]
    assert workouts_this_week(workouts, local(2026, 12, 7, 8, 0)) == 0
    assert workouts_this_week(workouts, local(2026, 12, 6, 23, 59)) == 1


def test_week_boundary_uses_local_not_utc():
    # Monday 00:30 Brussels = Sunday 23:30 UTC: belongs to the new local week.
    workouts = [wk(1, local(2026, 12, 7, 0, 30))]
    assert workouts_this_week(workouts, local(2026, 12, 7, 8, 0)) == 1


def test_days_since_uses_local_dates():
    workouts = [wk(1, local(2026, 12, 7, 23, 50))]
    assert days_since_last(workouts, local(2026, 12, 8, 0, 10)) == 1


def test_days_since_none_without_workouts():
    assert days_since_last([], local(2026, 12, 8, 12, 0)) is None
    assert days_since_last([wk(1, None)], local(2026, 12, 8, 12, 0)) is None


def test_days_since_same_day_is_zero():
    workouts = [wk(2, local(2026, 12, 8, 9, 0)), wk(1, local(2026, 12, 1, 9, 0))]
    assert days_since_last(workouts, local(2026, 12, 8, 20, 0)) == 0


def test_rolling_7d_excludes_8_days_ago():
    now = local(2026, 12, 8, 12, 0)
    workouts = [
        wk(3, now - timedelta(days=1), duration_s=1800, calories=200, volume=1000.5),
        wk(2, now - timedelta(days=6), duration_s=900, calories=100, volume=500.0),
        wk(1, now - timedelta(days=8), duration_s=3600, calories=999, volume=9999.0),
        wk(0, None, duration_s=3600, calories=999, volume=9999.0),
    ]
    assert rolling_7d(workouts, now) == Rolling(volume=1500.5, minutes=45.0, calories=300)


def test_rolling_7d_empty():
    assert rolling_7d([], local(2026, 12, 8, 12, 0)) == Rolling(0.0, 0.0, 0)


def test_new_workouts_after_restart():
    base = local(2026, 12, 8, 8, 0)
    workouts = [wk(i, base - timedelta(days=7 - i)) for i in (7, 6, 5, 4)]
    result = new_workouts(workouts, 5, workouts[2].start)
    assert [w.training_id for w in result] == [6, 7]


def test_new_workouts_first_run_is_empty():
    workouts = [wk(1, local(2026, 12, 8, 8, 0))]
    assert new_workouts(workouts, None, None) == []


def test_new_workouts_last_seen_outside_window_uses_start():
    base = local(2026, 12, 8, 8, 0)
    workouts = [wk(9, base), wk(8, base - timedelta(days=1))]
    result = new_workouts(workouts, 3, base - timedelta(days=1, hours=1))
    assert [w.training_id for w in result] == [8, 9]


def test_new_workouts_nothing_new():
    base = local(2026, 12, 8, 8, 0)
    workouts = [wk(9, base), wk(8, base - timedelta(days=1))]
    assert new_workouts(workouts, 9, workouts[0].start) == []


def test_new_workouts_marker_minus_one_uses_start_fallback():
    base = local(2026, 12, 8, 8, 0)
    workouts = [wk(9, base), wk(8, base - timedelta(days=1))]
    result = new_workouts(workouts, -1, base - timedelta(days=30))
    assert [w.training_id for w in result] == [8, 9]


def test_new_workouts_legacy_marker_zero_uses_start_fallback():
    base = local(2026, 12, 8, 8, 0)
    workouts = [wk(9, base)]
    assert [w.training_id for w in new_workouts(workouts, 0, base - timedelta(days=30))] == [9]


def test_daily_buckets_by_local_day_today_last():
    now = local(2026, 12, 21, 18, 0)
    workouts = [
        wk(5, local(2026, 12, 21, 10, 40), duration_s=1200, volume=630.0),
        wk(4, local(2026, 12, 21, 0, 10), duration_s=600, volume=100.0),
        wk(3, local(2026, 12, 20, 23, 50), duration_s=600, volume=50.0),
        wk(2, local(2026, 12, 15, 9, 0), duration_s=1800, volume=2000.0),
        wk(1, local(2026, 12, 14, 9, 0), duration_s=1800, volume=9999.0),
        wk(0, None),
    ]
    days = daily(workouts, now)
    assert [d.date for d in days] == [f"2026-12-{n}" for n in range(15, 22)]
    assert days[-1].volume == 730.0
    assert days[-1].minutes == 30
    assert days[-1].workouts == 2
    assert days[-2].volume == 50.0
    assert days[0].volume == 2000.0
    assert sum(d.workouts for d in days) == 4


def test_daily_new_session_is_not_cancelled_by_one_leaving_the_window():
    # Regression: the rolling 7-day total went down after a new session,
    # hiding it in any day-over-day diff.
    now = local(2026, 12, 21, 18, 0)
    workouts = [
        wk(2, local(2026, 12, 21, 10, 40), volume=630.0),
        wk(1, local(2026, 12, 14, 11, 0), volume=1300.0),
    ]
    days = daily(workouts, now)
    assert days[-1].volume == 630.0
    assert rolling_7d(workouts, now).volume == 630.0


def test_previous_7d_covers_the_week_before():
    now = local(2026, 12, 21, 18, 0)
    workouts = [
        wk(3, local(2026, 12, 15, 9, 0), volume=1.0),
        wk(2, local(2026, 12, 14, 23, 0), duration_s=1200, volume=10.0),
        wk(1, local(2026, 12, 8, 9, 0), volume=100.0),
        wk(0, local(2026, 12, 7, 9, 0), volume=1000.0),
    ]
    prev = previous_7d(workouts, now)
    assert prev.volume == 110.0
    assert prev.minutes == 30
