"""Alarm control panel: the armed sectors, arming and disarming with the user code.

The state comes from the armed sectors (activezone of detailedstates.cgi):
none disarmed, all armed away, the sectors of a partial mode chosen in the
options that mode, anything else custom bypass. Arming only adds sectors and
never disarms one; disarming disarms every armed sector. The code is typed for
each operation and never stored.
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
    CodeFormat,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN
from .coordinator import ElkronConfigEntry, ElkronCoordinator
from .entity import ElkronEntity
from .model import arming_mode

STATES = {
    "disarmed": AlarmControlPanelState.DISARMED,
    "away": AlarmControlPanelState.ARMED_AWAY,
    "home": AlarmControlPanelState.ARMED_HOME,
    "night": AlarmControlPanelState.ARMED_NIGHT,
    "vacation": AlarmControlPanelState.ARMED_VACATION,
    "custom": AlarmControlPanelState.ARMED_CUSTOM_BYPASS,
}
FEATURES = {
    "home": AlarmControlPanelEntityFeature.ARM_HOME,
    "night": AlarmControlPanelEntityFeature.ARM_NIGHT,
    "vacation": AlarmControlPanelEntityFeature.ARM_VACATION,
}
TRANSITIONS = {
    "arming": AlarmControlPanelState.ARMING,
    "disarming": AlarmControlPanelState.DISARMING,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElkronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ElkronPanel(entry.runtime_data)])


class ElkronPanel(ElkronEntity, AlarmControlPanelEntity):
    _attr_translation_key = "panel"
    _attr_code_format = CodeFormat.NUMBER
    _attr_code_arm_required = True

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, ALARM_DOMAIN, "panel")
        self._modes = coordinator.arm_modes()
        features = AlarmControlPanelEntityFeature.ARM_AWAY
        for mode in self._modes:
            features |= FEATURES[mode]
        self._attr_supported_features = features

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        transition = self.coordinator.transition
        if transition is not None:
            return TRANSITIONS[transition]
        assert self.coordinator.structure is not None
        mode = arming_mode(self.coordinator.data, self.coordinator.structure, self._modes)
        return STATES[mode]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "armed_sectors": sorted(self.coordinator.data.armed_sectors),
            # globalstates.cgi "I", for diagnosis only.
            "armed_level": self.coordinator.data.armed_level,
        }

    def _code(self, code: str | None) -> str:
        # Home Assistant already refuses a missing code; this keeps the type checker sure.
        if not code:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="code_required")
        return code

    async def _arm(self, code: str | None, sectors: frozenset[int] | set[int]) -> None:
        await self.coordinator.async_arm(self._code(code), sectors)

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        await self.coordinator.async_disarm(self._code(code))

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        assert self.coordinator.structure is not None
        await self._arm(code, set(self.coordinator.structure.sectors))

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        await self._arm(code, self._modes.get("home", frozenset()))

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        await self._arm(code, self._modes.get("night", frozenset()))

    async def async_alarm_arm_vacation(self, code: str | None = None) -> None:
        await self._arm(code, self._modes.get("vacation", frozenset()))
