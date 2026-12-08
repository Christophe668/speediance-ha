"""GM3 validation spike (throwaway, read-only after login).

Usage:
    SPEEDIANCE_EMAIL=... SPEEDIANCE_PASSWORD=... [SPEEDIANCE_REGION=EU|Global|Auto] \
        uv run python scripts/spike_gm3.py

Prints field names and value types only. The only values printed are: the
resolved region, device-type-like fields, and the newest workout's title,
volume (parsed + raw totalCapacity), start date and duration.
Never prints email, user id or token. Never calls logout.
"""

from __future__ import annotations

import asyncio
import os
import ssl
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aiohttp  # noqa: E402

from custom_components.speediance.api import (  # noqa: E402
    SpeedianceApiError,
    SpeedianceClient,
    SpeedianceError,
)

MAX_DEPTH = 3
DEVICE_KEYS = ("devicetype", "device_type", "devicemodel", "device_model")
device_values: set[str] = set()


def describe(obj: Any, depth: int = 0) -> str:
    """Describe shape/types only, never values."""
    if isinstance(obj, bool):
        return "bool"
    if obj is None:
        return "null"
    if isinstance(obj, (int, float, str)):
        return type(obj).__name__
    if isinstance(obj, list):
        if not obj:
            return "list[0]"
        if depth >= MAX_DEPTH:
            return f"list[{len(obj)}]"
        return f"list[{len(obj)}] of {describe(obj[0], depth + 1)}"
    if isinstance(obj, dict):
        if depth >= MAX_DEPTH:
            return "{" + ", ".join(obj) + "}"
        pad = "  " * (depth + 1)
        inner = ",\n".join(f"{pad}{k}: {describe(v, depth + 1)}" for k, v in obj.items())
        return "{\n" + inner + "\n" + "  " * depth + "}"
    return type(obj).__name__


def scan_devices(obj: Any) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in DEVICE_KEYS and isinstance(v, (str, int, float)):
                device_values.add(f"{k}={v}")
            scan_devices(v)
    elif isinstance(obj, list):
        for v in obj:
            scan_devices(v)


def err_text(err: Exception) -> str:
    if isinstance(err, SpeedianceApiError):
        return f"{type(err).__name__} code={err.code}"
    return type(err).__name__


def count(obj: Any) -> str:
    if isinstance(obj, list):
        return f"{len(obj)} records"
    if isinstance(obj, dict):
        return f"dict with {len(obj)} keys"
    return "none" if obj is None else type(obj).__name__


async def step(name: str, coro) -> Any:
    print(f"\n=== {name} ===")
    try:
        result = await coro
    except Exception as err:  # noqa: BLE001 - spike: one failure must not stop others
        print(f"ERROR: {err_text(err)}")
        return None
    print(f"OK ({count(result)})")
    return result


def show_raw(result: Any) -> None:
    scan_devices(result)
    if result is None:
        return
    print("raw shape:", describe(result))


async def main() -> int:
    email = os.environ.get("SPEEDIANCE_EMAIL")
    password = os.environ.get("SPEEDIANCE_PASSWORD")
    region = os.environ.get("SPEEDIANCE_REGION", "Auto")
    if not email or not password:
        print("Set SPEEDIANCE_EMAIL and SPEEDIANCE_PASSWORD.")
        return 2

    today = date.today()
    # python.org builds on macOS often lack a CA bundle; fall back to the system one.
    ctx = None
    if not os.environ.get("SSL_CERT_FILE") and Path("/etc/ssl/cert.pem").exists():
        ctx = ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    connector = aiohttp.TCPConnector(ssl=ctx) if ctx else None
    async with aiohttp.ClientSession(connector=connector) as session:
        client = SpeedianceClient(session, email, password, region=region, app_type="NANO")
        try:
            await client.login()
        except SpeedianceError as err:
            print(f"LOGIN FAILED: {type(err).__name__}: {err}".replace(email, "<email>").replace(password, "<password>"))
            return 1
        print(f"Login OK, resolved region: {client.region}")

        # Workouts: raw envelope data + parsed.
        start, end = today - timedelta(days=14), today
        raw = await step(
            "workouts raw (14d)",
            client.request(
                "GET",
                "/mobile/v2/report/userTrainingDataRecord",
                params={"startDate": start.isoformat(), "endDate": end.isoformat()},
            ),
        )
        show_raw(raw)
        workouts = await step("fetch_workouts (14d)", client.fetch_workouts(start, end))
        newest = workouts[0] if workouts else None
        if newest:
            raw_rec = None
            if isinstance(raw, list):
                for rec in raw:
                    if isinstance(rec, dict) and (rec.get("trainingId", rec.get("id")) == newest.training_id):
                        raw_rec = rec
                        break
            print("newest workout (compare with app):")
            print(f"  title: {newest.title}")
            print(f"  volume (parsed): {newest.volume}")
            print(f"  totalCapacity (raw): {raw_rec.get('totalCapacity') if raw_rec else 'n/a'}")
            print(f"  start: {newest.start.date().isoformat() if newest.start else 'n/a'}")
            print(f"  duration_s: {newest.duration_s}")
            detail = await step(
                "fetch_workout_detail (newest)",
                client.fetch_workout_detail(newest.training_id, newest.raw_type),
            )
            if detail:
                print(f"kind resolved: {detail.get('kind')}")
                show_raw(detail)
        else:
            print("No workouts in last 14 days; skipping detail.")

        load = await step(
            "fetch_training_load (7d)",
            client.fetch_training_load(today - timedelta(days=7), today),
        )
        show_raw(load)
        cond = await step("fetch_physical_condition (today)", client.fetch_physical_condition(today))
        show_raw(cond)
        fatigue = await step("fetch_muscle_fatigue", client.fetch_muscle_fatigue())
        show_raw(fatigue)
        score = await step("fetch_strength_score", client.fetch_strength_score())
        show_raw(score)

        print("\n=== device type fields seen ===")
        print(", ".join(sorted(device_values)) if device_values else "none found")
        print("\nDone. (No logout performed.)")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
