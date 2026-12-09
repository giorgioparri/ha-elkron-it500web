"""Data model of the IT500WEB web API.

Pure functions, no Home Assistant imports: they turn the JSON answers of
plantstructure.cgi, globalstates.cgi, detailedstates.cgi, getbreakings.cgi
and getfailures.cgi into typed data.

The A flag of globalstates and sensorstate is set both by an alarm memory and
by a tamper: only getbreakings.cgi tells them apart, by category.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

# getbreakings.cgi categories.
CATEGORY_TAMPER = 1
CATEGORY_ALARM = 2

# "DT" of getbreakings.cgi and getfailures.cgi entries.
DEVICE_CONTROL_UNIT = 0
DEVICE_INPUT = 1

ArmedMode = Literal["disarmed", "partial", "full"]


class EmptyStatesError(Exception):
    """detailedstates.cgi answered without data (seen right after a Hi-Connect session)."""


@dataclass(frozen=True, slots=True)
class Input:
    number: int
    name: str
    sectors: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Sector:
    number: int
    name: str


@dataclass(frozen=True, slots=True)
class PlantStructure:
    inputs: dict[int, Input]
    sectors: dict[int, Sector]


@dataclass(frozen=True, slots=True)
class InputState:
    open: bool = False
    alarm: bool = False  # alarm memory
    excluded: bool = False
    tamper: bool = False


REST = InputState()


@dataclass(frozen=True, slots=True)
class PanelEvent:
    """One entry of getbreakings.cgi (alarm, tamper) or getfailures.cgi (fault)."""

    category: int
    device_type: int  # DEVICE_CONTROL_UNIT, DEVICE_INPUT, ...
    device: int
    name: str
    description: str  # "CODE": a text in the module's language, for display only
    panel_time: datetime | None  # the panel's own clock, which may be wrong

    @property
    def key(self) -> tuple:
        """Identity of the event: a new alarm on the same input has a new time."""
        return (self.category, self.device_type, self.device, self.panel_time)


@dataclass(frozen=True, slots=True)
class PanelState:
    armed_level: int  # globalstates "I": 0 disarmed, 1 partly armed, 2 fully armed
    alarm: bool  # "A"
    fault: bool  # "F"
    any_open: bool  # "O"
    any_excluded: bool  # "X"
    armed_sectors: frozenset[int]
    inputs: dict[int, InputState]
    alarms: tuple[PanelEvent, ...] = field(default=())
    tampers: tuple[PanelEvent, ...] = field(default=())
    faults: tuple[PanelEvent, ...] = field(default=())


def parse_structure(data: dict) -> PlantStructure:
    """Parse the "data" object of plantstructure.cgi."""
    inputs = {
        int(item["NID"]): Input(
            number=int(item["NID"]),
            name=str(item.get("NAME", "")).strip(),
            sectors=tuple(int(pid) for pid in item.get("PID", [])),
        )
        for item in data.get("cfgsensor", [])
    }
    sectors = {
        int(item["NID"]): Sector(number=int(item["NID"]), name=str(item.get("NAME", "")).strip())
        for item in data.get("cfgzone", [])
    }
    return PlantStructure(inputs=inputs, sectors=sectors)


def _panel_time(date: dict | None) -> datetime | None:
    if not date:
        return None
    try:
        return datetime(
            2000 + int(date["YR"]),
            int(date["MT"]),
            int(date["DAY"]),
            int(date["HR"]),
            int(date["MIN"]),
            int(date["SEC"]),
        )
    except KeyError, TypeError, ValueError:
        return None


def parse_events(data: list | None) -> tuple[PanelEvent, ...]:
    """Parse the "data" list of getbreakings.cgi or getfailures.cgi."""
    return tuple(
        PanelEvent(
            category=int(item.get("CAT", 0)),
            device_type=int(item.get("DT", 0)),
            device=int(item.get("ID", 0)),
            name=str(item.get("NAME", "")).strip(),
            description=str(item.get("CODE", "")).strip(),
            panel_time=_panel_time(item.get("DATE")),
        )
        for item in data or []
    )


def parse_states(
    global_data: dict,
    detailed_data: dict | None,
    structure: PlantStructure,
    breakings: list | None = None,
    failures: list | None = None,
) -> PanelState:
    """Parse the "data" of globalstates, detailedstates, getbreakings and getfailures.

    sensorstate lists only inputs with a non-zero flag: every other input of
    the structure is at rest. Inputs unknown to the structure are ignored.
    breakings None means getbreakings.cgi was not read: an input's A flag is
    then taken as an alarm memory, the panel cannot say otherwise.
    """
    if not detailed_data:
        raise EmptyStatesError("detailedstates.cgi returned no data")
    events = parse_events(breakings)
    alarms = tuple(e for e in events if e.category == CATEGORY_ALARM)
    tampers = tuple(e for e in events if e.category == CATEGORY_TAMPER)
    alarm_inputs = {e.device for e in alarms if e.device_type == DEVICE_INPUT}
    tamper_inputs = {e.device for e in tampers if e.device_type == DEVICE_INPUT}
    inputs = dict.fromkeys(structure.inputs, REST)
    for item in detailed_data.get("sensorstate", []):
        number = int(item["ID"])
        if number in inputs:
            flagged = bool(item.get("A"))
            inputs[number] = InputState(
                open=bool(item.get("O")),
                alarm=flagged if breakings is None else number in alarm_inputs,
                excluded=bool(item.get("X")),
                tamper=breakings is not None and number in tamper_inputs,
            )
    return PanelState(
        armed_level=int(global_data.get("I", 0)),
        alarm=bool(global_data.get("A")),
        fault=bool(global_data.get("F")),
        any_open=bool(global_data.get("O")),
        any_excluded=bool(global_data.get("X")),
        armed_sectors=frozenset(int(z) for z in detailed_data.get("activezone", [])),
        inputs=inputs,
        alarms=alarms,
        tampers=tampers,
        faults=parse_events(failures),
    )


def armed_mode(state: PanelState, structure: PlantStructure) -> ArmedMode:
    """All sectors armed, some, or none: the rule the module's own web page uses."""
    armed = state.armed_sectors & set(structure.sectors)
    if not armed:
        return "disarmed"
    return "full" if armed == set(structure.sectors) else "partial"


def sector_state(state: PanelState, structure: PlantStructure, sector: int) -> InputState:
    """Aggregate the inputs of a sector.

    zonestate is not used: the panel repeats the same sector ID and mixes the
    flags of different sectors.
    """
    members = [
        state.inputs.get(number, REST)
        for number, item in structure.inputs.items()
        if sector in item.sectors
    ]
    return InputState(
        open=any(m.open for m in members),
        alarm=any(m.alarm for m in members),
        excluded=any(m.excluded for m in members),
        tamper=any(m.tamper for m in members),
    )
