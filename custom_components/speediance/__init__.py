"""The Speediance integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from .api import SpeedianceAuthError, SpeedianceClient, SpeedianceError
from .const import CONF_APP_TYPE, CONF_REGION, DEFAULT_APP_TYPE, DOMAIN, REGION_AUTO
from .coordinator import (
    STORE_VERSION,
    HealthCoordinator,
    WorkoutsCoordinator,
    delete_conflict_issue,
)
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class SpeedianceRuntimeData:
    """Runtime data stored on the config entry."""

    client: SpeedianceClient
    workouts: WorkoutsCoordinator
    health: HealthCoordinator
    conflicts: int = 0


type SpeedianceConfigEntry = ConfigEntry[SpeedianceRuntimeData]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's services once."""
    async_register_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SpeedianceConfigEntry) -> bool:
    """Set up Speediance from a config entry."""
    client = SpeedianceClient(
        async_get_clientsession(hass),
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
        region=entry.data.get(CONF_REGION, REGION_AUTO),
        app_type=entry.options.get(CONF_APP_TYPE, DEFAULT_APP_TYPE),
        timezone=hass.config.time_zone,
    )
    try:
        await client.login()
    except SpeedianceAuthError as err:
        raise ConfigEntryAuthFailed("Invalid Speediance credentials") from err
    except SpeedianceError as err:
        raise ConfigEntryNotReady(f"Cannot reach Speediance: {err}") from err

    # A (re)load is the user's way out of a session conflict: start clean.
    delete_conflict_issue(hass, entry.entry_id)
    runtime = SpeedianceRuntimeData(
        client=client,
        workouts=WorkoutsCoordinator(hass, entry),
        health=HealthCoordinator(hass, entry),
    )
    entry.runtime_data = runtime
    try:
        await runtime.workouts.async_config_entry_first_refresh()
    except ConfigEntryNotReady:
        # Retrying setup would reset the conflict counter and log in again
        # forever. Load anyway so the per-refresh conflict policy can
        # escalate to a repair issue; coordinator data stays None.
        if runtime.conflicts == 0:
            raise
    else:
        # Only workouts may block setup. Health is best-effort: if every
        # metric fails the sensors stay unavailable and the next hourly
        # refresh retries. Auth failures still propagate.
        try:
            await runtime.health.async_config_entry_first_refresh()
        except ConfigEntryNotReady:
            _LOGGER.debug("Health data unavailable at setup; continuing")
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Keep polling (and firing speediance_workout_completed) even when every
    # entity is disabled: a listener keeps the coordinator's refresh scheduled.
    entry.async_on_unload(runtime.workouts.async_add_listener(lambda: None))
    return True


async def async_remove_entry(hass: HomeAssistant, entry: SpeedianceConfigEntry) -> None:
    """Delete the persisted last-seen workout when the entry is removed."""
    await Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()


async def async_unload_entry(hass: HomeAssistant, entry: SpeedianceConfigEntry) -> bool:
    """Unload a config entry."""
    delete_conflict_issue(hass, entry.entry_id)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
