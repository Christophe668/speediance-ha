"""Speediance sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfMass, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import SpeedianceConfigEntry
from .const import CONF_UNIT, DEFAULT_UNIT, MUSCLE_GROUPS, MUSCLE_OTHER, UNIT_LB
from .coordinator import HealthData, WorkoutsData
from .entity import SpeedianceEntity

PARALLEL_UPDATES = 0

STRENGTH_REGIONS = ("chest", "legs", "back", "shoulder")


def _tidy(value: float) -> float | int:
    """Render whole numbers without a trailing .0."""
    return int(value) if float(value).is_integer() else round(value, 2)


def _num(value: Any) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


@dataclass(frozen=True, kw_only=True)
class SpeedianceSensorDescription(SensorEntityDescription):
    """Sensor description with value/attribute extractors."""

    value_fn: Callable[[Any, str], Any]
    attrs_fn: Callable[[Any, str], dict[str, Any]] | None = None
    health: bool = False
    field: str | None = None  # HealthData field that must be non-None


def _last_workout_attrs(data: WorkoutsData, unit: str) -> dict[str, Any]:
    w = data.latest
    if w is None:
        return {}
    return {
        "start": dt_util.as_local(w.start).isoformat() if w.start else None,
        "duration_min": round(w.duration_s / 60, 1),
        "volume": w.volume,
        "unit": unit,
        "calories": w.calories,
        "training_id": w.training_id,
    }


def _daily_attrs(field: str) -> Callable[[WorkoutsData, str], dict[str, Any]]:
    """Per-day values (oldest first, today last) and the previous 7 days."""

    def attrs(data: WorkoutsData, _unit: str) -> dict[str, Any]:
        return {
            "days": [
                {
                    "date": d.date,
                    "value": _tidy(round(getattr(d, field), 2)),
                    "workouts": d.workouts,
                }
                for d in data.days
            ],
            "previous_7_days": _tidy(round(getattr(data.previous, field), 2)),
        }

    return attrs


def _today(field: str) -> Callable[[WorkoutsData, str], Any]:
    return lambda d, _u: _tidy(round(getattr(d.days[-1], field), 2)) if d.days else 0


def _condition_attrs(data: HealthData, _unit: str) -> dict[str, Any]:
    resp = (data.condition or {}).get("physicalConditionResp") or {}
    return {
        "fitness": resp.get("fitness"),
        "fatigue": resp.get("fatigue"),
        "status": resp.get("trainingStatus"),
    }


def _strength_attrs(data: HealthData, _unit: str) -> dict[str, Any]:
    strength = data.strength or {}
    attrs: dict[str, Any] = {}
    for region in STRENGTH_REGIONS:
        row = strength.get(region)
        if isinstance(row, dict):
            attrs[f"{region}_score"] = row.get("score")
            attrs[f"{region}_one_rep_max"] = row.get("oneRepMax")
    attrs["weak_side"] = strength.get("weakSide")
    attrs["imbalance"] = strength.get("upperLowerImbalance")
    return attrs


def _muscle_name(part_id: Any) -> str:
    return MUSCLE_GROUPS.get(part_id, str(part_id))


def _muscle_rows(data: HealthData) -> list[dict]:
    return [
        r
        for r in data.muscle_fatigue or []
        if isinstance(r, dict) and _num(r.get("fatigue")) is not None
    ]


def _most_fatigued(data: HealthData, _unit: str) -> str | None:
    rows = _muscle_rows(data)
    if not rows:
        return None
    part_id = max(rows, key=lambda r: r["fatigue"]).get("trainingPartId2")
    return MUSCLE_GROUPS.get(part_id, MUSCLE_OTHER)


def _muscle_attrs(data: HealthData, _unit: str) -> dict[str, Any]:
    return {
        _muscle_name(r.get("trainingPartId2")): r["fatigue"] for r in _muscle_rows(data)
    }


def _load_attrs(data: HealthData, _unit: str) -> dict[str, Any]:
    row = data.training_load or {}
    return {
        "recommend_min": row.get("recommendMin"),
        "recommend_max": row.get("recommendMax"),
    }


def _value_from(source: Callable[[HealthData], Any]) -> Callable[[Any, str], Any]:
    return lambda data, _unit: source(data)


SENSORS: tuple[SpeedianceSensorDescription, ...] = (
    SpeedianceSensorDescription(
        key="last_workout",
        translation_key="last_workout",
        value_fn=lambda d, _u: d.latest.title if d.latest else None,
        attrs_fn=_last_workout_attrs,
    ),
    SpeedianceSensorDescription(
        key="last_workout_time",
        translation_key="last_workout_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d, _u: d.latest.start if d.latest else None,
    ),
    SpeedianceSensorDescription(
        key="days_since_last_workout",
        translation_key="days_since_last_workout",
        native_unit_of_measurement=UnitOfTime.DAYS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d, _u: d.days_since,
    ),
    SpeedianceSensorDescription(
        key="workouts_this_week",
        translation_key="workouts_this_week",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d, _u: d.week_count,
    ),
    SpeedianceSensorDescription(
        key="volume_7d",
        translation_key="volume_7d",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d, _u: _tidy(d.rolling.volume),
        attrs_fn=_daily_attrs("volume"),
    ),
    SpeedianceSensorDescription(
        key="training_time_7d",
        translation_key="training_time_7d",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda d, _u: d.rolling.minutes,
        attrs_fn=_daily_attrs("minutes"),
    ),
    SpeedianceSensorDescription(
        key="volume_today",
        translation_key="volume_today",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_today("volume"),
    ),
    SpeedianceSensorDescription(
        key="training_time_today",
        translation_key="training_time_today",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=_today("minutes"),
    ),
    SpeedianceSensorDescription(
        key="calories_7d",
        translation_key="calories_7d",
        native_unit_of_measurement="kcal",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d, _u: d.rolling.calories,
    ),
    SpeedianceSensorDescription(
        key="training_load_today",
        translation_key="training_load_today",
        native_unit_of_measurement="TRIMP",
        state_class=SensorStateClass.MEASUREMENT,
        health=True,
        field="training_load",
        value_fn=_value_from(
            lambda d: _num((d.training_load or {}).get("trainingLoadValue"))
        ),
        attrs_fn=_load_attrs,
    ),
    SpeedianceSensorDescription(
        key="physical_condition",
        translation_key="physical_condition",
        state_class=SensorStateClass.MEASUREMENT,
        health=True,
        field="condition",
        value_fn=_value_from(
            lambda d: _num(
                ((d.condition or {}).get("physicalConditionResp") or {}).get(
                    "physicalConditionScore"
                )
            )
        ),
        attrs_fn=_condition_attrs,
    ),
    SpeedianceSensorDescription(
        key="strength_score",
        translation_key="strength_score",
        state_class=SensorStateClass.MEASUREMENT,
        health=True,
        field="strength",
        value_fn=_value_from(lambda d: _num((d.strength or {}).get("totalScore"))),
        attrs_fn=_strength_attrs,
    ),
    SpeedianceSensorDescription(
        key="most_fatigued_muscle",
        translation_key="most_fatigued_muscle",
        device_class=SensorDeviceClass.ENUM,
        options=[*MUSCLE_GROUPS.values(), MUSCLE_OTHER],
        health=True,
        field="muscle_fatigue",
        value_fn=_most_fatigued,
        attrs_fn=_muscle_attrs,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SpeedianceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Speediance sensors."""
    runtime = entry.runtime_data
    user_id = entry.unique_id or runtime.client.user_id
    unit = entry.data.get(CONF_UNIT, DEFAULT_UNIT)
    async_add_entities(
        SpeedianceSensor(
            runtime.health if desc.health else runtime.workouts, user_id, desc, unit
        )
        for desc in SENSORS
    )

    # One fatigue sensor per muscle group, created as the API reports them.
    known: set[Any] = set()

    @callback
    def _add_new_muscles() -> None:
        data = runtime.health.data
        if data is None:
            return
        new = [
            r.get("trainingPartId2")
            for r in _muscle_rows(data)
            if r.get("trainingPartId2") is not None
            and r.get("trainingPartId2") not in known
        ]
        if not new:
            return
        known.update(new)
        async_add_entities(
            SpeedianceMuscleSensor(runtime.health, user_id, part_id) for part_id in new
        )

    _add_new_muscles()
    entry.async_on_unload(runtime.health.async_add_listener(_add_new_muscles))


class SpeedianceSensor(SpeedianceEntity, SensorEntity):
    """A Speediance sensor driven by a coordinator."""

    entity_description: SpeedianceSensorDescription

    def __init__(
        self,
        coordinator,
        user_id: str,
        description: SpeedianceSensorDescription,
        unit: str,
    ) -> None:
        super().__init__(coordinator, user_id)
        self.entity_description = description
        self._unit = unit
        self._attr_unique_id = f"{user_id}_{description.key}"
        if description.key in ("volume_7d", "volume_today"):
            self._attr_native_unit_of_measurement = (
                UnitOfMass.POUNDS if unit == UNIT_LB else UnitOfMass.KILOGRAMS
            )

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        if not super().available or data is None:
            return False
        field = self.entity_description.field
        return field is None or getattr(data, field) is not None

    @property
    def native_value(self) -> str | int | float | datetime | None:
        data = self.coordinator.data
        if data is None:
            return None
        return self.entity_description.value_fn(data, self._unit)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        fn = self.entity_description.attrs_fn
        if data is None or fn is None:
            return None
        return fn(data, self._unit)


class SpeedianceMuscleSensor(SpeedianceEntity, SensorEntity):
    """Fatigue level of one muscle group."""

    _attr_translation_key = "muscle_fatigue"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, user_id: str, part_id: Any) -> None:
        super().__init__(coordinator, user_id)
        self._part_id = part_id
        self._attr_unique_id = f"{user_id}_muscle_{part_id}"
        if part_id in MUSCLE_GROUPS:
            self._attr_translation_key = f"muscle_{MUSCLE_GROUPS[part_id]}"
        else:
            self._attr_translation_placeholders = {"muscle": str(part_id)}

    def _row(self) -> dict | None:
        data = self.coordinator.data
        if data is None:
            return None
        for r in _muscle_rows(data):
            if r.get("trainingPartId2") == self._part_id:
                return r
        return None

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return (
            super().available and data is not None and data.muscle_fatigue is not None
        )

    @property
    def native_value(self) -> float | int | None:
        row = self._row()
        return row["fatigue"] if row else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        row = self._row() or {}
        return {"part_id": self._part_id, "load_status": row.get("muscleLoadStatus")}
