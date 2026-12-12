"""Config, reauth and options flow tests."""

from __future__ import annotations

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.data_entry_flow import FlowResultType

from custom_components.speediance.api import (
    SpeedianceApiError,
    SpeedianceAuthError,
    SpeedianceError,
)
from custom_components.speediance.const import (
    CONF_APP_TYPE,
    CONF_REGION,
    CONF_SCAN_MINUTES,
    CONF_UNIT,
    DOMAIN,
)

from .conftest import EMAIL, PASSWORD, USER_ID

USER_INPUT = {
    CONF_EMAIL: EMAIL,
    CONF_PASSWORD: PASSWORD,
    CONF_REGION: "Auto",
    CONF_UNIT: "lb",
}


async def _start(hass, user_input=USER_INPUT):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(user_input)
    )


async def test_user_flow_creates_entry(hass, mock_client):
    result = await _start(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == EMAIL
    assert result["data"][CONF_REGION] == "EU"
    assert result["data"][CONF_UNIT] == "lb"
    assert result["data"][CONF_PASSWORD] == PASSWORD
    assert result["result"].unique_id == USER_ID


@pytest.mark.parametrize(
    ("exc", "error"),
    [
        (SpeedianceAuthError("bad"), "invalid_auth"),
        (SpeedianceError("down"), "cannot_connect"),
        (SpeedianceApiError(500, "down"), "cannot_connect"),
    ],
)
async def test_user_flow_errors(hass, mock_client, exc, error):
    mock_client.login.side_effect = exc
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


async def test_user_flow_recovers_after_error(hass, mock_client):
    mock_client.login.side_effect = SpeedianceAuthError("bad")
    result = await _start(hass)
    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_duplicate_account_aborts(hass, mock_client, entry):
    result = await _start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_flow_updates_password(hass, mock_client, entry):
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new-pw"


async def test_reauth_flow_invalid_password(hass, mock_client, entry):
    result = await entry.start_reauth_flow(hass)
    mock_client.login.side_effect = SpeedianceAuthError("bad")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data[CONF_PASSWORD] == PASSWORD


async def test_options_flow_saves(hass, mock_client, entry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_MINUTES: 30, CONF_APP_TYPE: "BIKE"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_SCAN_MINUTES: 30, CONF_APP_TYPE: "BIKE"}


async def test_options_flow_scan_minutes_min_5(hass, mock_client, entry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with pytest.raises(vol.Invalid):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {CONF_SCAN_MINUTES: 3, CONF_APP_TYPE: "NANO"}
        )


async def test_reauth_flow_different_account_aborts(hass, mock_client, entry):
    result = await entry.start_reauth_flow(hass)
    mock_client.user_id = "999"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "other-pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    assert entry.data[CONF_PASSWORD] == PASSWORD


async def test_options_flow_saves_opengym(hass, mock_client, entry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_SCAN_MINUTES: 15,
            CONF_APP_TYPE: "NANO",
            "opengym_url": " http://gym.local:8090/ ",
            "opengym_token": "ogt_x",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["opengym_url"] == "http://gym.local:8090"
    assert entry.options["opengym_token"] == "ogt_x"


async def test_options_flow_drops_half_configured_opengym(hass, mock_client, entry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_MINUTES: 15, CONF_APP_TYPE: "NANO", "opengym_url": "http://gym.local"},
    )
    assert entry.options == {CONF_SCAN_MINUTES: 15, CONF_APP_TYPE: "NANO"}
