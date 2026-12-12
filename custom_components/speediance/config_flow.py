"""Config flow for Speediance."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import SpeedianceAuthError, SpeedianceClient, SpeedianceError
from .const import (
    APP_TYPES,
    CONF_APP_TYPE,
    CONF_OPENGYM_TOKEN,
    CONF_OPENGYM_URL,
    CONF_REGION,
    CONF_SCAN_MINUTES,
    CONF_UNIT,
    DEFAULT_APP_TYPE,
    DEFAULT_SCAN_MINUTES,
    DEFAULT_UNIT,
    DOMAIN,
    MIN_SCAN_MINUTES,
    REGION_AUTO,
    REGIONS,
    UNITS,
)

_LOGGER = logging.getLogger(__name__)


def _select(options: tuple[str, ...], key: str) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=list(options),
            mode=SelectSelectorMode.DROPDOWN,
            translation_key=key,
        )
    )


class SpeedianceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Speediance."""

    VERSION = 1

    async def _login(
        self, email: str, password: str, region: str, app_type: str = DEFAULT_APP_TYPE
    ) -> tuple[SpeedianceClient | None, str | None]:
        """Try to log in; return (client, error key)."""
        client = SpeedianceClient(
            async_get_clientsession(self.hass),
            email,
            password,
            region=region,
            app_type=app_type,
            timezone=self.hass.config.time_zone,
        )
        try:
            await client.login()
        except SpeedianceAuthError:
            return None, "invalid_auth"
        except SpeedianceError:
            return None, "cannot_connect"
        except Exception:
            _LOGGER.exception("Unexpected error during Speediance login")
            return None, "unknown"
        return client, None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            client, error = await self._login(
                user_input[CONF_EMAIL],
                user_input[CONF_PASSWORD],
                user_input[CONF_REGION],
            )
            if client is not None:
                await self.async_set_unique_id(client.user_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input[CONF_EMAIL],
                    data={**user_input, CONF_REGION: client.region},
                )
            errors["base"] = error or "unknown"

        schema = vol.Schema(
            {
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Required(CONF_REGION, default=REGION_AUTO): _select(
                    REGIONS, CONF_REGION
                ),
                vol.Required(CONF_UNIT, default=DEFAULT_UNIT): _select(
                    UNITS, CONF_UNIT
                ),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            client, error = await self._login(
                entry.data[CONF_EMAIL],
                user_input[CONF_PASSWORD],
                entry.data[CONF_REGION],
                entry.options.get(CONF_APP_TYPE, DEFAULT_APP_TYPE),
            )
            if client is not None:
                await self.async_set_unique_id(client.user_id)
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]},
                )
            errors["base"] = error or "unknown"

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={CONF_EMAIL: entry.data[CONF_EMAIL]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SpeedianceOptionsFlow:
        """Return the options flow."""
        return SpeedianceOptionsFlow()


class SpeedianceOptionsFlow(OptionsFlowWithReload):
    """Options: polling interval, device slot and openGym export."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            data: dict[str, Any] = {
                CONF_SCAN_MINUTES: int(user_input[CONF_SCAN_MINUTES]),
                CONF_APP_TYPE: user_input[CONF_APP_TYPE],
            }
            # Both or neither: a URL without a token (or the reverse) exports nothing.
            url = (user_input.get(CONF_OPENGYM_URL) or "").strip().rstrip("/")
            token = (user_input.get(CONF_OPENGYM_TOKEN) or "").strip()
            if url and token:
                data[CONF_OPENGYM_URL] = url
                data[CONF_OPENGYM_TOKEN] = token
            return self.async_create_entry(data=data)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_MINUTES, default=DEFAULT_SCAN_MINUTES
                ): vol.All(
                    NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_MINUTES, max=1440, step=1, mode=NumberSelectorMode.BOX
                        )
                    ),
                    vol.Coerce(int),
                    vol.Range(min=MIN_SCAN_MINUTES),
                ),
                vol.Required(CONF_APP_TYPE, default=DEFAULT_APP_TYPE): _select(
                    APP_TYPES, CONF_APP_TYPE
                ),
                vol.Optional(CONF_OPENGYM_URL): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.URL)
                ),
                vol.Optional(CONF_OPENGYM_TOKEN): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, self.config_entry.options
            ),
        )
