"""Data update coordinators for Speediance."""

from __future__ import annotations

import logging
from abc import abstractmethod
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SpeedianceAuthError, SpeedianceError, SpeedianceSessionTakenError
from .const import (
    CONF_SCAN_MINUTES,
    CONF_UNIT,
    DEFAULT_SCAN_MINUTES,
    DEFAULT_UNIT,
    DOMAIN,
)
from .models import Workout
from .stats import (
    Rolling,
    days_since_last,
    new_workouts,
    rolling_7d,
    workouts_this_week,
)

if TYPE_CHECKING:
    from . import SpeedianceConfigEntry

_LOGGER = logging.getLogger(__name__)

EVENT_WORKOUT_COMPLETED = "speediance_workout_completed"
ISSUE_SESSION_CONFLICT = "session_conflict"
MAX_CONFLICTS = 3
WORKOUT_WINDOW_DAYS = 35
TRAINING_LOAD_DAYS = 7
HEALTH_INTERVAL = timedelta(minutes=60)
STORE_VERSION = 1


@dataclass(frozen=True)
class WorkoutsData:
    """Workout history and derived statistics."""

    workouts: list[Workout]
    latest: Workout | None
    days_since: int | None
    week_count: int
    rolling: Rolling


@dataclass(frozen=True)
class HealthData:
    """Health metrics; a field is None when its fetch failed or is empty."""

    training_load: dict | None
    condition: dict | None
    muscle_fatigue: list[dict] | None
    strength: dict | None


def delete_conflict_issue(hass: HomeAssistant) -> None:
    ir.async_delete_issue(hass, DOMAIN, ISSUE_SESSION_CONFLICT)


class SpeedianceCoordinator[T](DataUpdateCoordinator[T]):
    """Shared error mapping and session-conflict policy."""

    config_entry: SpeedianceConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SpeedianceConfigEntry,
        name: str,
        update_interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {name}",
            update_interval=update_interval,
        )

    @abstractmethod
    async def _fetch(self) -> T:
        """Fetch and build the coordinator data."""

    async def _async_update_data(self) -> T:
        runtime = self.config_entry.runtime_data
        if runtime.conflicts >= MAX_CONFLICTS:
            raise UpdateFailed(
                "Speediance session slot is used by another client; "
                "change the device slot in the options, then reload"
            )
        try:
            data = await self._fetch()
        except SpeedianceAuthError as err:
            raise ConfigEntryAuthFailed("Speediance credentials rejected") from err
        except SpeedianceSessionTakenError as err:
            runtime.conflicts += 1
            if runtime.conflicts >= MAX_CONFLICTS:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    ISSUE_SESSION_CONFLICT,
                    is_fixable=False,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key=ISSUE_SESSION_CONFLICT,
                )
            raise UpdateFailed(
                f"Speediance session taken by another client "
                f"({runtime.conflicts}/{MAX_CONFLICTS})"
            ) from err
        except SpeedianceError as err:
            raise UpdateFailed(f"Speediance error: {err}") from err
        runtime.conflicts = 0
        delete_conflict_issue(self.hass)
        return data


class WorkoutsCoordinator(SpeedianceCoordinator[WorkoutsData]):
    """Polls the workout history and fires workout-completed events."""

    def __init__(self, hass: HomeAssistant, entry: SpeedianceConfigEntry) -> None:
        minutes = entry.options.get(CONF_SCAN_MINUTES, DEFAULT_SCAN_MINUTES)
        super().__init__(hass, entry, "workouts", timedelta(minutes=minutes))
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._last_id: int | None = None
        self._last_start: datetime | None = None

    async def _async_setup(self) -> None:
        stored = await self._store.async_load() or {}
        self._last_id = stored.get("last_id")
        last_start = stored.get("last_start")
        self._last_start = dt_util.parse_datetime(last_start) if last_start else None

    async def _fetch(self) -> WorkoutsData:
        now = dt_util.now()
        today = now.date()
        workouts = await self.config_entry.runtime_data.client.fetch_workouts(
            today - timedelta(days=WORKOUT_WINDOW_DAYS), today
        )
        await self._report_new(workouts)
        return WorkoutsData(
            workouts=workouts,
            latest=workouts[0] if workouts else None,
            days_since=days_since_last(workouts, now),
            week_count=workouts_this_week(workouts, now),
            rolling=rolling_7d(workouts, now),
        )

    async def _report_new(self, workouts: list[Workout]) -> None:
        if not workouts:
            return
        if self._last_id is None:
            # First run: remember the newest workout, announce nothing.
            await self._remember(workouts[0])
            return
        fresh = new_workouts(workouts, self._last_id, self._last_start)
        if not fresh:
            return
        unit = self.config_entry.data.get(CONF_UNIT, DEFAULT_UNIT)
        for workout in fresh:
            self.hass.bus.async_fire(
                EVENT_WORKOUT_COMPLETED,
                {
                    "training_id": workout.training_id,
                    "title": workout.title,
                    "start": (
                        dt_util.as_local(workout.start).isoformat()
                        if workout.start
                        else None
                    ),
                    "duration_min": round(workout.duration_s / 60, 1),
                    "volume": workout.volume,
                    "calories": workout.calories,
                    "unit": unit,
                },
            )
        await self._remember(fresh[-1])

    async def _remember(self, workout: Workout) -> None:
        self._last_id = workout.training_id
        self._last_start = workout.start
        await self._store.async_save(
            {
                "last_id": workout.training_id,
                "last_start": workout.start.isoformat() if workout.start else None,
            }
        )


class HealthCoordinator(SpeedianceCoordinator[HealthData]):
    """Polls health metrics hourly; each metric fails independently."""

    def __init__(self, hass: HomeAssistant, entry: SpeedianceConfigEntry) -> None:
        super().__init__(hass, entry, "health", HEALTH_INTERVAL)

    async def _fetch(self) -> HealthData:
        client = self.config_entry.runtime_data.client
        today = dt_util.now().date()
        load_rows = await self._optional(
            "training load",
            client.fetch_training_load(
                today - timedelta(days=TRAINING_LOAD_DAYS - 1), today
            ),
        )
        today_str = today.isoformat()
        training_load = next(
            (
                row
                for row in load_rows or []
                if isinstance(row, dict) and row.get("dateStr") == today_str
            ),
            None,
        )
        return HealthData(
            training_load=training_load,
            condition=await self._optional(
                "physical condition", client.fetch_physical_condition(today)
            ),
            muscle_fatigue=await self._optional(
                "muscle fatigue", client.fetch_muscle_fatigue()
            ),
            strength=await self._optional(
                "strength score", client.fetch_strength_score()
            ),
        )

    async def _optional[R](self, what: str, call: Awaitable[R]) -> R | None:
        """Await one fetch; API errors yield None, auth/session errors propagate."""
        try:
            return await call
        except (SpeedianceAuthError, SpeedianceSessionTakenError):
            raise
        except SpeedianceError as err:
            _LOGGER.debug("Fetching %s failed: %s", what, err)
            return None
