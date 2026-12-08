"""Fixtures for Home Assistant tests."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.speediance.const import (
    CONF_REGION,
    CONF_UNIT,
    DOMAIN,
)

EMAIL = "me@example.com"
PASSWORD = "pw-secret-456"
USER_ID = "123"


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations):
    """Allow loading the integration under test."""


def make_client(region: str = "EU") -> AsyncMock:
    client = AsyncMock()
    client.region = region
    client.user_id = USER_ID
    client.fetch_workouts.return_value = []
    client.fetch_training_load.return_value = []
    client.fetch_physical_condition.return_value = None
    client.fetch_muscle_fatigue.return_value = []
    client.fetch_strength_score.return_value = None
    return client


@pytest.fixture
def mock_client():
    """Patch SpeedianceClient wherever it is constructed."""
    client = make_client()
    with (
        patch(
            "custom_components.speediance.config_flow.SpeedianceClient",
            return_value=client,
        ),
        patch(
            "custom_components.speediance.SpeedianceClient", return_value=client
        ),
    ):
        yield client


@pytest.fixture
def entry(hass):
    e = MockConfigEntry(
        domain=DOMAIN,
        title=EMAIL,
        unique_id=USER_ID,
        data={
            CONF_EMAIL: EMAIL,
            CONF_PASSWORD: PASSWORD,
            CONF_REGION: "EU",
            CONF_UNIT: "kg",
        },
    )
    e.add_to_hass(hass)
    return e
