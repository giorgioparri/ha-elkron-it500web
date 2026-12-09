"""Persistent mode only: a switch that frees the module for the app or the web page."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ElkronConfigEntry, ElkronCoordinator
from .entity import ElkronEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElkronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    if coordinator.persistent:
        async_add_entities([ElkronReleaseSwitch(coordinator)])


class ElkronReleaseSwitch(ElkronEntity, SwitchEntity):
    """On: the session is closed for a few minutes, then it reopens by itself."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "release"

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, SWITCH_DOMAIN, "release")

    @property
    def available(self) -> bool:
        # Must stay usable when the states are unavailable.
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.released

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_release()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_resume()
