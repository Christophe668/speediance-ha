"""Tests for read methods and parsing."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

from custom_components.speediance.api import SpeedianceApiError
from custom_components.speediance.models import Workout, parse_workouts

from .conftest import GLOBAL, add_login, calls, ok, url_re

FIXTURES = Path(__file__).parent.parent / "fixtures"


def load(name):
    return json.loads((FIXTURES / name).read_text())


def test_parse_workouts_sorted_newest_first():
    ws = parse_workouts(load("workouts.json"))
    assert [w.training_id for w in ws] == [12, 11, 13]
    assert [w.kind for w in ws] == ["program", "course", "free"]
    assert ws[0].duration_s == 2400 and ws[0].calories == 310
    assert ws[0].volume == 5000.0
    assert ws[1].as_dict()["title"] == "Push Day"


def test_parse_workouts_ms_and_s_timestamps():
    ws = parse_workouts(
        [
            {"trainingId": 1, "startTimestamp": 1733680000000},
            {"trainingId": 2, "startTimestamp": 1733680000},
        ]
    )
    expected = datetime.fromtimestamp(1733680000, tz=timezone.utc)
    assert ws[0].start == ws[1].start == expected
    assert ws[0].start.tzinfo is not None


def test_parse_workouts_missing_fields():
    ws = parse_workouts([{"trainingId": 7}, "x", None, 5])
    assert ws == [
        Workout(
            training_id=7,
            title="Workout",
            kind="",
            start=None,
            duration_s=0,
            calories=0,
            volume=0.0,
            raw_type=0,
        )
    ]
    assert parse_workouts(None) == []
    assert parse_workouts({"not": "a list"}) == []


async def test_fetch_workouts_query_params(mock_api, client):
    add_login(mock_api)
    mock_api.get(
        url_re(GLOBAL, "/mobile/v2/report/userTrainingDataRecord"),
        payload=ok(load("workouts.json")),
    )
    ws = await client.fetch_workouts(date(2026, 12, 1), date(2026, 12, 8))
    assert len(ws) == 3
    (key, _), = calls(mock_api, "GET", "userTrainingDataRecord")
    assert key[1].query == {"startDate": "2026-12-01", "endDate": "2026-12-08"}


async def test_fetch_workout_detail_order_for_program(mock_api, client):
    add_login(mock_api)
    base = "/app/trainingInfo"
    mock_api.get(url_re(GLOBAL, f"{base}/cttTrainingInfo/9"), payload=ok({"a": 1}))
    mock_api.get(
        url_re(GLOBAL, f"{base}/cttTrainingInfoDetail/9"), payload=ok({"d": 2})
    )
    out = await client.fetch_workout_detail(9, 5)
    assert out == {"kind": "program", "info": {"a": 1}, "detail": {"d": 2}}
    assert not calls(mock_api, "GET", "courseTrainingInfo")


async def test_fetch_workout_detail_falls_through_on_error_and_empty(
    mock_api, client
):
    add_login(mock_api)
    base = "/app/trainingInfo"
    mock_api.get(
        url_re(GLOBAL, f"{base}/courseTrainingInfo/9"),
        payload={"code": 10, "message": "nope"},
    )
    mock_api.get(url_re(GLOBAL, f"{base}/freeTraining/9"), payload=ok({}))
    mock_api.get(url_re(GLOBAL, f"{base}/cttTrainingInfo/9"), payload=ok({"a": 1}))
    mock_api.get(url_re(GLOBAL, f"{base}/cttTrainingInfoDetail/9"), payload=ok(None))
    out = await client.fetch_workout_detail(9, 2)
    assert out["kind"] == "program"
    assert out["info"] == {"a": 1} and out["detail"] == {}


async def test_fetch_workout_detail_none_raises(mock_api, client):
    add_login(mock_api)
    mock_api.get(
        url_re(GLOBAL, "/app/trainingInfo/freeTraining/9"), payload=ok(None)
    )
    mock_api.get(
        url_re(GLOBAL, "/app/trainingInfo/courseTrainingInfo/9"), payload=ok([])
    )
    mock_api.get(
        url_re(GLOBAL, "/app/trainingInfo/cttTrainingInfo/9"),
        payload={"code": 5, "message": "x"},
    )
    try:
        await client.fetch_workout_detail(9, 0)
    except SpeedianceApiError:
        return
    raise AssertionError("expected SpeedianceApiError")


async def test_fetch_training_load(mock_api, client):
    add_login(mock_api)
    rows = [{"dateStr": "2026-12-01", "trainingLoadValue": 3}]
    mock_api.get(
        url_re(GLOBAL, "/mobile/userHealth/trainingLoad/dateRange"), payload=ok(rows)
    )
    assert await client.fetch_training_load(date(2026, 12, 1), date(2026, 12, 8)) == rows
    (key, _), = calls(mock_api, "GET", "trainingLoad")
    assert key[1].query == {"startDate": "2026-12-01", "endDate": "2026-12-08"}


async def test_fetch_physical_condition_empty_returns_none(mock_api, client):
    add_login(mock_api)
    mock_api.get(
        url_re(GLOBAL, "/mobile/userHealth/physicalCondition/detailByDate"),
        payload=ok(None),
    )
    assert await client.fetch_physical_condition(date(2026, 12, 8)) is None
    (key, _), = calls(mock_api, "GET", "detailByDate")
    assert "dateStr=2026-12-08" in str(key[1])


async def test_fetch_physical_condition_value(mock_api, client):
    add_login(mock_api)
    data = {"physicalConditionResp": {"x": 1}, "physicalConditionParam": {}}
    mock_api.get(
        url_re(GLOBAL, "/mobile/userHealth/physicalCondition/detailByDate"),
        payload=ok(data),
    )
    assert await client.fetch_physical_condition(date(2026, 12, 8)) == data


async def test_fetch_muscle_fatigue_and_strength(mock_api, client):
    add_login(mock_api)
    rows = [{"trainingPartId2": 1, "fatigue": 40, "muscleLoadStatus": 2}]
    mock_api.get(
        url_re(GLOBAL, "/app/userDataStat/trainingPartFatigueInfo"), payload=ok(rows)
    )
    mock_api.get(url_re(GLOBAL, "/app/strengthScore/summary"), payload=ok(None))
    assert await client.fetch_muscle_fatigue() == rows
    assert await client.fetch_strength_score() is None
    mock_api.get(
        url_re(GLOBAL, "/app/userDataStat/trainingPartFatigueInfo"), payload=ok(None)
    )
    assert await client.fetch_muscle_fatigue() == []
