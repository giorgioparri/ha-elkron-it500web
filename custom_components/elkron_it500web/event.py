"""Event entity: one event for every new entry in the panel's alarm and fault lists.

getbreakings.cgi lists alarm memories (category 2) and tampers (category 1),
getfailures.cgi lists faults. An entry that appears fires one event of type
"alarm", "tamper" or "fault". The entries already listed when Home Assistant
starts are taken as known and fire nothing. An entry that leaves the list and
comes back, or a new alarm on the same input (new panel time), fires again.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import DOMAIN as EVENT_DOMAIN
from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ElkronConfigEntry, ElkronCoordinator
from .entity import ElkronEntity
from .model import PanelEvent, PanelState

EVENT_ALARM = "alarm"
EVENT_TAMPER = "tamper"
EVENT_FAULT = "fault"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElkronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ElkronPanelEvent(entry.runtime_data)])


def _entries(state: PanelState) -> dict[tuple, tuple[str, PanelEvent]]:
    lists = (
        (EVENT_ALARM, state.alarms),
        (EVENT_TAMPER, state.tampers),
        (EVENT_FAULT, state.faults),
    )
    return {(kind, *event.key): (kind, event) for kind, events in lists for event in events}


def event_data(event: PanelEvent) -> dict[str, Any]:
    return {
        "device_type": event.device_type,
        "number": event.device,
        "name": event.name,
        "description": event.description,
        "panel_time": event.panel_time.isoformat() if event.panel_time else None,
    }


class ElkronPanelEvent(ElkronEntity, EventEntity):
    """Fires when the panel lists a new alarm, tamper or fault."""

    _attr_event_types = [EVENT_ALARM, EVENT_TAMPER, EVENT_FAULT]
    _attr_translation_key = "panel_event"

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, EVENT_DOMAIN, "panel_event")
        data = coordinator.data
        self._known: set[tuple] = set(_entries(data)) if data is not None else set()

    @property
    def available(self) -> bool:
        # An event entity keeps its last event: it stays usable while the
        # states are unknown, and fires again once they are back.
        return True

    @callback
    def _handle_coordinator_update(self) -> None:
        if self.coordinator.data is None or not self.coordinator.last_update_success:
            return
        current = _entries(self.coordinator.data)
        new = [current[key] for key in current if key not in self._known]
        self._known = set(current)
        for kind, event in new:
            self._trigger_event(kind, event_data(event))
            self.async_write_ha_state()
