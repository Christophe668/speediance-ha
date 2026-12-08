"""Tests for the Speediance API client."""

from __future__ import annotations

import asyncio
import logging

import pytest
from aioresponses import CallbackResult

from custom_components.speediance.api import (
    SpeedianceApiError,
    SpeedianceAuthError,
    SpeedianceClient,
    SpeedianceError,
    SpeedianceSessionTakenError,
)

from .conftest import EU, GLOBAL, PASSWORD, TOKEN, add_login, calls, ok, url_re

PATH = "/app/trainingInfo/data"


def login_posts(m):
    return calls(m, "POST", "/login/byPass")


def sent_headers(m, method, url_part):
    (_, reqs), = calls(m, method, url_part)
    return reqs[0].kwargs["headers"]


async def test_login_uses_nano_slot(mock_api, client):
    add_login(mock_api)
    await client.login()
    for part in ("verifyIdentity", "byPass"):
        headers = sent_headers(mock_api, "POST", part)
        assert headers["App_type"] == "NANO"
        assert headers["Versioncode"] == "1"
        assert headers["Accept-Language"] == "en"
        assert headers["Timestamp"].isdigit()
        assert "Token" not in headers
    assert client.user_id == "123"


async def test_authenticated_request_sends_token_headers(mock_api, client):
    add_login(mock_api)
    mock_api.get(url_re(GLOBAL, PATH), payload=ok({"x": 1}))
    assert await client.request("GET", PATH, params={"a": "b"}) == {"x": 1}
    headers = sent_headers(mock_api, "GET", PATH)
    assert headers["Token"] == TOKEN
    assert headers["App_user_id"] == "123"
    assert headers["App_type"] == "NANO"


@pytest.mark.parametrize("bad", ["SOFTWARE", "HARDWARE"])
def test_never_sends_software_or_hardware(session, bad):
    with pytest.raises(ValueError):
        SpeedianceClient(session, "a@b.c", "pw", app_type=bad)


async def test_auto_region_falls_back_to_global(mock_api, session):
    add_login(mock_api, EU, exists=False)
    add_login(mock_api, GLOBAL)
    c = SpeedianceClient(session, "me@example.com", PASSWORD)
    await c.login()
    assert c.region == "Global"
    assert not calls(mock_api, "POST", EU + "/app/v2/login/byPass")


async def test_auto_region_prefers_eu(mock_api, session):
    add_login(mock_api, EU)
    c = SpeedianceClient(session, "me@example.com", PASSWORD)
    await c.login()
    assert c.region == "EU"


async def test_unknown_account_raises_auth_error(mock_api, client):
    add_login(mock_api, exists=False)
    with pytest.raises(SpeedianceAuthError):
        await client.login()


async def test_bad_password_raises_auth_error(mock_api, client):
    mock_api.post(
        f"{GLOBAL}/app/v2/login/verifyIdentity",
        payload=ok({"isExist": True, "hasPwd": True}),
    )
    mock_api.post(
        f"{GLOBAL}/app/v2/login/byPass",
        payload={"code": 1, "message": "bad password", "data": None},
    )
    with pytest.raises(SpeedianceAuthError):
        await client.login()


async def test_expired_token_relogs_once(mock_api, client):
    add_login(mock_api, repeat=2)
    mock_api.get(url_re(GLOBAL, PATH), payload={"code": 91, "message": "exp"})
    mock_api.get(url_re(GLOBAL, PATH), payload=ok([1, 2]))
    assert await client.request("GET", PATH) == [1, 2]
    assert len(login_posts(mock_api)[0][1]) == 2  # initial + one re-login


async def test_expired_twice_raises_api_error(mock_api, client):
    add_login(mock_api, repeat=5)
    mock_api.get(url_re(GLOBAL, PATH), payload={"code": 91}, repeat=True)
    with pytest.raises(SpeedianceApiError) as err:
        await client.request("GET", PATH)
    assert err.value.code == 91
    assert len(login_posts(mock_api)[0][1]) == 2


async def test_session_taken_twice_raises(mock_api, client):
    add_login(mock_api, repeat=5)
    mock_api.get(url_re(GLOBAL, PATH), payload={"code": 90}, repeat=True)
    with pytest.raises(SpeedianceSessionTakenError):
        await client.request("GET", PATH)
    assert len(login_posts(mock_api)[0][1]) == 2  # no third login


async def test_other_code_raises_api_error(mock_api, client):
    add_login(mock_api)
    mock_api.get(url_re(GLOBAL, PATH), payload={"code": 10, "message": "nope"})
    with pytest.raises(SpeedianceApiError) as err:
        await client.request("GET", PATH)
    assert err.value.code == 10


async def test_network_error_raises_speediance_error(mock_api, client):
    add_login(mock_api)
    mock_api.get(url_re(GLOBAL, PATH), exception=TimeoutError())
    with pytest.raises(SpeedianceError):
        await client.request("GET", PATH)


async def test_token_not_in_logs(mock_api, client, caplog):
    caplog.set_level(logging.DEBUG)
    add_login(mock_api)
    mock_api.get(url_re(GLOBAL, PATH), payload=ok({}))
    await client.request("GET", PATH)
    assert TOKEN not in caplog.text
    assert PASSWORD not in caplog.text


async def test_non_json_body_raises_speediance_error(mock_api, client):
    add_login(mock_api)
    mock_api.get(url_re(GLOBAL, PATH), body="<html>oops</html>", status=200)
    with pytest.raises(SpeedianceError):
        await client.request("GET", PATH)


@pytest.mark.parametrize("data", [None, [], "x"])
async def test_login_non_dict_data_raises_auth_error(mock_api, client, data):
    mock_api.post(
        f"{GLOBAL}/app/v2/login/verifyIdentity",
        payload=ok({"isExist": True, "hasPwd": True}),
    )
    mock_api.post(f"{GLOBAL}/app/v2/login/byPass", payload=ok(data))
    with pytest.raises(SpeedianceAuthError):
        await client.login()


async def test_concurrent_expiry_relogs_once(mock_api, client):
    add_login(mock_api, repeat=5)
    await client.login()
    arrived = 0
    barrier = asyncio.Event()

    async def respond(url, **kwargs):
        nonlocal arrived
        if arrived < 3:  # first round: all three in flight, all expired
            arrived += 1
            if arrived == 3:
                barrier.set()
            await barrier.wait()
            return CallbackResult(payload={"code": 91, "message": "exp"})
        return CallbackResult(payload=ok([1]))

    mock_api.get(url_re(GLOBAL, PATH), callback=respond, repeat=True)
    results = await asyncio.gather(*(client.request("GET", PATH) for _ in range(3)))
    assert results == [[1], [1], [1]]
    assert len(login_posts(mock_api)[0][1]) == 2  # initial + ONE re-login


async def test_verify_identity_nonzero_code_is_not_auth_error(mock_api, client):
    mock_api.post(
        f"{GLOBAL}/app/v2/login/verifyIdentity",
        payload={"code": 500, "message": "maintenance", "data": None},
    )
    with pytest.raises(SpeedianceApiError) as exc:
        await client.login()
    assert not isinstance(exc.value, SpeedianceAuthError)


async def test_auto_region_all_errors_raise_api_error(mock_api, session):
    for base in (EU, GLOBAL):
        mock_api.post(
            f"{base}/app/v2/login/verifyIdentity",
            payload={"code": 500, "message": "down", "data": None},
        )
    c = SpeedianceClient(session, "me@example.com", PASSWORD)
    with pytest.raises(SpeedianceApiError):
        await c.login()


async def test_auto_region_error_then_global_ok(mock_api, session):
    mock_api.post(
        f"{EU}/app/v2/login/verifyIdentity",
        payload={"code": 500, "message": "down", "data": None},
    )
    add_login(mock_api, GLOBAL)
    c = SpeedianceClient(session, "me@example.com", PASSWORD)
    await c.login()
    assert c.region == "Global"


async def test_bypass_other_code_raises_api_error(mock_api, client):
    mock_api.post(
        f"{GLOBAL}/app/v2/login/verifyIdentity",
        payload=ok({"isExist": True, "hasPwd": True}),
    )
    mock_api.post(
        f"{GLOBAL}/app/v2/login/byPass",
        payload={"code": 503, "message": "busy", "data": None},
    )
    with pytest.raises(SpeedianceApiError):
        await client.login()


async def test_utc_offset_follows_configured_timezone(mock_api, session):
    c = SpeedianceClient(session, "a@b.c", "pw", timezone="Asia/Tokyo")
    assert c._headers()["Utc_offset"] == "+0900"
