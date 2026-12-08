"""Base entity for Speediance."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from .const import DOMAIN


class SpeedianceEntity[T](CoordinatorEntity[DataUpdateCoordinator[T]]):
    """Entity attached to the single Gym Monster device of an account."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DataUpdateCoordinator[T], user_id: str) -> None:
        super().__init__(coordinator)
        self._user_id = user_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, user_id)},
            name="Gym Monster 3",
            manufacturer="Speediance",
        )
