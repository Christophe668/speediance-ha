"""openGym export: description building and the MCP call."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.speediance.models import Workout
from custom_components.speediance.opengym import (
    OpenGymError,
    build_log_workout,
    log_workout,
)

TZ = ZoneInfo("Europe/Brussels")
URL = "http://gym.local:8090"
WORKOUT = Workout(
    training_id=7,
    title="Arms\u200b  day",
    kind="program",
    start=datetime(2026, 12, 12, 14, 9, 51, tzinfo=UTC),
    duration_s=1276,
    calories=128,
    volume=1506.0,
    raw_type=5,
)


def _set(count, capacity, time=0):
    return {"finishedCount": count, "capacity": capacity, "time": time}


DETAIL = {
    "kind": "program",
    "detail": [
        {
            "actionLibraryName": "Forearm Extensor",
            "trainingPartId2": 16,
            "finishedReps": [_set(0, 0, 30), _set(0, 0, 31)],
        },
        {
            "actionLibraryName": "\u200bTriceps Push  Down ",
            "trainingPartId2": 16,
            "finishedReps": [_set(7, 63, 7), _set(7, 119, 7), _set(0, 0, 4)],
        },
        {"actionLibraryName": "Vita Pull", "trainingPartId2": 18, "finishedReps": [_set(26, 0)]},
        {"actionLibraryName": "Skipped", "trainingPartId2": 11, "finishedReps": []},
    ],
}


def test_build_describes_the_session_in_local_time():
    args = build_log_workout(WORKOUT, DETAIL, "kg", TZ)
    assert args["date"] == "2026-12-12"
    assert args["start"] == "15:09"
    assert args["duration_min"] == 21
    assert args["name"] == "Arms day"
    assert args["unit"] == "kg"


def test_build_sets_are_reps_with_load_or_seconds():
    hold, push, pull = build_log_workout(WORKOUT, DETAIL, "kg", TZ)["exercises"]
    assert hold == {
        "exercise": "Forearm Extensor",
        "create_custom": True,
        "body_part": "upper arms",
        "sets": [{"seconds": 30}, {"seconds": 31}],
    }
    # Load is the set's volume per rep; the uncounted third set is dropped.
    assert push["exercise"] == "Triceps Push Down"
    assert push["sets"] == [{"reps": 7, "weight": 9.0}, {"reps": 7, "weight": 17.0}]
    # No load recorded: bodyweight. Unknown muscle group: the fallback part.
    assert pull["sets"] == [{"reps": 26}]
    assert pull["body_part"] == "waist"


@pytest.mark.parametrize("detail", [{}, {"detail": None}, {"detail": [{"actionLibraryName": "X"}]}])
def test_build_returns_none_without_sets(detail):
    assert build_log_workout(WORKOUT, detail, "kg", TZ) is None


def _answer(result, is_error=False):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"isError": is_error, "content": [{"type": "text", "text": result}]},
    }


async def test_log_workout_calls_the_tool(mock_api, session):
    mock_api.post(f"{URL}/mcp", payload=_answer(json.dumps({"logged": True, "workout_id": "mw1"})))
    args = build_log_workout(WORKOUT, DETAIL, "kg", TZ)
    answer = await log_workout(session, URL + "/", "ogt_x", args, dry_run=True)
    assert answer == {"logged": True, "workout_id": "mw1"}
    ((_, calls),) = mock_api.requests.items()
    sent = calls[0].kwargs
    assert sent["headers"]["Authorization"] == "Bearer ogt_x"
    assert sent["json"]["method"] == "tools/call"
    assert sent["json"]["params"]["name"] == "log_workout"
    assert sent["json"]["params"]["arguments"] == {**args, "dry_run": True}


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"status": 302, "headers": {"Location": "/"}}, "MCP endpoint is not running"),
        ({"status": 503, "payload": {"error": "mcp off"}}, "MCP endpoint is not running"),
        (
            {"status": 401, "payload": {"jsonrpc": "2.0", "error": {"code": -32000, "message": "bad token"}, "id": None}},
            "bad token",
        ),
        ({"status": 200, "payload": _answer("ERATE: too many", is_error=True)}, "ERATE"),
        ({"status": 200, "body": "<html>"}, "without JSON"),
    ],
)
async def test_log_workout_errors(mock_api, session, kwargs, match):
    mock_api.post(f"{URL}/mcp", **kwargs)
    with pytest.raises(OpenGymError, match=match):
        await log_workout(session, URL, "ogt_x", {"exercises": []})
