"""Data model of the IT500WEB web API.

Pure functions, no Home Assistant imports: they turn the JSON answers of
plantstructure.cgi, globalstates.cgi, detailedstates.cgi, getbreakings.cgi,
getfailures.cgi, getctime.cgi, gethistory.cgi, getenable.cgi, getcontacts.cgi
and concheck.cgi into typed data, and build the body of setctime.cgi and the
checks of a contact address. The rest decides what arming and isolation send:
which sectors are still to arm, which inputs are open, which can be isolated.

The A flag of globalstates and sensorstate is set both by an alarm memory and
by a tamper: only getbreakings.cgi tells them apart, by category.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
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
    # Inputs that may be isolated ("exsensor"); None when the module does not say.
    excludable: frozenset[int] | None = None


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
    exsensor = data.get("exsensor")
    excludable = (
        frozenset(int(item["NID"]) for item in exsensor) if isinstance(exsensor, list) else None
    )
    return PlantStructure(inputs=inputs, sectors=sectors, excludable=excludable)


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


# Binary sensor device classes for a sector, as the inputs' types suggest.
MOTION = "motion"
SECTOR_OPENING = "opening"
SECTOR_MIXED = "safety"


class WouldDisarmError(Exception):
    """Arming these sectors would mean disarming others first."""

    def __init__(self, sectors: tuple[int, ...]) -> None:
        super().__init__(f"sectors {list(sectors)} are armed and not in the request")
        self.sectors = sectors


def not_excludable(structure: PlantStructure, inputs: Iterable[int]) -> tuple[int, ...]:
    """The inputs that cannot be isolated: unknown, or left out of exsensor."""
    allowed = structure.excludable if structure.excludable is not None else structure.inputs
    return tuple(sorted({n for n in inputs if n not in structure.inputs or n not in allowed}))


def default_sector_class(
    structure: PlantStructure, sector: int, input_types: Mapping[int, str]
) -> str:
    """Motion when all inputs of the sector are motion sensors, opening when none is.

    A mixed sector, or one with no inputs, gets safety ("unsafe" / "safe").
    Inputs with no type chosen count as contacts, the integration's default.
    """
    types = {
        input_types.get(number) == MOTION
        for number, item in structure.inputs.items()
        if sector in item.sectors
    }
    if types == {True}:
        return MOTION
    if types == {False}:
        return SECTOR_OPENING
    return SECTOR_MIXED


def sectors_to_arm(
    state: PanelState, structure: PlantStructure, target: Iterable[int]
) -> frozenset[int]:
    """The sectors of target still to arm. Arming only adds sectors, never removes one.

    Raises ValueError for an empty target or unknown sectors, WouldDisarmError
    when sectors outside target are armed.
    """
    wanted = frozenset(target)
    if not wanted:
        raise ValueError("no sectors to arm")
    unknown = wanted - set(structure.sectors)
    if unknown:
        raise ValueError(f"unknown sectors {sorted(unknown)}")
    armed = state.armed_sectors & set(structure.sectors)
    extra = armed - wanted
    if extra:
        raise WouldDisarmError(tuple(sorted(extra)))
    return wanted - armed


def open_inputs(
    state: PanelState, structure: PlantStructure, sectors: Iterable[int]
) -> tuple[int, ...]:
    """Inputs of these sectors that are open and not isolated."""
    wanted = set(sectors)
    return tuple(
        number
        for number, item in sorted(structure.inputs.items())
        if wanted & set(item.sectors)
        and state.inputs.get(number, REST).open
        and not state.inputs.get(number, REST).excluded
    )


def arming_mode(
    state: PanelState, structure: PlantStructure, modes: Mapping[str, Iterable[int]]
) -> str:
    """disarmed, away (all sectors), the first mode whose sectors match, or custom."""
    all_sectors = frozenset(structure.sectors)
    armed = state.armed_sectors & all_sectors
    if not armed:
        return "disarmed"
    if armed == all_sectors:
        return "away"
    for name, sectors in modes.items():
        if frozenset(sectors) == armed:
            return name
    return "custom"


def armed_sectors_of(
    state: PanelState, structure: PlantStructure, inputs: Iterable[int]
) -> tuple[int, ...]:
    """Armed sectors that these inputs belong to."""
    sectors = {
        sector
        for number in inputs
        if number in structure.inputs
        for sector in structure.inputs[number].sectors
    }
    return tuple(sorted(sectors & state.armed_sectors))


# getenable.cgi / setenable.cgi / clearenable.cgi "general" names.
TECHNICIAN = "locsupp"  # revoked by the panel as soon as any user code or key is used
REMOTE_ACCESS = "remsupp"  # remote maintenance by the installer; read only here
REMOTE_DISARM = "remswoff"  # disarming from a distance, e.g. the GSM voice menu


@dataclass(frozen=True, slots=True)
class EnableItem:
    """A key or a user code of getenable.cgi."""

    number: int  # "ID": key 1-n, user 2-30 (user 1 is the master, always enabled)
    name: str  # "NAME", empty for an unnamed user ("...")
    enabled: bool  # "ON"


@dataclass(frozen=True, slots=True)
class Enables:
    """getenable.cgi, read on the enables page (after section.cgi {"sid": 1})."""

    keys: tuple[EnableItem, ...]
    users: tuple[EnableItem, ...]
    remote_access: bool
    remote_disarm: bool

    def as_dict(self) -> dict:
        """For a service response. The technician enable is left out: the code
        sent to read this revoked it."""
        return {
            "keys": [{"number": k.number, "name": k.name, "enabled": k.enabled} for k in self.keys],
            "users": [
                {"number": u.number, "name": u.name, "enabled": u.enabled} for u in self.users
            ],
            "remote_access": self.remote_access,
            "remote_disarm": self.remote_disarm,
        }


def _enable_items(items: list | None) -> tuple[EnableItem, ...]:
    out = []
    for item in items or []:
        name = str(item.get("NAME", "")).strip()
        out.append(
            EnableItem(
                number=int(item.get("ID", 0)),
                name="" if name == "..." else name,
                enabled=bool(item.get("ON")),
            )
        )
    return tuple(sorted(out, key=lambda item: item.number))


def parse_enables(data: dict | None) -> Enables:
    data = data or {}
    return Enables(
        keys=_enable_items(data.get("keys")),
        users=_enable_items(data.get("users")),
        remote_access=bool(data.get(REMOTE_ACCESS)),
        remote_disarm=bool(data.get(REMOTE_DISARM)),
    )


def unknown_enable_items(
    enables: Enables, keys: Iterable[int], users: Iterable[int]
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Key and user numbers the panel does not list."""
    known_keys = {k.number for k in enables.keys}
    known_users = {u.number for u in enables.users}
    return (
        tuple(sorted(set(keys) - known_keys)),
        tuple(sorted(set(users) - known_users)),
    )


# getcontacts.cgi "type": 1 email, 4 voice call, any other an SMS number.
CONTACT_EMAIL = "email"
CONTACT_VOICE = "voice"
CONTACT_SMS = "sms"
CONTACT_KINDS = (CONTACT_EMAIL, CONTACT_VOICE, CONTACT_SMS)
TYPE_EMAIL = 1
TYPE_VOICE = 4

# The web page's own email check (ContactView), and its 28-character number field;
# a number here is also limited to digits with an optional leading +.
EMAIL_PATTERN = re.compile(
    r"^[0-9a-zA-Z][-._a-zA-Z0-9]*@([0-9a-zA-Z][-._0-9a-zA-Z]*\.)+[a-zA-Z]{2,4}$"
)
PHONE_PATTERN = re.compile(r"^\+?[0-9]{1,27}$")


def contact_kind(type_code: int) -> str:
    if type_code == TYPE_EMAIL:
        return CONTACT_EMAIL
    if type_code == TYPE_VOICE:
        return CONTACT_VOICE
    return CONTACT_SMS


@dataclass(frozen=True, slots=True)
class Contact:
    """One entry of getcontacts.cgi. A contact is its kind and number together:
    numbers repeat across kinds."""

    kind: str  # email, voice or sms
    type_code: int  # "type"
    number: int  # "id"
    address: str  # "data": the email address or the phone number
    events: tuple[str, ...]  # "event": in the module's language
    sectors: tuple[int, ...]  # "zone"
    raw: dict = field(compare=False, repr=False)  # as read: sent back whole, as the page does

    def as_dict(self) -> dict:
        return {
            "kind": self.kind,
            "type": self.type_code,
            "number": self.number,
            "address": self.address,
            "events": list(self.events),
            "sectors": list(self.sectors),
        }

    def same_address(self, address: str) -> bool:
        """Emails compare without case; numbers as typed, spaces ignored."""
        if self.kind == CONTACT_EMAIL:
            return self.address.strip().lower() == address.strip().lower()
        return self.address.replace(" ", "") == address.replace(" ", "")


def parse_contacts(data: list | None) -> tuple[Contact, ...]:
    contacts = []
    for item in data or []:
        type_code = int(item.get("type", 0))
        contacts.append(
            Contact(
                kind=contact_kind(type_code),
                type_code=type_code,
                number=int(item.get("id", 0)),
                address=str(item.get("data", "")),
                events=tuple(str(e).strip() for e in item.get("event") or []),
                sectors=tuple(int(z) for z in item.get("zone") or []),
                raw=dict(item),
            )
        )
    return tuple(contacts)


def find_contact(contacts: Iterable[Contact], kind: str, number: int) -> Contact | None:
    for contact in contacts:
        if contact.kind == kind and contact.number == number:
            return contact
    return None


def clean_address(kind: str, address: str) -> str:
    """The address as the panel should get it; ValueError when the page would refuse it."""
    value = address.replace("<", "").replace(">", "").strip()
    if kind == CONTACT_EMAIL:
        if not EMAIL_PATTERN.match(value):
            raise ValueError("not a valid email address")
        return value
    value = value.replace(" ", "")
    if not PHONE_PATTERN.match(value):
        raise ValueError("not a valid phone number")
    return value


@dataclass(frozen=True, slots=True)
class ConnectionTest:
    """concheck.cgi: internet, VPN, and a test email to each configured address."""

    internet: bool  # checkWAN
    vpn: bool  # checkVPN
    emails: tuple[tuple[str, bool], ...]  # checkSMPT (sic): (address, sent)

    def as_dict(self) -> dict:
        return {
            "internet": self.internet,
            "vpn": self.vpn,
            "emails": [{"address": a, "sent": sent} for a, sent in self.emails],
        }


def parse_connection_test(data: dict | None) -> ConnectionTest:
    data = data or {}
    return ConnectionTest(
        internet=bool((data.get("checkWAN") or {}).get("result")),
        vpn=bool((data.get("checkVPN") or {}).get("result")),
        emails=tuple(
            (str(item.get("info", "")), bool(item.get("result")))
            for item in data.get("checkSMPT") or []
            if isinstance(item, dict)
        ),
    )
