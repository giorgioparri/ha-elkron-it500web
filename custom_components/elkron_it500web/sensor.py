"""Diagnostic sensors of the panel clock, updated by the actions that use the user code.

The clock can only be read with the user code, which is never stored: the
sensors show the last reading and keep it across restarts.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass
from homeassistant.const import EntityCategory, UnitOfTime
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
    async_add_entities([ElkronPanelClockSensor(coordinator), ElkronClockOffsetSensor(coordinator)])


class _ClockSensor(ElkronEntity, RestoreSensor):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        # A reading made with the code stays valid while the states are unavailable.
        return True

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        read_at = self.coordinator.clock_read_at
        return {"read_at": read_at.isoformat()} if read_at else None


class ElkronPanelClockSensor(_ClockSensor):
    """The panel clock at the last reading, as Home Assistant's local time."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_translation_key = "panel_clock"

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, SENSOR_DOMAIN, "panel_clock")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last is not None and isinstance(last.native_value, datetime):
            self.coordinator.restore_clock(last.native_value, None)

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.panel_clock


class ElkronClockOffsetSensor(_ClockSensor):
    """Panel clock minus Home Assistant's clock at the last reading, in seconds."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_translation_key = "clock_offset"

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, SENSOR_DOMAIN, "clock_offset")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last is not None and isinstance(last.native_value, int | float):
            self.coordinator.restore_clock(None, round(last.native_value))

    @property
    def native_value(self) -> int | None:
        return self.coordinator.clock_offset
