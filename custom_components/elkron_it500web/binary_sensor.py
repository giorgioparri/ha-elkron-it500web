"""Binary sensors: one per input, one per sector, plus panel diagnostics."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
)
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_INPUTS, CONF_SECTORS, DEFAULT_INPUT_TYPE
from .coordinator import ElkronConfigEntry, ElkronCoordinator
from .entity import ElkronEntity
from .model import sector_state


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ElkronConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    structure = coordinator.structure
    assert structure is not None
    inputs = entry.options.get(CONF_INPUTS, {})
    sectors = entry.options.get(CONF_SECTORS, {})
    entities: list[BinarySensorEntity] = [
        ElkronInputSensor(coordinator, number, inputs.get(str(number), {}))
        for number in sorted(structure.inputs)
    ]
    entities += [
        ElkronSectorSensor(coordinator, number, sectors.get(str(number), {}))
        for number in sorted(structure.sectors)
    ]
    entities += [
        ElkronPanelFlag(coordinator, "alarm_memory", "alarm", BinarySensorDeviceClass.PROBLEM),
        ElkronPanelFlag(coordinator, "fault", "fault", BinarySensorDeviceClass.PROBLEM),
        ElkronSessionBusy(coordinator),
    ]
    async_add_entities(entities)


class ElkronInputSensor(ElkronEntity, BinarySensorEntity):
    """An input: on when open (contacts) or detecting (motion)."""

    def __init__(self, coordinator: ElkronCoordinator, number: int, options: dict) -> None:
        super().__init__(coordinator, BINARY_SENSOR_DOMAIN, f"input_{number:02d}")
        self._number = number
        panel_name = coordinator.structure.inputs[number].name
        self._attr_name = options.get("name") or panel_name
        self._attr_device_class = BinarySensorDeviceClass(options.get("type", DEFAULT_INPUT_TYPE))
        self._panel_name = panel_name

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.inputs[self._number].open

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = self.coordinator.data.inputs[self._number]
        return {
            "input_number": self._number,
            "panel_name": self._panel_name,
            "alarm": state.alarm,
            "excluded": state.excluded,
            "sectors": list(self.coordinator.structure.inputs[self._number].sectors),
        }


class ElkronSectorSensor(ElkronEntity, BinarySensorEntity):
    """A sector: on when any of its inputs is open; computed from the inputs."""

    _attr_device_class = BinarySensorDeviceClass.OPENING

    def __init__(self, coordinator: ElkronCoordinator, number: int, options: dict) -> None:
        super().__init__(coordinator, BINARY_SENSOR_DOMAIN, f"sector_{number}")
        self._number = number
        panel_name = coordinator.structure.sectors[number].name
        self._attr_name = options.get("name") or panel_name
        self._panel_name = panel_name

    @property
    def is_on(self) -> bool:
        return sector_state(self.coordinator.data, self.coordinator.structure, self._number).open

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = sector_state(self.coordinator.data, self.coordinator.structure, self._number)
        return {
            "sector_number": self._number,
            "panel_name": self._panel_name,
            "armed": self._number in self.coordinator.data.armed_sectors,
            "alarm": state.alarm,
            "excluded": state.excluded,
        }


class ElkronPanelFlag(ElkronEntity, BinarySensorEntity):
    """A global flag of globalstates.cgi."""

    def __init__(
        self,
        coordinator: ElkronCoordinator,
        key: str,
        attribute: str,
        device_class: BinarySensorDeviceClass,
    ) -> None:
        super().__init__(coordinator, BINARY_SENSOR_DOMAIN, key)
        self._attribute = attribute
        self._attr_translation_key = key
        self._attr_device_class = device_class

    @property
    def is_on(self) -> bool:
        return getattr(self.coordinator.data, self._attribute)


class ElkronSessionBusy(ElkronEntity, BinarySensorEntity):
    """On while the web page or the app keeps the panel's only session."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "session_busy"

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, BINARY_SENSOR_DOMAIN, "session_busy")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.busy
