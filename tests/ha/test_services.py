"""Service tests."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
import voluptuous as vol
from homeassistant.util import dt as dt_util
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.speediance.api import (
    SpeedianceApiError,
    SpeedianceAuthError,
    SpeedianceError,
)
from custom_components.speediance.const import DOMAIN
from custom_components.speediance.models import Workout

WORKOUT = Workout(
    training_id=7,
    title="Push",
    kind="program",
    start=datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc),
    duration_s=3000,
    calories=200,
    volume=1500.0,
    raw_type=5,
)
DETAIL = {
    "kind": "program",
    "info": {"id": 7, "name": "Push", "username": "Me", "avatar": "http://x"},
    "detail": [
        {"actionLibraryName": "Squat", "finishedReps": list(range(1, 13)), "short": [1, 2]}
    ],
}


async def _setup(hass, entry, mock_client):
    mock_client.fetch_workouts.return_value = [WORKOUT]
    mock_client.fetch_workout_detail.return_value = DETAIL
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _call(hass, service, data=None):
    return await hass.services.async_call(
        DOMAIN, service, data or {}, blocking=True, return_response=True
    )


async def test_get_workouts_response(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    resp = await _call(hass, "get_workouts", {"days": 30})
    assert resp["unit"] == "kg"
    assert len(resp["workouts"]) == 1
    assert resp["workouts"][0]["training_id"] == 7
    assert resp["workouts"][0]["start"] == dt_util.as_local(WORKOUT.start).isoformat()
    assert "detail" not in resp["workouts"][0]
    start, end = mock_client.fetch_workouts.await_args.args
    assert (end - start).days == 30


@pytest.mark.parametrize("days", [0, 91])
async def test_get_workouts_days_out_of_range_rejected(hass, mock_client, entry, days):
    await _setup(hass, entry, mock_client)
    with pytest.raises(vol.Invalid):
        await _call(hass, "get_workouts", {"days": days})


async def test_details_are_compacted(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    resp = await _call(hass, "get_workouts", {"details": True})
    detail = resp["workouts"][0]["detail"]
    assert "username" not in detail["info"]
    assert "avatar" not in detail["info"]
    reps = detail["detail"][0]["finishedReps"]
    assert reps == {"n": 12, "min": 1, "max": 12, "avg": 6.5}
    assert detail["detail"][0]["short"] == [1, 2]
    mock_client.fetch_workout_detail.assert_awaited_with(7, 5)


async def test_get_workout(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    resp = await _call(hass, "get_workout", {"training_id": 7})
    assert resp["workout"]["title"] == "Push"
    assert resp["detail"]["kind"] == "program"
    mock_client.fetch_workout_detail.assert_awaited_with(7, 5)


async def test_get_workout_falls_back_to_raw_type_zero(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    await _call(hass, "get_workout", {"training_id": 99})
    mock_client.fetch_workout_detail.assert_awaited_with(99, 0)


async def test_get_workout_unknown_id_raises_service_validation_error(
    hass, mock_client, entry
):
    await _setup(hass, entry, mock_client)
    mock_client.fetch_workout_detail.side_effect = SpeedianceApiError(-1, "none")
    with pytest.raises(ServiceValidationError):
        await _call(hass, "get_workout", {"training_id": 1})


@pytest.mark.parametrize("exc", [SpeedianceAuthError("x"), SpeedianceError("x")])
async def test_api_errors_map_to_home_assistant_error(hass, mock_client, entry, exc):
    await _setup(hass, entry, mock_client)
    mock_client.fetch_workouts.side_effect = exc
    with pytest.raises(HomeAssistantError):
        await _call(hass, "get_workouts")


async def test_paused_on_session_conflict(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    entry.runtime_data.conflicts = 3
    mock_client.fetch_workouts.reset_mock()
    with pytest.raises(HomeAssistantError):
        await _call(hass, "get_workouts")
    mock_client.fetch_workouts.assert_not_awaited()


async def test_no_loaded_entry_rejected(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await _call(hass, "get_workouts")


async def test_unknown_config_entry_id_rejected(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    with pytest.raises(ServiceValidationError):
        await _call(hass, "get_workouts", {"config_entry_id": "nope"})
    resp = await _call(hass, "get_workouts", {"config_entry_id": entry.entry_id})
    assert resp["unit"] == "kg"
