"""Async client for the unofficial Speediance cloud API (read-only)."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp

from .const import (
    APP_TYPES,
    BASE_URLS,
    CODE_BAD_CREDENTIALS,
    CODE_EXPIRED,
    CODE_OK,
    CODE_SESSION_TAKEN,
    MOBILE_DEVICES,
    REGION_AUTO,
    REGION_EU,
    REGION_GLOBAL,
)
from .models import Workout, parse_workouts

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
_LOGIN_TYPE_EMAIL = 2


class SpeedianceError(Exception):
    """Base error for the Speediance client."""


class SpeedianceAuthError(SpeedianceError):
    """Credentials rejected or account not found."""


class SpeedianceSessionTakenError(SpeedianceError):
    """The session was taken over by another device (code 90) twice in a row."""


class SpeedianceApiError(SpeedianceError):
    """The API returned a non-zero code."""

    def __init__(self, code: int, message: str = "") -> None:
        super().__init__(f"Speediance API error {code}: {message}")
        self.code = code
        self.message = message


def _local_timezone_name() -> str:
    """Best-effort IANA name of the local timezone (ASCII only)."""
    name = os.environ.get("TZ", "")
    if not name:
        try:
            target = os.path.realpath("/etc/localtime")
            if "zoneinfo/" in target:
                name = target.split("zoneinfo/", 1)[1]
        except OSError:
            name = ""
    if not name or not name.isascii():
        return "UTC"
    return name


class SpeedianceClient:
    """Client authenticating on a non-intrusive device slot (NANO/BIKE)."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        email: str,
        password: str,
        region: str = REGION_AUTO,
        app_type: str = "NANO",
        timezone: str | None = None,
    ) -> None:
        if app_type not in APP_TYPES:
            raise ValueError(f"app_type must be one of {APP_TYPES}, got {app_type!r}")
        self._session = session
        self._email = email
        self._password = password
        self.region = region
        self._app_type = app_type
        self._timezone = timezone or _local_timezone_name()
        self.user_id: str | None = None
        self._token: str | None = None
        self._login_gen = 0
        self._login_lock = asyncio.Lock()

    @property
    def _base_url(self) -> str:
        return BASE_URLS[self.region]

    def _utc_offset(self) -> str:
        try:
            zone = ZoneInfo(self._timezone)
        except (ZoneInfoNotFoundError, ValueError):
            return datetime.now().astimezone().strftime("%z")
        return datetime.now(zone).strftime("%z")

    def _headers(self, authenticated: bool = True) -> dict[str, str]:
        headers = {
            "App_type": self._app_type,
            "Versioncode": "1",
            "Timestamp": str(int(time.time() * 1000)),
            "Timezone": self._timezone,
            "Utc_offset": self._utc_offset(),
            "Mobiledevices": MOBILE_DEVICES,
            "Accept-Language": "en",
            "Content-Type": "application/json",
            "User-Agent": "Dart/3.9 (dart:io)",
        }
        if authenticated and self._token:
            headers["Token"] = self._token
            headers["App_user_id"] = str(self.user_id)
        return headers

    async def _send(
        self,
        method: str,
        base_url: str,
        path: str,
        *,
        params: dict | None = None,
        json_body: dict | None = None,
        authenticated: bool = True,
    ) -> dict[str, Any]:
        """Perform one HTTP call and return the decoded response envelope."""
        url = f"{base_url}{path}"
        try:
            async with self._session.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=self._headers(authenticated),
                timeout=REQUEST_TIMEOUT,
            ) as resp:
                resp.raise_for_status()
                payload = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            raise SpeedianceError(f"Request to {path} failed: {err}") from err
        if not isinstance(payload, dict):
            raise SpeedianceError(f"Unexpected response from {path}")
        return payload

    async def _verify_identity(self, region: str) -> bool:
        payload = await self._send(
            "POST",
            BASE_URLS[region],
            "/app/v2/login/verifyIdentity",
            json_body={"type": _LOGIN_TYPE_EMAIL, "userIdentity": self._email},
            authenticated=False,
        )
        code = payload.get("code")
        if code != CODE_OK:
            raise SpeedianceApiError(code, str(payload.get("message", "")))
        data = payload.get("data")
        if not isinstance(data, dict):
            raise SpeedianceApiError(code, "Unexpected verifyIdentity data")
        if not data.get("isExist"):
            return False
        if data.get("hasPwd") is False:
            raise SpeedianceAuthError("Account has no password login")
        return True

    async def login(self) -> None:
        """Authenticate and store token, user id and resolved region."""
        async with self._login_lock:
            await self._login()

    async def _ensure_login(self, seen_gen: int) -> None:
        """Log in unless another task already did since ``seen_gen``."""
        async with self._login_lock:
            if self._token is None or self._login_gen == seen_gen:
                await self._login()

    async def _login(self) -> None:
        candidates = (
            [REGION_EU, REGION_GLOBAL] if self.region == REGION_AUTO else [self.region]
        )
        resolved: str | None = None
        last_error: SpeedianceApiError | None = None
        for region in candidates:
            try:
                found = await self._verify_identity(region)
            except SpeedianceApiError as err:
                last_error = err
                continue
            if found:
                resolved = region
                break
        if resolved is None:
            if last_error is not None:
                raise last_error
            raise SpeedianceAuthError("Account not found")

        payload = await self._send(
            "POST",
            BASE_URLS[resolved],
            "/app/v2/login/byPass",
            json_body={
                "userIdentity": self._email,
                "password": self._password,
                "type": _LOGIN_TYPE_EMAIL,
            },
            authenticated=False,
        )
        code = payload.get("code")
        data = payload.get("data")
        if code not in (CODE_OK, CODE_BAD_CREDENTIALS):
            raise SpeedianceApiError(code, str(payload.get("message", "")))
        if code != CODE_OK or not isinstance(data, dict) or not data.get("token"):
            raise SpeedianceAuthError(
                f"Login rejected (code {code}): {payload.get('message')}"
            )
        self.region = resolved
        self._token = data["token"]
        self._login_gen += 1
        self.user_id = str(data["appUserId"])
        _LOGGER.debug("Logged in on region %s", resolved)

    async def request(
        self, method: str, path: str, params: dict | None = None
    ) -> Any:
        """Call an authenticated endpoint and return the envelope's data."""
        if self._token is None:
            await self._ensure_login(self._login_gen)

        relogged = False
        while True:
            seen_gen = self._login_gen
            payload = await self._send(method, self._base_url, path, params=params)
            code = payload.get("code")
            if code == CODE_OK:
                return payload.get("data")
            message = str(payload.get("message", ""))
            if code in (CODE_SESSION_TAKEN, CODE_EXPIRED) and not relogged:
                relogged = True
                await self._ensure_login(seen_gen)
                continue
            if code == CODE_SESSION_TAKEN:
                raise SpeedianceSessionTakenError(
                    "Session taken over by another device"
                )
            raise SpeedianceApiError(code if isinstance(code, int) else -1, message)

    # ---- read methods -------------------------------------------------

    async def fetch_workouts(self, start: date, end: date) -> list[Workout]:
        data = await self.request(
            "GET",
            "/mobile/v2/report/userTrainingDataRecord",
            params={"startDate": start.isoformat(), "endDate": end.isoformat()},
        )
        return parse_workouts(data)

    async def fetch_workout_detail(self, training_id: int, raw_type: int) -> dict:
        """Fetch info + detail, probing namespaces in the likeliest order."""
        namespaces = {
            "program": ("cttTrainingInfo", "cttTrainingInfoDetail"),
            "course": ("courseTrainingInfo", "courseTrainingInfoDetail"),
            "free": ("freeTraining", "freeTrainingDetail"),
        }
        if raw_type == 5:
            order = ["program", "course", "free"]
        elif raw_type in (2, 6):
            order = ["course", "free", "program"]
        else:
            order = ["free", "course", "program"]
        for kind in order:
            info_ns, detail_ns = namespaces[kind]
            try:
                info = await self.request(
                    "GET", f"/app/trainingInfo/{info_ns}/{training_id}"
                )
            except SpeedianceApiError:
                continue
            if not info:
                continue
            try:
                detail = await self.request(
                    "GET", f"/app/trainingInfo/{detail_ns}/{training_id}"
                )
            except SpeedianceApiError:
                detail = None
            return {"kind": kind, "info": info, "detail": detail or {}}
        raise SpeedianceApiError(-1, f"No detail found for training {training_id}")

    async def fetch_training_load(self, start: date, end: date) -> list[dict]:
        data = await self.request(
            "GET",
            "/mobile/userHealth/trainingLoad/dateRange",
            params={"startDate": start.isoformat(), "endDate": end.isoformat()},
        )
        return data if isinstance(data, list) else []

    async def fetch_physical_condition(self, day: date) -> dict | None:
        data = await self.request(
            "GET",
            "/mobile/userHealth/physicalCondition/detailByDate",
            params={"dateStr": day.isoformat()},
        )
        return data if isinstance(data, dict) and data else None

    async def fetch_muscle_fatigue(self) -> list[dict]:
        data = await self.request(
            "GET", "/app/userDataStat/trainingPartFatigueInfo"
        )
        return data if isinstance(data, list) else []

    async def fetch_strength_score(self) -> dict | None:
        data = await self.request("GET", "/app/strengthScore/summary")
        return data if isinstance(data, dict) and data else None
