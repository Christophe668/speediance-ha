"""Fixtures for API client tests."""

from __future__ import annotations

import re

import aiohttp
import pytest
from unittest.mock import Mock

from aioresponses import aioresponses
from aioresponses import core as aioresponses_core

from custom_components.speediance.api import SpeedianceClient

EU = "https://euapi.speediance.com/api"
GLOBAL = "https://api2.speediance.com/api"
TOKEN = "tok-secret-123"
PASSWORD = "pw-secret-456"


def ok(data=None):
    return {"code": 0, "message": "ok", "data": data}


def add_login(m: aioresponses, base: str = GLOBAL, repeat: int = 1, exists=True):
    """Register a verifyIdentity + byPass pair."""
    m.post(
        f"{base}/app/v2/login/verifyIdentity",
        payload=ok({"isExist": exists, "hasPwd": True}),
        repeat=repeat,
    )
    if exists:
        m.post(
            f"{base}/app/v2/login/byPass",
            payload=ok({"token": TOKEN, "appUserId": 123}),
            repeat=repeat,
        )


def url_re(base: str, path: str):
    return re.compile(rf"^{re.escape(base + path)}(\?.*)?$")


def calls(m: aioresponses, method: str, url_part: str):
    return [
        (key, reqs)
        for key, reqs in m.requests.items()
        if key[0] == method and url_part in str(key[1])
    ]


class _CompatClientResponse(aioresponses_core.ClientResponse):
    """aioresponses 0.7.9 predates aiohttp >= 3.13's required ``stream_writer``."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("stream_writer", Mock(output_size=0))
        super().__init__(*args, **kwargs)


@pytest.fixture(autouse=True)
def _aioresponses_compat(monkeypatch):
    monkeypatch.setattr(aioresponses_core, "ClientResponse", _CompatClientResponse)


@pytest.fixture
def mock_api():
    with aioresponses() as m:
        yield m


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as s:
        yield s


@pytest.fixture
def client(session):
    return SpeedianceClient(session, "me@example.com", PASSWORD, region="Global")
