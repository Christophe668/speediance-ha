"""Export completed workouts to a self-hosted openGym instance.

openGym (github.com/DuarteSantos8/openGym) files a described session through
its MCP endpoint's ``log_workout`` tool: the server resolves exercises, creates
missing ones, computes records and merges the change on every device. Sending
the same description twice names the same workout, so an export is idempotent.
"""

from __future__ import annotations

import json
import re
from datetime import tzinfo
from typing import TYPE_CHECKING, Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import CONF_OPENGYM_TOKEN, CONF_OPENGYM_URL, CONF_UNIT, DEFAULT_UNIT
from .models import Workout

if TYPE_CHECKING:
    from . import SpeedianceConfigEntry

MCP_PATH = "/mcp"
TIMEOUT = aiohttp.ClientTimeout(total=60)

# openGym's own limits (frontend/src/lib/log-workout.js LOG_LIMITS).
MAX_EXERCISES = 40
MAX_SETS = 50
MAX_REPS = 1000
MAX_SECONDS = 6 * 3600
MAX_DURATION_MIN = 24 * 60
MAX_NAME = 80

# Speediance trainingPartId2 -> openGym body part, used only when openGym has
# to create the exercise. openGym has no "full body": unknown ids fall back.
BODY_PARTS: dict[int, str] = {
    11: "chest",
    12: "shoulders",
    13: "back",
    14: "upper legs",
    15: "upper legs",
    16: "upper arms",
    17: "waist",
}
DEFAULT_BODY_PART = "waist"

_INVISIBLE = re.compile("[\u200b-\u200f\u2060\ufeff]")


class OpenGymError(Exception):
    """openGym refused the request or could not be reached."""


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _clean_name(value: Any) -> str:
    text = _INVISIBLE.sub("", str(value or ""))
    return " ".join(text.split())[:MAX_NAME]


def _sets(rows: list[Any]) -> list[dict[str, Any]]:
    """Speediance sets as openGym sets: all reps, or all seconds, never a mix."""
    rows = [row for row in rows if isinstance(row, dict)]
    counted = [row for row in rows if _number(row.get("finishedCount")) >= 1]
    sets: list[dict[str, Any]] = []
    if counted:
        for row in counted:
            reps = min(int(_number(row["finishedCount"])), MAX_REPS)
            item: dict[str, Any] = {"reps": reps}
            # capacity is the set's volume: per-rep load, both sides together.
            weight = round(_number(row.get("capacity")) / reps, 1)
            if weight > 0:
                item["weight"] = weight
            sets.append(item)
    else:
        for row in rows:
            seconds = min(int(_number(row.get("time"))), MAX_SECONDS)
            if seconds >= 1:
                sets.append({"seconds": seconds})
    return sets[:MAX_SETS]


def build_log_workout(
    workout: Workout, detail: dict[str, Any], unit: str, tz: tzinfo
) -> dict[str, Any] | None:
    """Return ``log_workout`` arguments, or None when nothing can be exported."""
    if workout.start is None:
        return None
    actions = detail.get("detail")
    exercises: list[dict[str, Any]] = []
    for action in actions if isinstance(actions, list) else []:
        if not isinstance(action, dict):
            continue
        name = _clean_name(action.get("actionLibraryName"))
        reps = action.get("finishedReps")
        sets = _sets(reps if isinstance(reps, list) else [])
        if not name or not sets:
            continue
        part = action.get("trainingPartId2")
        exercises.append(
            {
                "exercise": name,
                "create_custom": True,
                "body_part": BODY_PARTS.get(part, DEFAULT_BODY_PART),
                "sets": sets,
            }
        )
    if not exercises:
        return None
    start = workout.start.astimezone(tz)
    return {
        "date": start.date().isoformat(),
        "start": start.strftime("%H:%M"),
        "duration_min": min(max(1, round(workout.duration_s / 60)), MAX_DURATION_MIN),
        "name": _clean_name(workout.title) or "Speediance",
        "unit": "lb" if unit == "lb" else "kg",
        "exercises": exercises[:MAX_EXERCISES],
    }


async def log_workout(
    session: aiohttp.ClientSession,
    url: str,
    token: str,
    arguments: dict[str, Any],
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Call openGym's ``log_workout`` tool and return its JSON answer."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "log_workout",
            "arguments": {**arguments, **({"dry_run": True} if dry_run else {})},
        },
    }
    try:
        async with session.post(
            url.rstrip("/") + MCP_PATH,
            json=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
            },
            timeout=TIMEOUT,
            allow_redirects=False,
        ) as resp:
            status = resp.status
            text = await resp.text()
    except (aiohttp.ClientError, TimeoutError) as err:
        raise OpenGymError(f"openGym could not be reached: {err}") from err

    if 300 <= status < 400 or status in (404, 503):
        raise OpenGymError(
            "openGym's MCP endpoint is not running (set COMPOSE_PROFILES=mcp and "
            "MCP=on on the openGym server)"
        )
    try:
        body = json.loads(text)
    except ValueError as err:
        raise OpenGymError(f"openGym answered HTTP {status} without JSON") from err
    if not isinstance(body, dict):
        raise OpenGymError(f"openGym answered HTTP {status} with unexpected JSON")
    error = body.get("error")
    if isinstance(error, dict):
        raise OpenGymError(str(error.get("message") or f"HTTP {status}"))
    if status != 200:
        raise OpenGymError(f"openGym answered HTTP {status}")
    result = body.get("result")
    content = result.get("content") if isinstance(result, dict) else None
    first = content[0] if isinstance(content, list) and content else None
    answer = first.get("text") if isinstance(first, dict) else None
    if not isinstance(answer, str):
        raise OpenGymError("openGym's answer has no content")
    if result.get("isError"):
        raise OpenGymError(answer)
    try:
        parsed = json.loads(answer)
    except ValueError as err:
        raise OpenGymError("openGym's answer is not JSON") from err
    if not isinstance(parsed, dict):
        raise OpenGymError("openGym's answer is not an object")
    return parsed


def is_configured(entry: SpeedianceConfigEntry) -> bool:
    """Whether the entry's options name an openGym server and token."""
    return bool(
        entry.options.get(CONF_OPENGYM_URL) and entry.options.get(CONF_OPENGYM_TOKEN)
    )


async def async_export_workout(
    hass: HomeAssistant,
    entry: SpeedianceConfigEntry,
    workout: Workout,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Fetch a workout's sets from Speediance and file them in openGym.

    Raises SpeedianceError when the detail cannot be read and OpenGymError when
    openGym refuses. A workout without per-set data is reported, not an error.
    """
    detail = await entry.runtime_data.client.fetch_workout_detail(
        workout.training_id, workout.raw_type
    )
    arguments = build_log_workout(
        workout,
        detail,
        entry.data.get(CONF_UNIT, DEFAULT_UNIT),
        dt_util.get_default_time_zone(),
    )
    if arguments is None:
        return {
            "training_id": workout.training_id,
            "exported": False,
            "reason": "no_sets",
        }
    answer = await log_workout(
        async_get_clientsession(hass),
        entry.options[CONF_OPENGYM_URL],
        entry.options[CONF_OPENGYM_TOKEN],
        arguments,
        dry_run=dry_run,
    )
    if answer.get("problems"):
        raise OpenGymError(f"openGym refused the workout: {answer['problems']}")
    return {
        "training_id": workout.training_id,
        "exported": bool(answer.get("logged") or answer.get("duplicate")),
        "result": answer,
    }
