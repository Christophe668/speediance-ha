"""Service tests."""

from __future__ import annotations

from datetime import datetime, timezone

from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant.util import dt as dt_util
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.speediance.api import (
    SpeedianceApiError,
    SpeedianceAuthError,
    SpeedianceError,
    SpeedianceSessionTakenError,
)
from custom_components.speediance.coordinator import conflict_issue_id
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


@pytest.fixture(autouse=True)
def _no_delay():
    with patch("custom_components.speediance.services.DETAIL_DELAY", 0):
        yield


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


def _many(n):
    return [
        Workout(
            training_id=i,
            title="W",
            kind="free",
            start=datetime(2026, 12, 1, tzinfo=timezone.utc),
            duration_s=1,
            calories=1,
            volume=1.0,
            raw_type=1,
        )
        for i in range(n)
    ]


async def test_details_capped_and_truncated(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    mock_client.fetch_workouts.return_value = _many(12)
    mock_client.fetch_workout_detail.reset_mock()
    resp = await _call(hass, "get_workouts", {"details": True})
    assert mock_client.fetch_workout_detail.await_count == 10
    assert resp["details_truncated"] is True
    assert resp["workouts"][9]["detail"] is not None
    assert resp["workouts"][10]["detail"] is None


async def test_details_not_truncated_within_cap(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    mock_client.fetch_workouts.return_value = _many(10)
    resp = await _call(hass, "get_workouts", {"details": True})
    assert resp["details_truncated"] is False


async def test_detail_calls_are_spaced(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    mock_client.fetch_workouts.return_value = _many(3)
    with patch("custom_components.speediance.services.asyncio.sleep") as sleep:
        await _call(hass, "get_workouts", {"details": True})
    assert sleep.await_count == 2


async def test_session_taken_feeds_conflict_policy(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    mock_client.fetch_workouts.side_effect = SpeedianceSessionTakenError("taken")
    for _ in range(3):
        with pytest.raises(HomeAssistantError):
            await _call(hass, "get_workouts")
    assert entry.runtime_data.conflicts == 3
    assert ir.async_get(hass).async_get_issue(
        DOMAIN, conflict_issue_id(entry.entry_id)
    )


async def test_multiple_entries_ambiguous(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    other = MockConfigEntry(
        domain=DOMAIN, unique_id="456", data=dict(entry.data), title="b"
    )
    other.add_to_hass(hass)
    await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError):
        await _call(hass, "get_workouts")


OPENGYM = {"opengym_url": "http://gym.local:8090", "opengym_token": "ogt_x"}
SETS_DETAIL = {
    "kind": "program",
    "detail": [
        {
            "actionLibraryName": "Squat",
            "trainingPartId2": 15,
            "finishedReps": [{"finishedCount": 5, "capacity": 500, "time": 5}],
        }
    ],
}


async def _setup_opengym(hass, entry, mock_client, detail=SETS_DETAIL):
    hass.config_entries.async_update_entry(entry, options=OPENGYM)
    await _setup(hass, entry, mock_client)
    mock_client.fetch_workout_detail.return_value = detail


async def test_export_to_opengym_sends_latest_workout(hass, mock_client, entry):
    await _setup_opengym(hass, entry, mock_client)
    with patch(
        "custom_components.speediance.opengym.log_workout",
        return_value={"logged": True, "workout_id": "mw1"},
    ) as log:
        resp = await _call(hass, "export_to_opengym", {"dry_run": True})
    assert resp == {
        "training_id": 7,
        "exported": True,
        "result": {"logged": True, "workout_id": "mw1"},
    }
    _, url, token, args = log.await_args.args
    assert (url, token) == ("http://gym.local:8090", "ogt_x")
    assert log.await_args.kwargs == {"dry_run": True}
    assert args["exercises"][0]["sets"] == [{"reps": 5, "weight": 100.0}]


async def test_export_to_opengym_requires_configuration(hass, mock_client, entry):
    await _setup(hass, entry, mock_client)
    with pytest.raises(ServiceValidationError) as exc:
        await _call(hass, "export_to_opengym")
    assert exc.value.translation_key == "opengym_not_configured"


async def test_export_to_opengym_unknown_training(hass, mock_client, entry):
    await _setup_opengym(hass, entry, mock_client)
    with pytest.raises(ServiceValidationError) as exc:
        await _call(hass, "export_to_opengym", {"training_id": 99})
    assert exc.value.translation_key == "workout_not_found"


async def test_export_to_opengym_without_sets_is_not_sent(hass, mock_client, entry):
    await _setup_opengym(hass, entry, mock_client, detail={"kind": "course", "detail": {}})
    with patch("custom_components.speediance.opengym.log_workout") as log:
        resp = await _call(hass, "export_to_opengym")
    assert resp == {"training_id": 7, "exported": False, "reason": "no_sets"}
    log.assert_not_called()


async def test_export_to_opengym_problems_fail(hass, mock_client, entry):
    await _setup_opengym(hass, entry, mock_client)
    with (
        patch(
            "custom_components.speediance.opengym.log_workout",
            return_value={"logged": False, "problems": [{"field": "start"}]},
        ),
        pytest.raises(HomeAssistantError) as exc,
    ):
        await _call(hass, "export_to_opengym")
    assert exc.value.translation_key == "opengym_failed"
