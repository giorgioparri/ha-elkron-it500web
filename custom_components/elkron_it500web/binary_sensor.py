"""Binary sensors: one per input, one per sector, plus panel diagnostics.

A sector is on when any of its inputs is; its device class is the one chosen
in the options or, when none is, follows its inputs: motion when they are all
motion detectors, opening when none is, safety when they are mixed.

Alarm memory and tamper come from getbreakings.cgi (categories 2 and 1): the
A flag of globalstates.cgi is set by both and cannot tell them apart. Fault
is the F flag, with the descriptions of getfailures.cgi as attributes.
"""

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
from .entity import ElkronEntity, input_key, sector_inputs
from .model import PanelEvent, default_sector_class, sector_state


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
    input_types = {
        number: inputs.get(str(number), {}).get("type", DEFAULT_INPUT_TYPE)
        for number in structure.inputs
    }
    entities += [
        ElkronSectorSensor(
            coordinator,
            number,
            sectors.get(str(number), {}),
            default_sector_class(structure, number, input_types),
        )
        for number in sorted(structure.sectors)
    ]
    entities += [
        ElkronEventList(coordinator, "alarm_memory", "alarms", BinarySensorDeviceClass.PROBLEM),
        ElkronEventList(coordinator, "tamper", "tampers", BinarySensorDeviceClass.TAMPER),
        ElkronFault(coordinator),
        ElkronSessionBusy(coordinator),
    ]
    async_add_entities(entities)


class ElkronInputSensor(ElkronEntity, BinarySensorEntity):
    """An input: on when open (contacts) or detecting (motion)."""

    def __init__(self, coordinator: ElkronCoordinator, number: int, options: dict) -> None:
        super().__init__(coordinator, BINARY_SENSOR_DOMAIN, input_key(number))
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
            "tamper": state.tamper,
            "excluded": state.excluded,
            "sectors": list(self.coordinator.structure.inputs[self._number].sectors),
        }


class ElkronSectorSensor(ElkronEntity, BinarySensorEntity):
    """A sector: on when any of its inputs is open; computed from the inputs."""

    # The list of inputs changes only with the panel programming: not recorded.
    _unrecorded_attributes = frozenset({"inputs", "input_numbers"})

    def __init__(
        self, coordinator: ElkronCoordinator, number: int, options: dict, default_class: str
    ) -> None:
        super().__init__(coordinator, BINARY_SENSOR_DOMAIN, f"sector_{number}")
        self._number = number
        self._attr_device_class = BinarySensorDeviceClass(options.get("class") or default_class)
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
            "tamper": state.tamper,
            "excluded": state.excluded,
            **sector_inputs(self.coordinator, self._number),
        }


def event_attributes(events: tuple[PanelEvent, ...]) -> dict[str, Any]:
    """The entries of a panel list, for state attributes and event data."""
    return {
        "entries": [
            {
                "device_type": event.device_type,
                "number": event.device,
                "name": event.name,
                "description": event.description,
                "panel_time": event.panel_time.isoformat() if event.panel_time else None,
            }
            for event in events
        ]
    }


class ElkronEventList(ElkronEntity, BinarySensorEntity):
    """On while getbreakings.cgi lists entries of one category."""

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
        return bool(getattr(self.coordinator.data, self._attribute))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return event_attributes(getattr(self.coordinator.data, self._attribute))


class ElkronFault(ElkronEntity, BinarySensorEntity):
    """The F flag of globalstates.cgi, with what getfailures.cgi says about it."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_translation_key = "fault"

    def __init__(self, coordinator: ElkronCoordinator) -> None:
        super().__init__(coordinator, BINARY_SENSOR_DOMAIN, "fault")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.fault

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return event_attributes(self.coordinator.data.faults)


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
