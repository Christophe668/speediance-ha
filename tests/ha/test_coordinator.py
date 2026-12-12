"""Coordinator, conflict-policy and workout-event tests."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.speediance.api import (
    SpeedianceApiError,
    SpeedianceAuthError,
    SpeedianceSessionTakenError,
)
from custom_components.speediance.const import (
    CONF_APP_TYPE,
    CONF_SCAN_MINUTES,
    DOMAIN,
)
from custom_components.speediance.coordinator import EVENT_WORKOUT_COMPLETED
from custom_components.speediance.models import Workout
from custom_components.speediance.opengym import OpenGymError

PAYLOAD_KEYS = {
    "training_id",
    "title",
    "start",
    "duration_min",
    "volume",
    "calories",
    "unit",
}


def wk(training_id: int, start: datetime) -> Workout:
    return Workout(
        training_id=training_id,
        title=f"W{training_id}",
        kind="free",
        start=start,
        duration_s=1800,
        calories=250,
        volume=1234.5,
        raw_type=1,
    )


def history(*ids: int) -> list[Workout]:
    """Workouts newest first; higher id = more recent."""
    now = dt_util.utcnow()
    return sorted(
        (wk(i, now - timedelta(hours=100 - i)) for i in ids),
        key=lambda w: w.start,
        reverse=True,
    )


async def setup(hass: HomeAssistant, entry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def reload(hass: HomeAssistant, entry) -> None:
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


def conflict_issue(hass: HomeAssistant, entry):
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"session_conflict_{entry.entry_id}"
    )


async def test_setup_populates_coordinators(hass, mock_client, entry):
    mock_client.fetch_workouts.return_value = history(1, 2)
    await setup(hass, entry)
    data = entry.runtime_data.workouts.data
    assert data.latest.training_id == 2
    assert [w.training_id for w in data.workouts] == [2, 1]
    assert data.days_since is not None
    assert data.rolling.calories == 500
    start, end = mock_client.fetch_workouts.call_args.args
    assert (end - start).days == 35
    assert entry.runtime_data.conflicts == 0


async def test_scan_interval_from_options(hass, mock_client, entry):
    await setup(hass, entry)
    assert entry.runtime_data.workouts.update_interval == timedelta(minutes=15)
    assert entry.runtime_data.health.update_interval == timedelta(minutes=60)

    hass.config_entries.async_update_entry(entry, options={CONF_SCAN_MINUTES: 7})
    await reload(hass, entry)
    assert entry.runtime_data.workouts.update_interval == timedelta(minutes=7)


async def test_no_event_on_first_refresh(hass, mock_client, entry):
    events = async_capture_events(hass, EVENT_WORKOUT_COMPLETED)
    mock_client.fetch_workouts.return_value = history(1, 2, 3)
    await setup(hass, entry)
    await entry.runtime_data.workouts.async_refresh()
    await hass.async_block_till_done()
    assert events == []


async def test_one_event_per_new_workout_chronological(hass, mock_client, entry):
    events = async_capture_events(hass, EVENT_WORKOUT_COMPLETED)
    mock_client.fetch_workouts.return_value = history(1, 2)
    await setup(hass, entry)

    mock_client.fetch_workouts.return_value = history(1, 2, 3, 4)
    await entry.runtime_data.workouts.async_refresh()
    await hass.async_block_till_done()

    assert [e.data["training_id"] for e in events] == [3, 4]
    payload = events[0].data
    assert set(payload) == PAYLOAD_KEYS
    assert payload["title"] == "W3"
    assert payload["duration_min"] == 30
    assert payload["volume"] == 1234.5
    assert payload["calories"] == 250
    assert payload["unit"] == "kg"
    assert dt_util.parse_datetime(payload["start"]) is not None

    # Same data again: nothing new.
    await entry.runtime_data.workouts.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 2


async def test_last_seen_persisted_across_reload(hass, mock_client, entry):
    events = async_capture_events(hass, EVENT_WORKOUT_COMPLETED)
    mock_client.fetch_workouts.return_value = history(1, 2)
    await setup(hass, entry)
    mock_client.fetch_workouts.return_value = history(1, 2, 3)
    await entry.runtime_data.workouts.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["training_id"] for e in events] == [3]

    await reload(hass, entry)
    assert [e.data["training_id"] for e in events] == [3]

    # A workout done while HA was down is reported once after restart.
    mock_client.fetch_workouts.return_value = history(1, 2, 3, 4)
    await reload(hass, entry)
    assert [e.data["training_id"] for e in events] == [3, 4]


async def test_health_data(hass, mock_client, entry):
    today = dt_util.now().date()
    mock_client.fetch_training_load.return_value = [
        {"dateStr": (today - timedelta(days=1)).isoformat(), "trainingLoadValue": 1},
        {"dateStr": today.isoformat(), "trainingLoadValue": 3},
    ]
    mock_client.fetch_physical_condition.return_value = {"score": 80}
    mock_client.fetch_muscle_fatigue.return_value = [{"part": "chest"}]
    mock_client.fetch_strength_score.return_value = {"total": 500}
    await setup(hass, entry)

    data = entry.runtime_data.health.data
    assert data.training_load == {"dateStr": today.isoformat(), "trainingLoadValue": 3}
    assert data.condition == {"score": 80}
    assert data.muscle_fatigue == [{"part": "chest"}]
    assert data.strength == {"total": 500}
    start, end = mock_client.fetch_training_load.call_args.args
    assert end == today
    assert (end - start).days == 6
    assert mock_client.fetch_physical_condition.call_args.args == (today,)


async def test_health_partial_failure(hass, mock_client, entry):
    mock_client.fetch_physical_condition.return_value = {"score": 80}
    mock_client.fetch_muscle_fatigue.return_value = [{"part": "chest"}]
    mock_client.fetch_strength_score.side_effect = SpeedianceApiError(5, "boom")
    await setup(hass, entry)

    health = entry.runtime_data.health
    assert health.last_update_success is True
    assert health.data.strength is None
    assert health.data.condition == {"score": 80}
    assert health.data.muscle_fatigue == [{"part": "chest"}]


@pytest.mark.parametrize("coordinator_name", ["workouts", "health"])
async def test_auth_error_starts_reauth(hass, mock_client, entry, coordinator_name):
    await setup(hass, entry)
    mock_client.fetch_workouts.side_effect = SpeedianceAuthError("bad")
    mock_client.fetch_strength_score.side_effect = SpeedianceAuthError("bad")
    coordinator = getattr(entry.runtime_data, coordinator_name)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert coordinator.last_update_success is False
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_other_error_is_update_failed(hass, mock_client, entry):
    await setup(hass, entry)
    mock_client.fetch_workouts.side_effect = SpeedianceApiError(5, "boom")
    coordinator = entry.runtime_data.workouts
    await coordinator.async_refresh()
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert entry.runtime_data.conflicts == 0


async def _three_conflicts(hass, mock_client, entry):
    taken = SpeedianceSessionTakenError("taken")
    mock_client.fetch_workouts.side_effect = taken
    mock_client.fetch_strength_score.side_effect = taken
    workouts = entry.runtime_data.workouts
    health = entry.runtime_data.health
    for coordinator, expected in ((workouts, 1), (health, 2), (workouts, 3)):
        assert conflict_issue(hass, entry) is None
        await coordinator.async_refresh()
        assert isinstance(coordinator.last_exception, UpdateFailed)
        assert entry.runtime_data.conflicts == expected


async def test_session_taken_three_times_creates_repair_issue(
    hass, mock_client, entry
):
    await setup(hass, entry)
    await _three_conflicts(hass, mock_client, entry)

    issue = conflict_issue(hass, entry)
    assert issue is not None
    assert issue.is_fixable is False
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == "session_conflict"

    # 4th refresh: client is not called at all.
    calls = (
        mock_client.fetch_workouts.await_count,
        mock_client.fetch_strength_score.await_count,
        mock_client.fetch_training_load.await_count,
    )
    for coordinator in (entry.runtime_data.workouts, entry.runtime_data.health):
        await coordinator.async_refresh()
        assert isinstance(coordinator.last_exception, UpdateFailed)
    assert (
        mock_client.fetch_workouts.await_count,
        mock_client.fetch_strength_score.await_count,
        mock_client.fetch_training_load.await_count,
    ) == calls

    # Changing the slot in the options reloads the entry: issue cleared,
    # counter reset, polling resumes.
    mock_client.fetch_workouts.side_effect = None
    mock_client.fetch_strength_score.side_effect = None
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_MINUTES: 15, CONF_APP_TYPE: "BIKE"}
    )
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert conflict_issue(hass, entry) is None
    assert entry.runtime_data.conflicts == 0
    assert mock_client.fetch_workouts.await_count > calls[0]


async def test_session_conflict_cleared_by_reload(hass, mock_client, entry):
    await setup(hass, entry)
    await _three_conflicts(hass, mock_client, entry)
    assert conflict_issue(hass, entry) is not None

    mock_client.fetch_workouts.side_effect = None
    mock_client.fetch_strength_score.side_effect = None
    await reload(hass, entry)
    assert conflict_issue(hass, entry) is None
    assert entry.runtime_data.conflicts == 0


async def test_success_resets_conflict_counter(hass, mock_client, entry):
    await setup(hass, entry)
    workouts = entry.runtime_data.workouts
    mock_client.fetch_workouts.side_effect = SpeedianceSessionTakenError("taken")
    await workouts.async_refresh()
    await workouts.async_refresh()
    assert entry.runtime_data.conflicts == 2

    mock_client.fetch_workouts.side_effect = None
    await workouts.async_refresh()
    assert workouts.last_update_success is True
    assert entry.runtime_data.conflicts == 0

    mock_client.fetch_workouts.side_effect = SpeedianceSessionTakenError("taken")
    await workouts.async_refresh()
    await workouts.async_refresh()
    assert entry.runtime_data.conflicts == 2
    assert conflict_issue(hass, entry) is None


async def test_session_taken_on_first_refresh_still_loads(hass, mock_client, entry):
    taken = SpeedianceSessionTakenError("taken")
    mock_client.fetch_workouts.side_effect = taken
    mock_client.fetch_strength_score.side_effect = taken
    await setup(hass, entry)
    assert entry.runtime_data.conflicts == 1
    assert entry.runtime_data.workouts.data is None
    assert entry.runtime_data.health.data is None
    assert mock_client.login.await_count == 1

    await entry.runtime_data.health.async_refresh()
    await entry.runtime_data.workouts.async_refresh()
    assert entry.runtime_data.conflicts == 3
    assert conflict_issue(hass, entry) is not None

    calls = (
        mock_client.fetch_workouts.await_count,
        mock_client.fetch_training_load.await_count,
    )
    await entry.runtime_data.workouts.async_refresh()
    await entry.runtime_data.health.async_refresh()
    assert (
        mock_client.fetch_workouts.await_count,
        mock_client.fetch_training_load.await_count,
    ) == calls


async def test_other_first_refresh_error_retries_setup(hass, mock_client, entry):
    mock_client.fetch_workouts.side_effect = SpeedianceApiError(5, "boom")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_empty_first_run_then_new_workout_fires(hass, mock_client, entry):
    events = async_capture_events(hass, EVENT_WORKOUT_COMPLETED)
    await setup(hass, entry)
    await entry.runtime_data.workouts.async_refresh()

    # Survives a restart too.
    await reload(hass, entry)
    mock_client.fetch_workouts.return_value = history(1)
    await entry.runtime_data.workouts.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["training_id"] for e in events] == [1]


async def test_issue_deleted_on_unload(hass, mock_client, entry):
    await setup(hass, entry)
    await _three_conflicts(hass, mock_client, entry)
    assert conflict_issue(hass, entry) is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert conflict_issue(hass, entry) is None


async def test_health_all_failed_is_update_failed(hass, mock_client, entry):
    await setup(hass, entry)
    health = entry.runtime_data.health
    entry.runtime_data.conflicts = 2
    err = SpeedianceApiError(5, "boom")
    for name in (
        "fetch_training_load",
        "fetch_physical_condition",
        "fetch_muscle_fatigue",
        "fetch_strength_score",
    ):
        getattr(mock_client, name).side_effect = err
    await health.async_refresh()
    assert isinstance(health.last_exception, UpdateFailed)
    assert health.last_update_success is False
    assert entry.runtime_data.conflicts == 2


async def test_all_health_failed_at_setup_still_loads(hass, mock_client, entry):
    mock_client.fetch_workouts.return_value = history(1, 2)
    err = SpeedianceApiError(5, "boom")
    for name in (
        "fetch_training_load",
        "fetch_physical_condition",
        "fetch_muscle_fatigue",
        "fetch_strength_score",
    ):
        getattr(mock_client, name).side_effect = err
    await setup(hass, entry)
    assert entry.runtime_data.health.data is None
    assert mock_client.login.await_count == 1
    reg = er.async_get(hass)
    last = hass.states.get(reg.async_get_entity_id("sensor", DOMAIN, "123_last_workout"))
    assert last.state == "W2"
    cond = hass.states.get(
        reg.async_get_entity_id("sensor", DOMAIN, "123_physical_condition")
    )
    assert cond.state == "unavailable"


async def test_null_training_id_with_id_still_fires_event(hass, mock_client, entry):
    events = async_capture_events(hass, EVENT_WORKOUT_COMPLETED)
    mock_client.fetch_workouts.return_value = history(1)
    await setup(hass, entry)
    mock_client.fetch_workouts.return_value = history(1, 2)
    await entry.runtime_data.workouts.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["training_id"] for e in events] == [2]


async def test_empty_window_marker_does_not_swallow_workout_id_zero_like(
    hass, mock_client, entry
):
    """Marker is -1 now; a stored legacy marker of 0 still falls back to start."""
    events = async_capture_events(hass, EVENT_WORKOUT_COMPLETED)
    await setup(hass, entry)
    assert entry.runtime_data.workouts._last_id == -1
    # Legacy marker from older runs.
    await entry.runtime_data.workouts._save(
        0, dt_util.utcnow() - timedelta(days=35)
    )
    mock_client.fetch_workouts.return_value = history(1)
    await entry.runtime_data.workouts.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["training_id"] for e in events] == [1]


async def test_remove_entry_deletes_store(hass, mock_client, entry):
    await setup(hass, entry)
    await entry.runtime_data.workouts._save(5, None)
    store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
    assert await store.async_load() is not None
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}").async_load() is None


OPENGYM = {"opengym_url": "http://gym.local:8090", "opengym_token": "ogt_x"}


async def test_new_workouts_are_exported_to_opengym(hass, mock_client, entry):
    hass.config_entries.async_update_entry(entry, options=OPENGYM)
    mock_client.fetch_workouts.return_value = history(1, 2)
    await setup(hass, entry)
    with patch(
        "custom_components.speediance.coordinator.async_export_workout",
        side_effect=[OpenGymError("down"), {"exported": True}],
    ) as export:
        mock_client.fetch_workouts.return_value = history(1, 2, 3, 4)
        await entry.runtime_data.workouts.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
    # One failure does not stop the next workout, nor the poll.
    assert [c.args[2].training_id for c in export.await_args_list] == [3, 4]
    assert entry.runtime_data.workouts.last_update_success


async def test_no_export_without_opengym_options(hass, mock_client, entry):
    mock_client.fetch_workouts.return_value = history(1)
    await setup(hass, entry)
    with patch(
        "custom_components.speediance.coordinator.async_export_workout"
    ) as export:
        mock_client.fetch_workouts.return_value = history(1, 2)
        await entry.runtime_data.workouts.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)
    export.assert_not_called()
