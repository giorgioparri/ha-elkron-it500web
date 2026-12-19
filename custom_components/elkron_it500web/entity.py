"""Base entity for the Elkron IT500WEB integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_FIRMWARE, CONF_MODEL, DOMAIN, ENTITY_PREFIX
from .coordinator import ElkronCoordinator


def unique_id(entry: ConfigEntry, key: str) -> str:
    return f"{entry.unique_id or entry.entry_id}_{key}"


def input_key(number: int) -> str:
    """Key of an input's binary sensor (its unique_id without the entry part)."""
    return f"input_{number:02d}"


def sector_inputs(coordinator: ElkronCoordinator, sector: int) -> dict[str, Any]:
    """The inputs of a sector, as numbers and as the entity ids of their sensors."""
    assert coordinator.structure is not None
    numbers = sorted(
        number for number, item in coordinator.structure.inputs.items() if sector in item.sectors
    )
    return {
        "input_numbers": numbers,
        "inputs": input_entity_ids(coordinator.hass, coordinator.config_entry, numbers),
    }


def input_entity_ids(hass: HomeAssistant, entry: ConfigEntry, numbers: list[int]) -> list[str]:
    """Entity ids of the input sensors, as renamed by the user; unregistered ones left out."""
    registry = er.async_get(hass)
    found = (
        registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN, DOMAIN, unique_id(entry, input_key(number))
        )
        for number in numbers
    )
    return [entity_id for entity_id in found if entity_id]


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
