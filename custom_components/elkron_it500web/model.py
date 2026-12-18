"""Data model of the IT500WEB web API.

Pure functions, no Home Assistant imports: they turn the JSON answers of
plantstructure.cgi, globalstates.cgi, detailedstates.cgi, getbreakings.cgi,
getfailures.cgi, getctime.cgi and gethistory.cgi into typed data, and build
the body of setctime.cgi.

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


# The module's web page refuses clock dates before this year; the panel keeps
# two-digit years.
MIN_CLOCK_YEAR = 2010
MAX_CLOCK_YEAR = 2099

# gethistory.cgi periods offered by the web page, in days.
HISTORY_PERIODS = (1, 7, 30, 90, 365)


def panel_time(date: dict | None) -> datetime | None:
    """A {DAY, MT, YR, HR, MIN, SEC} object of the panel as a naive datetime.

    getctime.cgi answers with it, and so do the DATE fields of the lists. The
    panel has no time zone and its clock may be wrong. None when missing or
    impossible.
    """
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
            panel_time=panel_time(item.get("DATE")),
        )
        for item in data or []
    )


def clock_body(when: datetime) -> dict:
    """The body of setctime.cgi: the fields getctime.cgi answers, year in two digits."""
    if not MIN_CLOCK_YEAR <= when.year <= MAX_CLOCK_YEAR:
        raise ValueError(f"the panel clock takes years {MIN_CLOCK_YEAR}-{MAX_CLOCK_YEAR}")
    return {
        "DAY": when.day,
        "MT": when.month,
        "YR": when.year % 100,
        "HR": when.hour,
        "MIN": when.minute,
        "SEC": when.second,
    }


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """One entry of gethistory.cgi. Texts are in the module's language."""

    panel_time: datetime | None  # the panel's own clock, which may be wrong
    description: str  # "CODE"
    category: int  # 0 fault, 1 tamper, 2 alarm, 3 information
    device_type: int  # "DT"
    device: int  # "ID"
    name: str  # "NAME": the device, an input or a user
    user: str  # "USER", empty when none
    source: str  # "FROM" name: where an input or user change came from, empty when none
    sectors: tuple[str, ...]  # "ZONE": sector names

    def as_dict(self) -> dict:
        """For a service response: JSON types only, the panel time without a zone."""
        return {
            "panel_time": self.panel_time.isoformat() if self.panel_time else None,
            "description": self.description,
            "category": self.category,
            "device_type": self.device_type,
            "device": self.device,
            "name": self.name,
            "user": self.user,
            "source": self.source,
            "sectors": list(self.sectors),
        }


def parse_history(data: list | None) -> tuple[HistoryEntry, ...]:
    """Parse the "data" list of gethistory.cgi, keeping the module's order."""
    entries = []
    for item in data or []:
        source = item.get("FROM") or {}
        entries.append(
            HistoryEntry(
                panel_time=panel_time(item.get("DATE")),
                description=str(item.get("CODE", "")).strip(),
                category=int(item.get("CAT", 0)),
                device_type=int(item.get("DT", 0)),
                device=int(item.get("ID", 0)),
                name=str(item.get("NAME", "")).strip(),
                user=str(item.get("USER", "")).strip(),
                source=str(source.get("NAME", "")).strip() if isinstance(source, dict) else "",
                sectors=tuple(str(z).strip() for z in item.get("ZONE") or []),
            )
        )
    return tuple(entries)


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
