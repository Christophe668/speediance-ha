"""Diagnostics tests."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from custom_components.speediance.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.speediance.models import Workout

from .conftest import EMAIL, PASSWORD, USER_ID

TOKEN = "tok-abcdef-SECRET"


async def test_diagnostics_redacts_secrets(hass, mock_client, entry):
    mock_client.token = TOKEN
    mock_client.fetch_workouts.return_value = [
        Workout(
            training_id=77,
            title="Push day",
            kind="free",
            start=datetime(2026, 12, 1, 8, 0, tzinfo=UTC),
            duration_s=3000,
            calories=250,
            volume=1200.0,
            raw_type=1,
        )
    ]
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diag = await async_get_config_entry_diagnostics(hass, entry)
    dump = json.dumps(diag, default=str)

    for secret in (EMAIL, PASSWORD, TOKEN):
        assert secret not in dump
    assert f'"{USER_ID}"' not in dump
    assert "123" not in json.dumps(diag["entry"], default=str)

    runtime = diag["runtime"]
    assert runtime["region"] == "EU"
    assert runtime["app_type"] == "NANO"
    assert runtime["conflicts"] == 0
    assert runtime["workouts"]["last_update_success"] is True
    assert runtime["workouts"]["count"] == 1
    assert runtime["health"]["missing_fields"] == [
        "training_load",
        "condition",
        "strength",
    ]
    assert diag["latest_workout"]["title"] == "Push day"
