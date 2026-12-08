"""Alarm control panel: read-only state of the panel (arming comes later).

The state comes from the armed sectors (activezone of detailedstates.cgi)
compared with the sectors of the structure, the rule the module's own web
page uses: none disarmed, some partly armed, all fully armed.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.alarm_control_panel import (
    DOMAIN as ALARM_DOMAIN,
)
from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ElkronConfigEntry, ElkronCoordinator
from .entity import ElkronEntity
from .model import armed_mode

ARMED_MODES = {
    "disarmed": AlarmControlPanelState.DISARMED,
    "partial": AlarmControlPanelState.ARMED_CUSTOM_BYPASS,
    "full": AlarmControlPanelState.ARMED_AWAY,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElkronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ElkronPanel(entry.runtime_data)])


class ElkronPanel(ElkronEntity, AlarmControlPanelEntity):
    _attr_translation_key = "panel"
    _attr_supported_features = AlarmControlPanelEntityFeature(0)
    _attr_code_arm_required = False

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, ALARM_DOMAIN, "panel")

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        return ARMED_MODES[armed_mode(self.coordinator.data, self.coordinator.structure)]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "armed_sectors": sorted(self.coordinator.data.armed_sectors),
            # globalstates.cgi "I", for diagnosis only.
            "armed_level": self.coordinator.data.armed_level,
        }
