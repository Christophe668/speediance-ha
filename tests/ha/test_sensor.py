"""Sensor and device tests."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.speediance.const import DOMAIN
from custom_components.speediance.models import Workout

from .test_coordinator import history, setup

CONDITION = {
    "physicalConditionResp": {
        "physicalConditionScore": 72,
        "fitness": 10.5,
        "fatigue": 3.2,
        "trainingStatus": 1.5,
    }
}
STRENGTH = {
    "totalScore": 55,
    "weakSide": "legs",
    "upperLowerImbalance": True,
    "chest": {"score": 60, "oneRepMax": 80.0, "actionName": "Press"},
    "legs": {"score": 40, "oneRepMax": 100.0, "actionName": "Squat"},
}
FATIGUE = [
    {"trainingPartId2": 11, "fatigue": 1, "muscleLoadStatus": 0},
    {"trainingPartId2": 17, "fatigue": 3, "muscleLoadStatus": 2},
]
LOAD = {
    "dateStr": dt_util.now().date().isoformat(),
    "trainingLoadValue": 42,
    "recommendMin": 30,
    "recommendMax": 60,
}


def state_of(hass, entry, key):
    reg = er.async_get(hass)
    entity_id = reg.async_get_entity_id("sensor", DOMAIN, f"123_{key}")
    assert entity_id, key
    return hass.states.get(entity_id)


def fill_health(client):
    client.fetch_training_load.return_value = [LOAD]
    client.fetch_physical_condition.return_value = CONDITION
    client.fetch_strength_score.return_value = STRENGTH
    client.fetch_muscle_fatigue.return_value = FATIGUE


async def test_sensors_created_with_device(hass, mock_client, entry):
    mock_client.fetch_workouts.return_value = history(1, 2, 3)
    fill_health(mock_client)
    await setup(hass, entry)

    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, "123"), entry.entry_id)
    assert device.name == "Gym Monster 3"
    assert device.manufacturer == "Speediance"
    assert state_of(hass, entry, "last_workout").state == "W3"
    assert state_of(hass, entry, "workouts_this_week") is not None
    assert state_of(hass, entry, "calories_7d").state == "750"
    assert state_of(hass, entry, "training_load_today").state == "42"
    assert state_of(hass, entry, "training_load_today").attributes["recommend_max"] == 60
    assert state_of(hass, entry, "physical_condition").state == "72"
    assert state_of(hass, entry, "strength_score").state == "55"
    assert state_of(hass, entry, "strength_score").attributes["chest_score"] == 60
    fat = state_of(hass, entry, "most_fatigued_muscle")
    assert fat.state == "core"
    assert fat.attributes["chest"] == 1


async def test_volume_unit_is_configured_unit_not_converted(hass, mock_client, entry):
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "unit": "lb"}
    )
    now = dt_util.utcnow()
    mock_client.fetch_workouts.return_value = [
        Workout(1, "W", "free", now - timedelta(hours=1), 600, 100, 1000.0, 1)
    ]
    await setup(hass, entry)
    st = state_of(hass, entry, "volume_7d")
    assert st.state == "1000"
    assert st.attributes["unit_of_measurement"] == "lb"


async def test_health_sensor_unavailable_when_field_none(hass, mock_client, entry):
    mock_client.fetch_physical_condition.return_value = None
    mock_client.fetch_strength_score.return_value = STRENGTH
    await setup(hass, entry)
    assert state_of(hass, entry, "physical_condition").state == STATE_UNAVAILABLE
    assert state_of(hass, entry, "strength_score").state == "55"


async def test_no_workout_list_in_attributes(hass, mock_client, entry):
    mock_client.fetch_workouts.return_value = history(*range(1, 31))
    fill_health(mock_client)
    await setup(hass, entry)
    for key in ("last_workout", "training_load_today", "strength_score"):
        for value in state_of(hass, entry, key).attributes.values():
            assert not (isinstance(value, list | tuple) and len(value) > 20)


async def test_workouts_polls_with_all_entities_disabled(
    hass, mock_client, entry
):
    reg = er.async_get(hass)
    await setup(hass, entry)
    for ent in er.async_entries_for_config_entry(reg, entry.entry_id):
        reg.async_update_entity(ent.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.workouts._listeners


async def test_no_workouts_is_unknown_not_unavailable(hass, mock_client, entry):
    await setup(hass, entry)
    for key in ("last_workout", "last_workout_time", "days_since_last_workout"):
        assert state_of(hass, entry, key).state == "unknown"


async def test_health_field_present_but_empty_is_unknown(hass, mock_client, entry):
    mock_client.fetch_muscle_fatigue.return_value = []
    mock_client.fetch_strength_score.return_value = {}
    await setup(hass, entry)
    assert state_of(hass, entry, "most_fatigued_muscle").state == "unknown"
    assert state_of(hass, entry, "strength_score").state == "unknown"


async def test_last_workout_start_attribute_is_local_iso(hass, mock_client, entry):
    mock_client.fetch_workouts.return_value = history(1)
    await setup(hass, entry)
    w = entry.runtime_data.workouts.data.latest
    assert state_of(hass, entry, "last_workout").attributes["start"] == (
        dt_util.as_local(w.start).isoformat()
    )


async def test_one_fatigue_sensor_per_muscle(hass, mock_client, entry):
    fill_health(mock_client)
    await setup(hass, entry)
    chest = state_of(hass, entry, "muscle_11")
    assert chest.state == "1"
    assert chest.attributes["load_status"] == 0
    assert chest.attributes["part_id"] == 11
    assert chest.attributes["friendly_name"] == "Gym Monster 3 Chest fatigue"
    assert state_of(hass, entry, "muscle_17").attributes["load_status"] == 2


async def test_unmapped_muscle_uses_its_id(hass, mock_client, entry):
    mock_client.fetch_muscle_fatigue.return_value = [
        {"trainingPartId2": 99, "fatigue": 2, "muscleLoadStatus": 1}
    ]
    await setup(hass, entry)
    st = state_of(hass, entry, "muscle_99")
    assert st.attributes["friendly_name"] == "Gym Monster 3 Muscle 99 fatigue"
    fat = state_of(hass, entry, "most_fatigued_muscle")
    assert fat.state == "other"
    assert fat.attributes["99"] == 2


async def test_new_muscle_sensor_added_on_refresh(hass, mock_client, entry):
    fill_health(mock_client)
    await setup(hass, entry)
    mock_client.fetch_muscle_fatigue.return_value = [
        *FATIGUE,
        {"trainingPartId2": 15, "fatigue": 2, "muscleLoadStatus": 1},
    ]
    await entry.runtime_data.health.async_refresh()
    await hass.async_block_till_done()
    assert state_of(hass, entry, "muscle_15").state == "2"


async def test_muscle_missing_from_latest_data_is_unknown(hass, mock_client, entry):
    fill_health(mock_client)
    await setup(hass, entry)
    mock_client.fetch_muscle_fatigue.return_value = FATIGUE[:1]
    await entry.runtime_data.health.async_refresh()
    await hass.async_block_till_done()
    assert state_of(hass, entry, "muscle_17").state == "unknown"
