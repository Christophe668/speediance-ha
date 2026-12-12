"""Diagnostics for Speediance."""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import SpeedianceConfigEntry
from .const import CONF_APP_TYPE, DEFAULT_APP_TYPE
from .coordinator import SpeedianceCoordinator

TO_REDACT = {
    "email",
    "password",
    "token",
    "opengym_token",
    "opengym_url",
    "app_user_id",
    "user_id",
    "unique_id",
    "username",
    "avatar",
}


def _coordinator_info(coordinator: SpeedianceCoordinator) -> dict[str, Any]:
    return {
        "last_update_success": coordinator.last_update_success,
        "last_update_success_time": (
            coordinator.last_update_success_time.isoformat()
            if getattr(coordinator, "last_update_success_time", None)
            else None
        ),
        "update_interval": str(coordinator.update_interval),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SpeedianceConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    runtime = entry.runtime_data
    workouts = runtime.workouts.data
    health = runtime.health.data
    return {
        "entry": async_redact_data(
            {
                "title": "redacted",
                "data": dict(entry.data),
                "options": dict(entry.options),
                "unique_id": entry.unique_id,
            },
            TO_REDACT,
        ),
        "runtime": {
            "region": runtime.client.region,
            "app_type": entry.options.get(CONF_APP_TYPE, DEFAULT_APP_TYPE),
            "conflicts": runtime.conflicts,
            "workouts": {
                **_coordinator_info(runtime.workouts),
                "count": len(workouts.workouts) if workouts else None,
            },
            "health": {
                **_coordinator_info(runtime.health),
                "missing_fields": (
                    [f.name for f in fields(health) if getattr(health, f.name) is None]
                    if health
                    else None
                ),
            },
        },
        "latest_workout": (
            async_redact_data(workouts.latest.as_dict(), TO_REDACT)
            if workouts and workouts.latest
            else None
        ),
    }
