"""Setup / unload tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import ConfigEntryState

from custom_components.speediance import SpeedianceRuntimeData
from custom_components.speediance.api import SpeedianceAuthError, SpeedianceError
from custom_components.speediance.const import CONF_APP_TYPE


async def test_setup_and_unload(hass, mock_client, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert isinstance(entry.runtime_data, SpeedianceRuntimeData)
    assert entry.runtime_data.client is mock_client

    await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_passes_timezone_and_app_type(hass, entry):
    hass.config_entries.async_update_entry(entry, options={CONF_APP_TYPE: "BIKE"})
    with patch("custom_components.speediance.SpeedianceClient") as cls:
        cls.return_value = AsyncMock()
        await hass.config_entries.async_setup(entry.entry_id)
    kwargs = cls.call_args.kwargs
    assert kwargs["timezone"] == hass.config.time_zone
    assert kwargs["app_type"] == "BIKE"
    assert kwargs["region"] == "EU"


async def test_setup_auth_failure_starts_reauth(hass, mock_client, entry):
    mock_client.login.side_effect = SpeedianceAuthError("bad")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert mock_client.login.await_count == 1
    flows = hass.config_entries.flow.async_progress_by_handler("speediance")
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_setup_connection_error_retries(hass, mock_client, entry):
    mock_client.login.side_effect = SpeedianceError("down")
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
