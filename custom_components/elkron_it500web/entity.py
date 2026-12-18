"""Base entity for the Elkron IT500WEB integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_FIRMWARE, CONF_MODEL, DOMAIN, ENTITY_PREFIX
from .coordinator import ElkronCoordinator


def unique_id(entry: ConfigEntry, key: str) -> str:
    return f"{entry.unique_id or entry.entry_id}_{key}"


class ElkronEntity(CoordinatorEntity[ElkronCoordinator]):
    """Entity of the panel device, with a fixed language-independent entity_id."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: ElkronCoordinator, domain: str, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.config_entry
        mac = entry.unique_id or entry.entry_id
        self._attr_unique_id = unique_id(entry, key)
        # Only a suggestion: Home Assistant uses it the first time the entity is
        # registered, and the user can rename it afterwards.
        self.entity_id = f"{domain}.{ENTITY_PREFIX}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, mac)},
            connections={(CONNECTION_NETWORK_MAC, mac)} if entry.unique_id else set(),
            manufacturer="Elkron",
            model=entry.data.get(CONF_MODEL),
            sw_version=entry.data.get(CONF_FIRMWARE),
            name="Elkron",
        )
