"""Services for Speediance: read-only queries and the openGym export."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .api import SpeedianceApiError, SpeedianceError, SpeedianceSessionTakenError
from .const import CONF_UNIT, DEFAULT_UNIT, DOMAIN
from .coordinator import MAX_CONFLICTS, record_conflict
from .models import Workout
from .opengym import OpenGymError, async_export_workout, is_configured

if TYPE_CHECKING:
    from . import SpeedianceConfigEntry

SERVICE_GET_WORKOUTS = "get_workouts"
SERVICE_GET_WORKOUT = "get_workout"
SERVICE_EXPORT_TO_OPENGYM = "export_to_opengym"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_DAYS = "days"
ATTR_DETAILS = "details"
ATTR_TRAINING_ID = "training_id"
ATTR_DRY_RUN = "dry_run"

DEFAULT_DAYS = 14
MAX_DAYS = 90
COMPACT_THRESHOLD = 8
MAX_DETAILS = 10
DETAIL_DELAY = 0.5
PRIVATE_INFO_KEYS = ("username", "avatar")

GET_WORKOUTS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_DAYS, default=DEFAULT_DAYS): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=MAX_DAYS)
        ),
        vol.Optional(ATTR_DETAILS, default=False): cv.boolean,
    }
)
GET_WORKOUT_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_TRAINING_ID): vol.All(vol.Coerce(int), vol.Range(min=0)),
    }
)
EXPORT_TO_OPENGYM_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_TRAINING_ID): vol.All(vol.Coerce(int), vol.Range(min=0)),
        vol.Optional(ATTR_DRY_RUN, default=False): cv.boolean,
    }
)


def compact(value: Any) -> Any:
    """Replace long numeric lists by {n, min, max, avg}, recursively."""
    if isinstance(value, dict):
        return {key: compact(item) for key, item in value.items()}
    if isinstance(value, list):
        numbers = [
            item
            for item in value
            if isinstance(item, (int, float)) and not isinstance(item, bool)
        ]
        if len(value) > COMPACT_THRESHOLD and len(numbers) == len(value):
            return {
                "n": len(numbers),
                "min": min(numbers),
                "max": max(numbers),
                "avg": round(sum(numbers) / len(numbers), 2),
            }
        return [compact(item) for item in value]
    return value


def _workout_dict(workout: Workout) -> dict[str, Any]:
    data = workout.as_dict()
    data["start"] = (
        dt_util.as_local(workout.start).isoformat() if workout.start else None
    )
    return data


def _clean_detail(detail: dict[str, Any]) -> dict[str, Any]:
    info = detail.get("info")
    if isinstance(info, dict):
        detail = {
            **detail,
            "info": {k: v for k, v in info.items() if k not in PRIVATE_INFO_KEYS},
        }
    return compact(detail)


def _resolve_entry(hass: HomeAssistant, entry_id: str | None) -> SpeedianceConfigEntry:
    loaded = hass.config_entries.async_loaded_entries(DOMAIN)
    if entry_id is not None:
        for entry in loaded:
            if entry.entry_id == entry_id:
                return entry
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_loaded",
            translation_placeholders={"entry_id": entry_id},
        )
    if len(loaded) == 1:
        return loaded[0]
    raise ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="no_entry" if not loaded else "ambiguous_entry",
    )


def _check_not_paused(entry: SpeedianceConfigEntry) -> None:
    if entry.runtime_data.conflicts >= MAX_CONFLICTS:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="paused_conflict"
        )


def _request_failed(
    hass: HomeAssistant, entry: SpeedianceConfigEntry, err: SpeedianceError
) -> HomeAssistantError:
    if isinstance(err, SpeedianceSessionTakenError):
        record_conflict(hass, entry)
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="request_failed",
        translation_placeholders={"error": str(err)},
    )


async def _fetch_detail(
    entry: SpeedianceConfigEntry, training_id: int, raw_type: int
) -> dict[str, Any]:
    return _clean_detail(
        await entry.runtime_data.client.fetch_workout_detail(training_id, raw_type)
    )


async def _async_get_workouts(call: ServiceCall) -> ServiceResponse:
    entry = _resolve_entry(call.hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    _check_not_paused(entry)
    today = dt_util.now().date()
    want_details = call.data[ATTR_DETAILS]
    fetched = 0
    try:
        workouts = await entry.runtime_data.client.fetch_workouts(
            today - timedelta(days=call.data[ATTR_DAYS]), today
        )
        items = []
        for workout in workouts:
            item = _workout_dict(workout)
            if want_details:
                item["detail"] = None
                if fetched < MAX_DETAILS:
                    if fetched:
                        await asyncio.sleep(DETAIL_DELAY)
                    fetched += 1
                    try:
                        item["detail"] = await _fetch_detail(
                            entry, workout.training_id, workout.raw_type
                        )
                    except SpeedianceApiError:
                        pass
            items.append(item)
    except SpeedianceError as err:
        raise _request_failed(call.hass, entry, err) from err
    response: dict[str, Any] = {
        "unit": entry.data.get(CONF_UNIT, DEFAULT_UNIT),
        "workouts": items,
    }
    if want_details:
        response["details_truncated"] = len(workouts) > MAX_DETAILS
    return response


async def _async_get_workout(call: ServiceCall) -> ServiceResponse:
    entry = _resolve_entry(call.hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    _check_not_paused(entry)
    training_id: int = call.data[ATTR_TRAINING_ID]
    data = entry.runtime_data.workouts.data
    known = next(
        (w for w in data.workouts if w.training_id == training_id) if data else (),
        None,
    )
    try:
        detail = await _fetch_detail(entry, training_id, known.raw_type if known else 0)
    except SpeedianceApiError as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="workout_not_found",
            translation_placeholders={"training_id": str(training_id)},
        ) from err
    except SpeedianceError as err:
        raise _request_failed(call.hass, entry, err) from err
    return {
        "unit": entry.data.get(CONF_UNIT, DEFAULT_UNIT),
        "workout": _workout_dict(known) if known else {"training_id": training_id},
        "detail": detail,
    }


async def _async_export_to_opengym(call: ServiceCall) -> ServiceResponse:
    entry = _resolve_entry(call.hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
    if not is_configured(entry):
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="opengym_not_configured"
        )
    _check_not_paused(entry)
    data = entry.runtime_data.workouts.data
    workouts = data.workouts if data else []
    training_id = call.data.get(ATTR_TRAINING_ID)
    if training_id is None:
        workout = workouts[0] if workouts else None
        if workout is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_workout"
            )
    else:
        workout = next((w for w in workouts if w.training_id == training_id), None)
        if workout is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="workout_not_found",
                translation_placeholders={"training_id": str(training_id)},
            )
    try:
        return await async_export_workout(
            call.hass, entry, workout, dry_run=call.data[ATTR_DRY_RUN]
        )
    except OpenGymError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="opengym_failed",
            translation_placeholders={"error": str(err)},
        ) from err
    except SpeedianceError as err:
        raise _request_failed(call.hass, entry, err) from err


def async_register_services(hass: HomeAssistant) -> None:
    """Register the services (once, from async_setup)."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_WORKOUTS,
        _async_get_workouts,
        schema=GET_WORKOUTS_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_WORKOUT,
        _async_get_workout,
        schema=GET_WORKOUT_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_EXPORT_TO_OPENGYM,
        _async_export_to_opengym,
        schema=EXPORT_TO_OPENGYM_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
