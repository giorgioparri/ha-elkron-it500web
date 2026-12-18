"""Persistent mode only: a switch that frees the module for the app or the web page."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import ElkronConfigEntry, ElkronCoordinator
from .entity import ElkronEntity, unique_id

RELEASE = "release"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElkronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    if coordinator.persistent:
        async_add_entities([ElkronReleaseSwitch(coordinator)])
        return
    # Polling mode: remove the switch left over from persistent mode.
    registry = er.async_get(hass)
    if entity_id := registry.async_get_entity_id(SWITCH_DOMAIN, DOMAIN, unique_id(entry, RELEASE)):
        registry.async_remove(entity_id)


class ElkronReleaseSwitch(ElkronEntity, SwitchEntity):
    """On: the session is closed for a few minutes, then it reopens by itself."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_translation_key = "release"

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, SWITCH_DOMAIN, RELEASE)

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
