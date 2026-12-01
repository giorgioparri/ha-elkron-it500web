"""Data model of the IT500WEB web API.

Pure functions, no Home Assistant imports: they turn the JSON answers of
plantstructure.cgi, globalstates.cgi and detailedstates.cgi into typed data.
"""

from __future__ import annotations

from dataclasses import dataclass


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
    alarm: bool = False
    excluded: bool = False


REST = InputState()


@dataclass(frozen=True, slots=True)
class PanelState:
    armed_level: int  # globalstates "I": 0 disarmed, 1 partly armed, 2 fully armed
    alarm: bool  # "A"
    fault: bool  # "F"
    any_open: bool  # "O"
    any_excluded: bool  # "X"
    armed_sectors: frozenset[int]
    inputs: dict[int, InputState]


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


def parse_states(
    global_data: dict, detailed_data: dict | None, structure: PlantStructure
) -> PanelState:
    """Parse the "data" objects of globalstates.cgi and detailedstates.cgi.

    sensorstate lists only inputs with a non-zero flag: every other input of
    the structure is at rest. Inputs unknown to the structure are ignored.
    """
    if not detailed_data:
        raise EmptyStatesError("detailedstates.cgi returned no data")
    inputs = dict.fromkeys(structure.inputs, REST)
    for item in detailed_data.get("sensorstate", []):
        number = int(item["ID"])
        if number in inputs:
            inputs[number] = InputState(
                open=bool(item.get("O")),
                alarm=bool(item.get("A")),
                excluded=bool(item.get("X")),
            )
    return PanelState(
        armed_level=int(global_data.get("I", 0)),
        alarm=bool(global_data.get("A")),
        fault=bool(global_data.get("F")),
        any_open=bool(global_data.get("O")),
        any_excluded=bool(global_data.get("X")),
        armed_sectors=frozenset(int(z) for z in detailed_data.get("activezone", [])),
        inputs=inputs,
    )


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
    )
