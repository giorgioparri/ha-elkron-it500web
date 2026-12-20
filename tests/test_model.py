"""Tests for the IT500WEB data model, run as a plain script.

Fixtures are real panel answers from captures, with input and sector names
replaced by generic ones.
"""

import importlib.util
import sys
from datetime import datetime
from pathlib import Path

MODEL_PATH = Path(__file__).parent.parent / "custom_components" / "elkron_it500web" / "model.py"


def load_model():
    spec = importlib.util.spec_from_file_location("elkron_it500web_model", MODEL_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


model = load_model()

STRUCTURE = {
    "cfgarea": [{"NAME": "", "NID": 0, "PID": []}],
    "cfgoutput": [],
    "cfgsensor": [
        {"NAME": "Input 9 - Front door", "NID": 9, "PID": [1, 3, 4]},
        {"NAME": "Input 13 - Small window", "NID": 13, "PID": [3]},
        {"NAME": "Input 16 - Window", "NID": 16, "PID": [3]},
        {"NAME": "Input 18 - Motion", "NID": 18, "PID": [4]},
        {"NAME": "Input 24 - Garage door", "NID": 24, "PID": [3]},
    ],
    "cfgzone": [
        {"NAME": "Sector 1", "NID": 1, "PID": [0]},
        {"NAME": "Sector 3", "NID": 3, "PID": [0]},
        {"NAME": "Sector 4", "NID": 4, "PID": [0]},
    ],
}

GLOBAL_IDLE = {"A": 1, "F": 1, "I": 0, "O": 0, "X": 0}
GLOBAL_OPEN = {"A": 1, "F": 1, "I": 0, "O": 1, "X": 0}

# Alarm memory on input 18 only.
# Tamper on input 18 (no date), alarm memory on input 13 (with the panel's
# clock, which is wrong on the test panel).
BREAKINGS = [
    {"CAT": 1, "CODE": "Sabotaggio", "DT": 1, "ID": 18, "NAME": "Ingresso 18 - Vol. Camera"},
    {
        "CAT": 2,
        "CODE": "Allarme intrusione",
        "DATE": {"DAY": 27, "HR": 15, "MIN": 53, "MT": 9, "SEC": 20, "YR": 19},
        "DT": 1,
        "ID": 13,
        "NAME": "Ingresso 13 - Fin. Camerina",
    },
]
FAILURES = [{"CAT": 0, "CODE": "Guasto PSTN", "DT": 0, "ID": 0, "NAME": "Centrale - UC"}]

# Input 13 after the alarm: closed again, alarm flag still set.
DETAILED_AFTER_ALARM = {
    "activezone": [],
    "sensorstate": [
        {"A": 1, "ID": 13, "O": 0, "X": 0},
        {"A": 1, "ID": 18, "O": 0, "X": 0},
    ],
    "zonestate": [],
}

DETAILED_IDLE = {
    "activezone": [],
    "sensorstate": [{"A": 1, "ID": 18, "O": 0, "X": 0}],
    "zonestate": [{"A": 1, "ID": 4, "O": 0, "X": 0}],
}

# Input 24 open. The panel reports sector 4 twice, the first entry with the
# open flag of sector 3: zonestate must not be trusted.
DETAILED_DOOR_OPEN = {
    "activezone": [],
    "sensorstate": [
        {"A": 1, "ID": 18, "O": 0, "X": 0},
        {"A": 0, "ID": 24, "O": 1, "X": 0},
    ],
    "zonestate": [
        {"A": 1, "ID": 4, "O": 1, "X": 0},
        {"A": 1, "ID": 4, "O": 0, "X": 0},
    ],
}


def test_structure():
    structure = model.parse_structure(STRUCTURE)
    assert sorted(structure.inputs) == [9, 13, 16, 18, 24]
    assert structure.inputs[16].name == "Input 16 - Window"
    assert structure.inputs[9].sectors == (1, 3, 4)
    assert sorted(structure.sectors) == [1, 3, 4]
    assert structure.sectors[3].name == "Sector 3"


def test_idle_state():
    structure = model.parse_structure(STRUCTURE)
    state = model.parse_states(GLOBAL_IDLE, DETAILED_IDLE, structure)
    assert state.armed_level == 0
    assert state.alarm and state.fault
    assert not state.any_open and not state.any_excluded
    assert state.armed_sectors == frozenset()
    # Inputs missing from sensorstate are at rest.
    assert state.inputs[16] == model.InputState()
    # Without getbreakings.cgi the A flag cannot tell alarm from tamper: alarm.
    assert state.inputs[18] == model.InputState(alarm=True)
    assert sorted(state.inputs) == [9, 13, 16, 18, 24]
    assert state.alarms == () and state.tampers == () and state.faults == ()


def test_door_open():
    structure = model.parse_structure(STRUCTURE)
    state = model.parse_states(GLOBAL_OPEN, DETAILED_DOOR_OPEN, structure)
    assert state.any_open
    assert state.inputs[24].open
    assert not state.inputs[16].open


def test_sectors_from_inputs():
    structure = model.parse_structure(STRUCTURE)
    state = model.parse_states(GLOBAL_OPEN, DETAILED_DOOR_OPEN, structure)
    sector3 = model.sector_state(state, structure, 3)
    sector4 = model.sector_state(state, structure, 4)
    sector1 = model.sector_state(state, structure, 1)
    assert sector3.open and not sector3.alarm  # input 24; zonestate would say alarm
    assert sector4.alarm and not sector4.open  # input 18
    assert not sector1.open and not sector1.alarm


def test_armed_sectors():
    structure = model.parse_structure(STRUCTURE)
    detailed = dict(DETAILED_IDLE, activezone=[1, 3])
    state = model.parse_states(dict(GLOBAL_IDLE, I=1), detailed, structure)
    assert state.armed_level == 1
    assert state.armed_sectors == frozenset({1, 3})


def test_alarm_and_tamper_from_breakings():
    structure = model.parse_structure(STRUCTURE)
    state = model.parse_states(GLOBAL_IDLE, DETAILED_AFTER_ALARM, structure, BREAKINGS, [])
    assert state.inputs[13] == model.InputState(alarm=True)
    assert state.inputs[18] == model.InputState(tamper=True)
    assert [e.device for e in state.alarms] == [13]
    assert [e.device for e in state.tampers] == [18]
    alarm = state.alarms[0]
    assert alarm.device_type == model.DEVICE_INPUT
    assert alarm.description == "Allarme intrusione"
    assert alarm.name == "Ingresso 13 - Fin. Camerina"
    assert alarm.panel_time == datetime(2019, 9, 27, 15, 53, 20)
    assert state.tampers[0].panel_time is None


def test_sectors_split_alarm_and_tamper():
    structure = model.parse_structure(STRUCTURE)
    state = model.parse_states(GLOBAL_IDLE, DETAILED_AFTER_ALARM, structure, BREAKINGS, [])
    sector3 = model.sector_state(state, structure, 3)  # input 13
    sector4 = model.sector_state(state, structure, 4)  # input 18
    assert sector3.alarm and not sector3.tamper
    assert sector4.tamper and not sector4.alarm


def test_faults_from_failures():
    structure = model.parse_structure(STRUCTURE)
    state = model.parse_states(GLOBAL_IDLE, DETAILED_IDLE, structure, [], FAILURES)
    assert len(state.faults) == 1
    fault = state.faults[0]
    assert fault.device_type == model.DEVICE_CONTROL_UNIT
    assert fault.description == "Guasto PSTN"
    assert fault.name == "Centrale - UC"


def test_invalid_panel_date():
    item = dict(BREAKINGS[1], DATE={"DAY": 31, "HR": 0, "MIN": 0, "MT": 2, "SEC": 0, "YR": 19})
    (event,) = model.parse_events([item])
    assert event.panel_time is None


def test_event_keys():
    alarm, tamper = model.parse_events(BREAKINGS)[::-1]
    later = dict(BREAKINGS[1], DATE=dict(BREAKINGS[1]["DATE"], MIN=54))
    (again,) = model.parse_events([later])
    assert alarm.key != tamper.key
    # Same input alarming again before the memory is cleared: a new event.
    assert alarm.key != again.key


def test_armed_mode():
    structure = model.parse_structure(STRUCTURE)
    for active, expected in (([], "disarmed"), ([1, 3], "partial"), ([1, 3, 4], "full")):
        detailed = dict(DETAILED_IDLE, activezone=active)
        state = model.parse_states(GLOBAL_IDLE, detailed, structure)
        assert model.armed_mode(state, structure) == expected, (active, expected)


def test_empty_detailed_states():
    structure = model.parse_structure(STRUCTURE)
    try:
        model.parse_states(GLOBAL_IDLE, None, structure)
    except model.EmptyStatesError:
        return
    raise AssertionError("missing detailed data must raise EmptyStatesError")


def test_unknown_input_ignored():
    structure = model.parse_structure(STRUCTURE)
    detailed = dict(DETAILED_IDLE, sensorstate=[{"A": 0, "ID": 99, "O": 1, "X": 0}])
    state = model.parse_states(GLOBAL_OPEN, detailed, structure)
    assert 99 not in state.inputs


# getctime.cgi on the test panel, its clock back in 2019 (real answer).
CTIME = {"DAY": 7, "HR": 8, "MIN": 27, "MT": 10, "SEC": 16, "YR": 19}

# gethistory.cgi entries (real answers, names generic): a code typed on the web
# page, an alarm reported through an input with its source, an arming with
# its sectors.
HISTORY = [
    {
        "AREA": [],
        "CAT": 3,
        "CODE": "Codice valido",
        "DATE": {"DAY": 7, "HR": 8, "MIN": 27, "MT": 10, "SEC": 15, "YR": 19},
        "DT": 15,
        "ID": 0,
        "NAME": "Web-server - elkron",
        "USER": "Utente 1 - MASTER",
        "ZONE": [],
    },
    {
        "AREA": [],
        "CAT": 2,
        "CODE": "Allarme intrusione",
        "DATE": {"DAY": 2, "HR": 19, "MIN": 14, "MT": 1, "SEC": 12, "YR": 25},
        "DT": 1,
        "FROM": {"DT": 4, "ID": 1, "NAME": "Reader 1 - Front"},
        "ID": 12,
        "NAME": "Input 12 - Kitchen",
        "ZONE": ["Sector 2"],
    },
    {
        "AREA": [],
        "CAT": 3,
        "CODE": "Attivazione impianto",
        "DATE": {"DAY": 3, "HR": 19, "MIN": 32, "MT": 1, "SEC": 37, "YR": 25},
        "DT": 4,
        "ID": 2,
        "NAME": "Reader 2 - Garage",
        "USER": "Key 3",
        "ZONE": ["Sector 3", "Sector 4"],
    },
]


def test_panel_clock():
    assert model.panel_time(CTIME) == datetime(2019, 10, 7, 8, 27, 16)
    assert model.panel_time(None) is None
    assert model.panel_time(dict(CTIME, MT=13)) is None


def test_clock_body():
    body = model.clock_body(datetime(2026, 12, 18, 9, 5, 3))
    assert body == {"DAY": 18, "MT": 12, "YR": 26, "HR": 9, "MIN": 5, "SEC": 3}
    # What setctime sends is what getctime reads back.
    assert model.panel_time(body) == datetime(2026, 12, 18, 9, 5, 3)


def test_clock_body_rejects_out_of_range_years():
    for year in (2009, 2100):
        try:
            model.clock_body(datetime(year, 1, 1))
        except ValueError:
            continue
        raise AssertionError(f"year {year} must be refused")


def test_history():
    entries = model.parse_history(HISTORY)
    assert len(entries) == 3
    code, alarm, arming = entries
    assert code.panel_time == datetime(2019, 10, 7, 8, 27, 15)
    assert code.description == "Codice valido" and code.category == 3
    assert code.user == "Utente 1 - MASTER" and code.source == "" and code.sectors == ()
    assert alarm.category == 2 and alarm.device == 12 and alarm.device_type == 1
    assert alarm.source == "Reader 1 - Front" and alarm.user == ""
    assert arming.sectors == ("Sector 3", "Sector 4")


def test_history_as_dict():
    (entry,) = model.parse_history(HISTORY[1:2])
    assert entry.as_dict() == {
        "panel_time": "2025-01-02T19:14:12",
        "description": "Allarme intrusione",
        "category": 2,
        "device_type": 1,
        "device": 12,
        "name": "Input 12 - Kitchen",
        "user": "",
        "source": "Reader 1 - Front",
        "sectors": ["Sector 2"],
    }
    (undated,) = model.parse_history([dict(HISTORY[0], DATE=None)])
    assert undated.as_dict()["panel_time"] is None


def test_history_empty():
    assert model.parse_history(None) == ()
    assert model.parse_history([]) == ()


# Arming and isolation. exsensor lists the inputs that can be isolated; the
# real panel lists them all, here input 18 is left out to test the filter.
STRUCTURE_EXSENSOR = dict(
    STRUCTURE,
    exsensor=[item for item in STRUCTURE["cfgsensor"] if item["NID"] != 18],
)


def state_with(armed=(), open_=(), excluded=()):
    """A panel state with these sectors armed and these inputs open or isolated."""
    structure = model.parse_structure(STRUCTURE)
    numbers = sorted(set(open_) | set(excluded))
    detailed = {
        "activezone": list(armed),
        "sensorstate": [
            {"A": 0, "ID": n, "O": int(n in open_), "X": int(n in excluded)} for n in numbers
        ],
    }
    return model.parse_states(dict(GLOBAL_IDLE, I=1 if armed else 0), detailed, structure)


def test_excludable_inputs():
    assert model.parse_structure(STRUCTURE_EXSENSOR).excludable == frozenset({9, 13, 16, 24})
    # Without exsensor the module does not say: no input is refused.
    assert model.parse_structure(STRUCTURE).excludable is None


def test_not_excludable():
    structure = model.parse_structure(STRUCTURE_EXSENSOR)
    assert model.not_excludable(structure, [13, 24]) == ()
    assert model.not_excludable(structure, [24, 18, 99]) == (18, 99)
    # Unknown inputs are refused even when exsensor is missing.
    assert model.not_excludable(model.parse_structure(STRUCTURE), [13, 99]) == (99,)


def test_default_sector_class():
    structure = model.parse_structure(STRUCTURE)
    types = {9: "door", 13: "window", 16: "window", 18: "motion", 24: "garage_door"}
    assert model.default_sector_class(structure, 3, types) == "opening"  # 9, 13, 16, 24
    assert model.default_sector_class(structure, 4, types) == "safety"  # 9 and 18
    motion_only = model.parse_structure(
        dict(STRUCTURE, cfgsensor=[{"NAME": "M", "NID": 18, "PID": [4]}])
    )
    assert model.default_sector_class(motion_only, 4, types) == "motion"
    # Inputs with no type chosen count as contacts, the integration's default.
    assert model.default_sector_class(structure, 1, {}) == "opening"
    # A sector with no inputs.
    assert model.default_sector_class(motion_only, 1, types) == "safety"


def test_sectors_to_arm():
    structure = model.parse_structure(STRUCTURE)
    assert model.sectors_to_arm(state_with(), structure, {1, 3}) == frozenset({1, 3})
    # Already armed sectors are not sent again.
    assert model.sectors_to_arm(state_with(armed=[1]), structure, {1, 3, 4}) == frozenset({3, 4})
    assert model.sectors_to_arm(state_with(armed=[1, 3]), structure, {1, 3}) == frozenset()


def test_sectors_to_arm_never_disarms():
    structure = model.parse_structure(STRUCTURE)
    try:
        model.sectors_to_arm(state_with(armed=[1, 4]), structure, {1, 3})
    except model.WouldDisarmError as err:
        assert err.sectors == (4,)
    else:
        raise AssertionError("arming must not drop an armed sector")


def test_sectors_to_arm_rejects_unknown_or_empty():
    structure = model.parse_structure(STRUCTURE)
    for target in (set(), {2}, {1, 2}):
        try:
            model.sectors_to_arm(state_with(), structure, target)
        except ValueError:
            continue
        raise AssertionError(f"sectors {target} must be refused")


def test_open_inputs():
    structure = model.parse_structure(STRUCTURE)
    state = state_with(open_=[13, 18, 24], excluded=[24])
    # 24 is open but isolated, 18 is in another sector.
    assert model.open_inputs(state, structure, {3}) == (13,)
    assert model.open_inputs(state, structure, {3, 4}) == (13, 18)
    assert model.open_inputs(state, structure, {1}) == ()


def test_arming_mode():
    structure = model.parse_structure(STRUCTURE)
    modes = {"home": frozenset({1, 3}), "night": frozenset({1})}
    cases = (([], "disarmed"), ([1, 3], "home"), ([1], "night"), ([3], "custom"))
    for armed, expected in cases + (([1, 3, 4], "away"),):
        assert model.arming_mode(state_with(armed=armed), structure, modes) == expected, armed
    # A mode set to every sector still reads as away.
    assert model.arming_mode(state_with(armed=[1, 3, 4]), structure, {"home": {1, 3, 4}}) == "away"
    assert model.arming_mode(state_with(armed=[1]), structure, {}) == "custom"


def test_armed_sectors_of_inputs():
    structure = model.parse_structure(STRUCTURE)
    state = state_with(armed=[1])
    # Input 9 is in sectors 1, 3 and 4, of which 1 is armed.
    assert model.armed_sectors_of(state, structure, [9, 13]) == (1,)
    assert model.armed_sectors_of(state, structure, [13, 18]) == ()


# getenable.cgi on the real module (20 Dec 2026), key names replaced; users 2-30
# answer with a padded "..." name, here only three of them.
ENABLES = {
    "keys": [
        {"ID": 2, "NAME": "Key two", "ON": 1},
        {"ID": 1, "NAME": "Key one", "ON": 1},
        {"ID": 5, "NAME": "Key five", "ON": 0},
    ],
    "locsupp": 0,
    "remsupp": 1,
    "remswoff": 0,
    "users": [
        {"ID": 2, "NAME": "...                     ", "ON": 0},
        {"ID": 3, "NAME": "...                     ", "ON": 1},
        {"ID": 4, "NAME": "Cleaner", "ON": 0},
    ],
}
# getcontacts.cgi on the real module, addresses replaced. Numbers repeat across types.
CONTACTS = [
    {
        "data": "someone@example.com",
        "event": ["Attivazione impianto", "Allarme intrusione"],
        "id": 1,
        "type": 1,
        "zone": [],
    },
    {
        "data": "3290000023",
        "event": ["Allarme intrusione", "Guasto"],
        "id": 1,
        "type": 4,
        "zone": [1, 2, 3, 4, 5, 6, 7, 8],
    },
    {"data": "3380000013", "event": ["Sabotaggio"], "id": 2, "type": 4, "zone": [1, 2]},
]
# concheck.cgi on the real module.
CONCHECK = {
    "checkSMPT": [{"info": "someone@example.com", "result": True}],
    "checkVPN": {"info": "", "result": True},
    "checkWAN": {"info": "", "result": True},
}


def test_parse_enables():
    enables = model.parse_enables(ENABLES)
    assert [k.number for k in enables.keys] == [1, 2, 5]
    assert enables.keys[2] == model.EnableItem(5, "Key five", False)
    assert enables.users[0] == model.EnableItem(2, "", False)
    assert enables.users[1].enabled and enables.users[2].name == "Cleaner"
    assert enables.remote_access and not enables.remote_disarm
    result = enables.as_dict()
    assert set(result) == {"keys", "users", "remote_access", "remote_disarm"}
    assert result["keys"][0] == {"number": 1, "name": "Key one", "enabled": True}
    assert model.parse_enables(None) == model.Enables((), (), False, False)


def test_unknown_enable_items():
    enables = model.parse_enables(ENABLES)
    assert model.unknown_enable_items(enables, [1, 5], [3]) == ((), ())
    assert model.unknown_enable_items(enables, [1, 9], [1, 4]) == ((9,), (1,))


def test_parse_contacts():
    contacts = model.parse_contacts(CONTACTS)
    assert [(c.kind, c.number) for c in contacts] == [("email", 1), ("voice", 1), ("voice", 2)]
    assert contacts[1].sectors == (1, 2, 3, 4, 5, 6, 7, 8)
    assert contacts[0].raw == CONTACTS[0]
    assert contacts[0].as_dict() == {
        "kind": "email",
        "type": 1,
        "number": 1,
        "address": "someone@example.com",
        "events": ["Attivazione impianto", "Allarme intrusione"],
        "sectors": [],
    }
    assert model.contact_kind(2) == "sms"
    assert model.find_contact(contacts, "voice", 1) is contacts[1]
    assert model.find_contact(contacts, "email", 2) is None
    assert model.find_contact(contacts, "sms", 1) is None


def test_same_address():
    email, voice, _ = model.parse_contacts(CONTACTS)
    assert email.same_address(" Someone@Example.com ")
    assert not email.same_address("some.one@example.com")
    assert voice.same_address("329 000 0023")
    assert not voice.same_address("3290000024")


def test_clean_address():
    assert model.clean_address("email", " a.b@example.com ") == "a.b@example.com"
    assert model.clean_address("voice", "+39 329 000 0023") == "+393290000023"
    assert model.clean_address("sms", "<3290000023>") == "3290000023"
    # Refused as the web page refuses them, plus non-digits in a number.
    for kind, value in (
        ("email", "a+b@example.com"),
        ("email", "no-at-sign"),
        ("email", "a@example.c"),
        ("voice", "329-000"),
        ("voice", "1" * 28),
        ("sms", ""),
    ):
        try:
            model.clean_address(kind, value)
        except ValueError:
            continue
        raise AssertionError(f"{kind} {value!r} accepted")
    assert model.clean_address("voice", "+" + "1" * 27) == "+" + "1" * 27


def test_parse_connection_test():
    result = model.parse_connection_test(CONCHECK)
    assert result == model.ConnectionTest(True, True, (("someone@example.com", True),))
    assert result.as_dict() == {
        "internet": True,
        "vpn": True,
        "emails": [{"address": "someone@example.com", "sent": True}],
    }
    failed = model.parse_connection_test({"checkWAN": {"result": False}, "checkSMPT": []})
    assert failed == model.ConnectionTest(False, False, ())


def main():
    tests = [(name, fn) for name, fn in globals().items() if name.startswith("test_")]
    failed = 0
    for name, fn in tests:
        try:
            fn()
        except Exception as err:  # noqa: BLE001 - report every failing test
            failed += 1
            print(f"FAIL {name}: {err!r}")
        else:
            print(f"ok   {name}")
    print(f"{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
