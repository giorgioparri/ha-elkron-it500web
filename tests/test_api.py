"""Tests for the IT500WEB HTTP client against a fake panel, run as a plain script.

The fake panel reproduces what the captures and the DS9 tests showed:
- a cookie-less GET /sys/info.cgi hands out a TRACKID and reports sesstate;
- only one session at a time: a second login gets NAK;
- /spweco/* and /sys/netinfo.cgi answer 404 without a valid session;
- logout needs a request body (lighttpd refuses a POST without one);
- the states are refreshed from the panel only while a session is open: too
  soon after the login detailedstates answers NAK and globalstates returns the
  snapshot of the previous session;
- an idle session is dropped after a timeout; only /user/refresh.cgi resets it;
- while the module restarts, info.cgi answers HTTP 503;
- getbreakings.cgi lists alarm memories (CAT 2) and tampers (CAT 1),
  getfailures.cgi lists faults: the web page reads them, so do we, but only
  when globalstates flags A or F;
- the user code, posted as JSON to access.cgi, raises the session from
  authlevel 1 to 4 until logout; a wrong code answers NAK with INHIBIT;
- getctime/setctime/gethistory answer 404 below that level, with the session
  still valid: /user/info.cgi tells the two apart;
- gethistory is slow; the web page refreshes the session while it waits;
- activate/deactivate (sectors) and exclude/include (inputs) need authlevel 2
  and answer ACK after about 1.5 s; the panel answers NAK when it refuses;
- arming a sector with auto-inhibition isolates its open inputs, and
  disarming it brings them back; an input isolated by hand stays isolated;
- right after an input is isolated, one or two detailedstates answers show it
  open and in alarm;
- for about a second after a command, a session opened right after it gets
  NAK from detailedstates even though its first read answered;
- the enables page (level 4): getenable answers NAK until section.cgi
  {"sid": 1} in the session; setenable/clearenable take general, users and
  keys lists; the technician enable (locsupp) is revoked by the next code;
- the contacts (level 4): setcontacts mode 0 replaces a contact, matched by
  type and id, mode -1 deletes it; ids repeat across types;
- concheck answers at level 1, after a while: the mail server is involved;
- a code other than the master's raises the session to level 2 only.
"""

import asyncio
import hashlib
import importlib.util
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from aiohttp import ClientSession, DummyCookieJar, web

PACKAGE = Path(__file__).parent.parent / "custom_components" / "elkron_it500web"


def load(name):
    spec = importlib.util.spec_from_file_location(f"elkron_it500web.{name}", PACKAGE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# api.py imports .model: register a parent package so the relative import resolves.
pkg_spec = importlib.util.spec_from_loader("elkron_it500web", loader=None, is_package=True)
pkg = importlib.util.module_from_spec(pkg_spec)
pkg.__path__ = [str(PACKAGE)]
sys.modules["elkron_it500web"] = pkg
model = load("model")
api = load("api")

USER = "tester"
PASSWORD = "Secret123"

STRUCTURE = {
    "cfgarea": [{"NAME": "", "NID": 0, "PID": []}],
    "cfgoutput": [],
    "cfgsensor": [
        {"NAME": "Input 18 - Motion", "NID": 18, "PID": [4]},
        {"NAME": "Input 24 - Garage door", "NID": 24, "PID": [3]},
    ],
    "cfgzone": [
        {"NAME": "Sector 3", "NID": 3, "PID": [0]},
        {"NAME": "Sector 4", "NID": 4, "PID": [0]},
    ],
}
GLOBAL = {"A": 1, "F": 1, "I": 0, "O": 1, "X": 0}
# What globalstates returns too soon after the login: the last session's states.
STALE_GLOBAL = {"A": 0, "F": 0, "I": 0, "O": 0, "X": 0}
DETAILED = {
    "activezone": [],
    "sensorstate": [{"A": 1, "ID": 18, "O": 0, "X": 0}, {"A": 0, "ID": 24, "O": 1, "X": 0}],
    "zonestate": [],
}
# Input 18 flagged A because of a tamper, not an alarm (real answers, 8 Dec 2026).
BREAKINGS = [{"CAT": 1, "CODE": "Sabotaggio", "DT": 1, "ID": 18, "NAME": "Input 18 - Motion"}]
FAILURES = [{"CAT": 0, "CODE": "Guasto PSTN", "DT": 0, "ID": 0, "NAME": "Centrale - UC"}]
CODE = "135790"
USER_CODE = "246802"  # a user code: level 2, no enables or contacts
CLOCK = {"DAY": 7, "HR": 8, "MIN": 27, "MT": 10, "SEC": 16, "YR": 19}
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
    }
]


# getenable.cgi as the real module answers it (20 Dec 2026), names replaced.
ENABLES = {
    "keys": [{"ID": n, "NAME": f"Key {n}", "ON": 1} for n in range(1, 6)],
    "locsupp": 0,
    "remsupp": 1,
    "remswoff": 0,
    "users": [{"ID": n, "NAME": "...                     ", "ON": 0} for n in range(2, 31)],
}
CONTACTS = [
    {
        "data": "someone@example.com",
        "event": ["Allarme intrusione"],
        "id": 1,
        "type": 1,
        "zone": [],
    },
    {"data": "3290000023", "event": ["Guasto"], "id": 1, "type": 4, "zone": [1, 2]},
    {"data": "3380000013", "event": ["Sabotaggio"], "id": 2, "type": 4, "zone": [1, 2]},
]
CONCHECK = {
    "checkSMPT": [{"info": "someone@example.com", "result": True}],
    "checkVPN": {"info": "", "result": True},
    "checkWAN": {"info": "", "result": True},
}


def ack(title, data=None):
    body = {"result": "ACK", "title": title}
    if data is not None:
        body["data"] = data
    return web.json_response(body)


def nak(title):
    return web.json_response({"result": "NAK", "title": title})


class FakePanel:
    def __init__(self):
        self.tokens = 0
        self.token = None  # last TRACKID handed out
        self.session = None  # TRACKID of the logged-in client
        self.calls = []
        self.empty_detailed = 0  # answer detailedstates with null data this many times
        self.structure_reads = 0
        self.fail_globalstates = False
        self.settle = 0.0  # seconds after the login before the states are fresh
        self.unavailable = False  # answer info.cgi with 503, as while restarting
        self.global_data = GLOBAL
        self.detailed_data = DETAILED
        self.logout_at = None
        self.idle_timeout = None  # seconds without refresh.cgi before the session drops
        self.login_at = 0.0
        self.refreshed_at = 0.0
        self.level = -1  # authlevel of the session
        self.clock = dict(CLOCK)
        self.history_delay = 0.0
        # Hours the panel moves its own clock right after each setctime, as its
        # automatic daylight saving does when a write crosses a change of season.
        self.season_shifts = []
        self.content_types = {}  # path -> Content-Type of the last POST
        # Arming and isolation.
        self.armed = set()
        self.excluded_by_hand = set()
        self.excluded_auto = set()
        self.auto_inhibit = {3}  # sectors programmed with auto-inhibition
        self.command_delay = 0.0  # the real module takes about 1.5 s
        self.refuse_commands = False  # answer NAK, as a panel refusing the command
        self.glitch_reads = 0  # detailedstates answers left showing the glitch
        self.glitch_inputs = set()
        self.commands = []  # (path, body) of every command received
        self.nak_reads = 0  # detailedstates answers NAK this many times, session fresh
        # Enables, contacts, connection test.
        self.enables = json.loads(json.dumps(ENABLES))
        self.enables_page = False  # section.cgi {"sid": 1} sent in this session
        self.contacts = json.loads(json.dumps(CONTACTS))
        self.concheck_delay = 0.0
        self.settings = []  # (path, body) of every enables or contacts change

    def expire(self):
        if (
            self.session is not None
            and self.idle_timeout is not None
            and time.monotonic() - self.refreshed_at > self.idle_timeout
        ):
            self.session = None

    def fresh(self):
        return time.monotonic() - self.login_at >= self.settle

    def cookie(self, request):
        return request.cookies.get("TRACKID")

    def authorised(self, request):
        self.expire()
        return self.session is not None and self.cookie(request) == self.session

    def leveled(self, request, level):
        """A page at this level: 404 without a session or below it, as the module does."""
        if not self.authorised(request) or self.level < level:
            raise web.HTTPNotFound()

    async def user_info(self, request):
        self.calls.append("user_info")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        return ack("/user/info.cgi", {"authlevel": self.level})

    async def access(self, request):
        self.calls.append("access")
        self.content_types["access"] = request.headers.get("Content-Type")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        sent = json.loads(await request.text())
        if sent == {"code": USER_CODE}:
            self.level = 2
            return ack("/spweco/access.cgi", {"authlevel": 2, "userid": 3, "username": "USER"})
        if sent != {"code": CODE}:
            return web.json_response(
                {
                    "result": "NAK",
                    "title": "/spweco/access.cgi",
                    "info": {"state": "INHIBIT", "time": 60},
                }
            )
        self.level = 4
        self.enables["locsupp"] = 0  # any code revokes the technician enable
        return ack("/spweco/access.cgi", {"authlevel": 4, "userid": 2, "username": "MASTER"})

    async def get_clock(self, request):
        self.calls.append("getctime")
        self.leveled(request, 4)
        return ack("/spweco/getctime.cgi", self.clock)

    async def set_clock(self, request):
        self.calls.append("setctime")
        self.content_types["setctime"] = request.headers.get("Content-Type")
        self.leveled(request, 4)
        self.clock = json.loads(await request.text())
        if self.season_shifts:
            shifted = model.panel_time(self.clock) + timedelta(hours=self.season_shifts.pop(0))
            self.clock = model.clock_body(shifted)
        return ack("/spweco/setctime.cgi")

    async def history(self, request):
        self.calls.append("gethistory")
        self.content_types["gethistory"] = request.headers.get("Content-Type")
        self.leveled(request, 2)
        self.history_body = json.loads(await request.text())
        await asyncio.sleep(self.history_delay)
        return ack("/spweco/gethistory.cgi", HISTORY)

    def apply(self):
        """Rewrite the states after a command, keeping the open and alarm flags."""
        excluded = self.excluded_by_hand | self.excluded_auto
        flags = {int(item["ID"]): dict(item) for item in self.detailed_data.get("sensorstate", [])}
        for number in excluded | set(flags):
            item = flags.setdefault(number, {"A": 0, "ID": number, "O": 0, "X": 0})
            item["X"] = int(number in excluded)
        self.detailed_data = dict(
            self.detailed_data,
            activezone=sorted(self.armed),
            sensorstate=[flags[n] for n in sorted(flags)],
        )
        self.global_data = dict(
            self.global_data,
            I=0 if not self.armed else 2 if self.armed >= {3, 4} else 1,
            X=int(bool(excluded)),
        )

    def open_inputs(self):
        return {
            int(item["ID"]) for item in self.detailed_data.get("sensorstate", []) if item.get("O")
        }

    def sector_inputs(self, sectors):
        return {int(item["NID"]) for item in STRUCTURE["cfgsensor"] if set(item["PID"]) & sectors}

    async def command(self, request, path, key):
        self.calls.append(path)
        self.content_types[path] = request.headers.get("Content-Type")
        self.leveled(request, 2)
        body = json.loads(await request.text())
        self.commands.append((path, body))
        await asyncio.sleep(self.command_delay)
        if self.refuse_commands:
            return nak(f"/spweco/{path}.cgi")
        numbers = set(body[key])
        if path == "activate":
            self.armed |= numbers
            auto = numbers & self.auto_inhibit
            isolated = self.sector_inputs(auto) & self.open_inputs() - self.excluded_by_hand
            self.excluded_auto |= isolated
        elif path == "deactivate":
            self.armed -= numbers
            self.excluded_auto -= self.sector_inputs(numbers)
            isolated = set()
        elif path == "exclude":
            isolated = numbers - self.excluded_by_hand - self.excluded_auto
            self.excluded_by_hand |= numbers
        else:
            self.excluded_by_hand -= numbers
            self.excluded_auto -= numbers
            isolated = set()
        if isolated:
            self.glitch_reads, self.glitch_inputs = 2, isolated
        self.apply()
        return ack(f"/spweco/{path}.cgi")

    async def activate(self, request):
        return await self.command(request, "activate", "zone")

    async def deactivate(self, request):
        return await self.command(request, "deactivate", "zone")

    async def exclude(self, request):
        return await self.command(request, "exclude", "sensor")

    async def include(self, request):
        return await self.command(request, "include", "sensor")

    async def section(self, request):
        self.calls.append("section")
        self.leveled(request, 4)
        sid = json.loads(await request.text())["sid"]
        self.calls[-1] = f"section {sid}"
        # The module keeps serving getenable after {"sid": 0}, until logout.
        self.enables_page = self.enables_page or sid == 1
        return ack("/spweco/section.cgi")

    async def get_enables(self, request):
        self.calls.append("getenable")
        self.leveled(request, 4)
        if not self.enables_page:
            return nak("/spweco/getenable.cgi")
        return ack("/spweco/getenable.cgi", self.enables)

    async def change_enables(self, request, path, on):
        self.calls.append(path)
        self.leveled(request, 4)
        body = json.loads(await request.text())
        self.settings.append((path, body))
        if self.refuse_commands:
            return nak(f"/spweco/{path}.cgi")
        for name in body["general"]:
            self.enables[name] = on
        for kind in ("keys", "users"):
            for item in self.enables[kind]:
                if item["ID"] in body[kind]:
                    item["ON"] = on
        return ack(f"/spweco/{path}.cgi")

    async def set_enables(self, request):
        return await self.change_enables(request, "setenable", 1)

    async def clear_enables(self, request):
        return await self.change_enables(request, "clearenable", 0)

    async def get_contacts(self, request):
        self.calls.append("getcontacts")
        self.leveled(request, 4)
        return ack("/spweco/getcontacts.cgi", self.contacts)

    async def set_contacts(self, request):
        self.calls.append("setcontacts")
        self.leveled(request, 4)
        body = json.loads(await request.text())
        self.settings.append(("setcontacts", body))
        data = body["data"]
        index = next(
            (
                i
                for i, item in enumerate(self.contacts)
                if (item["type"], item["id"]) == (data["type"], data["id"])
            ),
            None,
        )
        if self.refuse_commands or index is None or body["mode"] not in (0, -1):
            return nak("/spweco/setcontacts.cgi")
        if body["mode"] == 0:
            self.contacts[index] = data
        else:
            del self.contacts[index]
        return ack("/spweco/setcontacts.cgi")

    async def connection_test(self, request):
        self.calls.append("concheck")
        self.leveled(request, 1)
        await asyncio.sleep(self.concheck_delay)
        return ack("/sys/concheck.cgi", CONCHECK)

    async def info(self, request):
        self.calls.append("info")
        if self.unavailable:
            raise web.HTTPServiceUnavailable()
        self.expire()
        response = ack(
            "/sys/info.cgi",
            {
                "cmodel": "ELKRON - MP500/8",
                "cver": "01.10",
                "backend": "it500web 2.0.170615",
                "sesstate": -1 if self.session is None else 1,
                "sysmode": 1,
            },
        )
        if self.cookie(request) is None:
            self.tokens += 1
            self.token = f"{self.tokens:032x}"
            response.set_cookie("TRACKID", self.token, path="/")
        return response

    async def login(self, request):
        self.calls.append("login")
        body = json.loads(await request.text())
        expected = hashlib.md5(hashlib.md5(PASSWORD.encode()).hexdigest().encode()).hexdigest()
        if (
            self.session is not None
            or self.cookie(request) != self.token
            or body != {"user": USER, "pwd": expected}
        ):
            return nak("/user/login.cgi")
        self.session = self.token
        self.level = 1
        self.enables_page = False
        self.login_at = self.refreshed_at = time.monotonic()
        return ack("/user/login.cgi", {"authlevel": 1, "userid": -1, "username": "..."})

    async def logout(self, request):
        self.calls.append("logout")
        if not await request.text():
            raise web.HTTPLengthRequired()
        if self.authorised(request):
            self.session = None
            self.level = -1
            self.logout_at = time.monotonic()
        return ack("/user/logout.cgi")

    async def refresh(self, request):
        self.calls.append("refresh")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        self.refreshed_at = time.monotonic()
        return ack("/user/refresh.cgi")

    async def netinfo(self, request):
        self.calls.append("netinfo")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        return ack("/sys/netinfo.cgi", {"macadd": "00:1E:E0:00:00:01", "ipLAN": "127.0.0.1"})

    async def structure(self, request):
        self.calls.append("structure")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        self.structure_reads += 1
        return ack("/spweco/plantstructure.cgi", STRUCTURE)

    async def globalstates(self, request):
        self.calls.append("global")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        if self.fail_globalstates:
            return nak("/spweco/globalstates.cgi")
        data = self.global_data if self.fresh() else STALE_GLOBAL
        return ack("/spweco/globalstates.cgi", data)

    async def detailedstates(self, request):
        self.calls.append("detailed")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        if self.empty_detailed:
            self.empty_detailed -= 1
            return web.json_response({"data": None, "result": "ACK", "title": "x"})
        if not self.fresh():
            return nak("/spweco/detailedstates.cgi")
        if self.nak_reads:
            self.nak_reads -= 1
            return nak("/spweco/detailedstates.cgi")
        if self.glitch_reads:
            self.glitch_reads -= 1
            flags = {int(item["ID"]): dict(item) for item in self.detailed_data["sensorstate"]}
            for number in self.glitch_inputs:
                flags.setdefault(number, {"A": 0, "ID": number, "O": 0, "X": 1})
                flags[number].update(A=1, O=1)
            glitch = dict(self.detailed_data, sensorstate=[flags[n] for n in sorted(flags)])
            return ack("/spweco/detailedstates.cgi", glitch)
        return ack("/spweco/detailedstates.cgi", self.detailed_data)

    async def breakings(self, request):
        self.calls.append("breakings")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        return ack("/spweco/getbreakings.cgi", BREAKINGS if self.global_data.get("A") else [])

    async def failures(self, request):
        self.calls.append("failures")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        return ack("/spweco/getfailures.cgi", FAILURES if self.global_data.get("F") else [])

    def app(self):
        app = web.Application()
        app.router.add_get("/sys/info.cgi", self.info)
        app.router.add_post("/user/login.cgi", self.login)
        app.router.add_post("/user/logout.cgi", self.logout)
        app.router.add_get("/user/refresh.cgi", self.refresh)
        app.router.add_get("/sys/netinfo.cgi", self.netinfo)
        app.router.add_get("/spweco/plantstructure.cgi", self.structure)
        app.router.add_get("/spweco/globalstates.cgi", self.globalstates)
        app.router.add_get("/spweco/detailedstates.cgi", self.detailedstates)
        app.router.add_get("/spweco/getbreakings.cgi", self.breakings)
        app.router.add_get("/spweco/getfailures.cgi", self.failures)
        app.router.add_get("/user/info.cgi", self.user_info)
        app.router.add_post("/spweco/access.cgi", self.access)
        app.router.add_get("/spweco/getctime.cgi", self.get_clock)
        app.router.add_post("/spweco/setctime.cgi", self.set_clock)
        app.router.add_post("/spweco/gethistory.cgi", self.history)
        app.router.add_post("/spweco/activate.cgi", self.activate)
        app.router.add_post("/spweco/deactivate.cgi", self.deactivate)
        app.router.add_post("/spweco/exclude.cgi", self.exclude)
        app.router.add_post("/spweco/include.cgi", self.include)
        app.router.add_post("/spweco/section.cgi", self.section)
        app.router.add_get("/spweco/getenable.cgi", self.get_enables)
        app.router.add_post("/spweco/setenable.cgi", self.set_enables)
        app.router.add_post("/spweco/clearenable.cgi", self.clear_enables)
        app.router.add_get("/spweco/getcontacts.cgi", self.get_contacts)
        app.router.add_post("/spweco/setcontacts.cgi", self.set_contacts)
        app.router.add_post("/sys/concheck.cgi", self.connection_test)
        return app


async def with_panel(panel, body, password=PASSWORD, settle=0.05, ready_timeout=4.0, duration=0.05):
    runner = web.AppRunner(panel.app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with ClientSession(cookie_jar=DummyCookieJar()) as session:
            client = api.It500WebClient(
                session,
                f"127.0.0.1:{port}",
                USER,
                api.hash_password(password),
                settle=settle,
                ready_timeout=ready_timeout,
                session_duration=duration,
            )
            return await body(client)
    finally:
        await runner.cleanup()


def run(panel, body, password=PASSWORD, settle=0.05, ready_timeout=4.0, duration=0.05):
    return asyncio.run(with_panel(panel, body, password, settle, ready_timeout, duration))


def test_hash_password():
    first = hashlib.md5(b"abc").hexdigest()
    assert api.hash_password("abc") == hashlib.md5(first.encode()).hexdigest()
    assert len(api.hash_password("abc")) == 32


def test_read_states_frees_panel():
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)
    state = run(panel, lambda c: c.read_states(structure))
    assert state.inputs[24].open and state.inputs[18].tamper
    assert panel.session is None
    assert panel.calls[-1] == "logout"


def test_consecutive_cycles():
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        for _ in range(3):
            await client.read_states(structure)

    run(panel, body)
    assert panel.calls.count("login") == 3
    assert panel.session is None


def test_busy_panel_is_not_touched():
    panel = FakePanel()
    panel.session = "f" * 32  # browser or app logged in
    structure = model.parse_structure(STRUCTURE)
    try:
        run(panel, lambda c: c.read_states(structure))
    except api.PanelBusy:
        assert "login" not in panel.calls
        assert panel.session == "f" * 32
        return
    raise AssertionError("expected PanelBusy")


def test_wrong_password():
    panel = FakePanel()
    try:
        run(panel, lambda c: c.read_structure(), password="Wrong123")
    except api.InvalidAuth:
        assert panel.session is None
        return
    raise AssertionError("expected InvalidAuth")


def test_empty_detailed_rereads_structure():
    panel = FakePanel()
    panel.empty_detailed = 1
    structure = model.parse_structure(STRUCTURE)
    state = run(panel, lambda c: c.read_states(structure))
    assert panel.structure_reads == 1
    assert state.inputs[24].open
    assert panel.session is None


def test_logout_after_failed_read():
    panel = FakePanel()
    panel.fail_globalstates = True
    structure = model.parse_structure(STRUCTURE)
    try:
        run(panel, lambda c: c.read_states(structure))
    except api.It500WebError:
        assert panel.calls[-1] == "logout"
        assert panel.session is None
        return
    raise AssertionError("expected It500WebError")


def test_read_structure_and_identity():
    panel = FakePanel()

    async def body(client):
        return await client.read_structure(), await client.read_identity()

    structure, identity = run(panel, body)
    assert sorted(structure.inputs) == [18, 24]
    assert identity.mac == "00:1e:e0:00:00:01"
    assert identity.model == "ELKRON - MP500/8"
    assert panel.session is None


def test_short_read_waits_for_fresh_states():
    panel = FakePanel()
    panel.settle = 0.3
    structure = model.parse_structure(STRUCTURE)
    state = run(panel, lambda c: c.read_states(structure), duration=0.4)
    assert state.inputs[24].open and state.alarm


def test_short_read_retries_until_ready():
    # The module is slower than the session duration: detailedstates answers NAK
    # until it is ready, and globalstates is only read after that.
    panel = FakePanel()
    panel.settle = 1.2
    structure = model.parse_structure(STRUCTURE)
    state = run(panel, lambda c: c.read_states(structure), duration=0.05)
    assert state.inputs[24].open and state.alarm
    assert panel.calls.count("detailed") > 1
    assert panel.calls.index("global") > len(panel.calls) - 1 - panel.calls[::-1].index("detailed")
    assert panel.session is None


def test_short_read_gives_up_when_never_ready():
    panel = FakePanel()
    panel.settle = 10
    structure = model.parse_structure(STRUCTURE)
    try:
        run(panel, lambda c: c.read_states(structure), duration=0.05, ready_timeout=0.6)
    except api.It500WebError as err:
        assert not isinstance(err, api.PanelBusy)
        assert "global" not in panel.calls
        assert panel.calls[-1] == "logout"
        assert panel.session is None
        return
    raise AssertionError("expected It500WebError")


def test_default_timings():
    assert api.SETTLE_DELAY == 0.8
    assert api.READY_TIMEOUT == 4.0
    assert api.RETRY_EVERY == 0.5
    assert api.SESSION_DURATION == 5.0


def test_short_read_holds_the_session_for_its_duration():
    # A change made while nobody was connected reaches the module's states
    # only seconds after the login: a short read waits the whole duration.
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)
    run(panel, lambda c: c.read_states(structure), duration=0.5)
    assert panel.logout_at - panel.login_at >= 0.5


def test_lists_read_when_flagged():
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)
    state = run(panel, lambda c: c.read_states(structure))
    # Input 18 has the A flag, but getbreakings says it is a tamper.
    assert state.inputs[18].tamper and not state.inputs[18].alarm
    assert [e.device for e in state.tampers] == [18] and state.alarms == ()
    assert [e.description for e in state.faults] == ["Guasto PSTN"]
    # Read inside the same session, after the states.
    assert panel.calls.index("breakings") > panel.calls.index("global")
    assert panel.calls.index("failures") < panel.calls.index("logout")


def test_lists_skipped_when_quiet():
    panel = FakePanel()
    panel.global_data = {"A": 0, "F": 0, "I": 0, "O": 1, "X": 0}
    panel.detailed_data = dict(DETAILED, sensorstate=[{"A": 0, "ID": 24, "O": 1, "X": 0}])
    structure = model.parse_structure(STRUCTURE)
    state = run(panel, lambda c: c.read_states(structure))
    assert "breakings" not in panel.calls and "failures" not in panel.calls
    assert state.alarms == () and state.tampers == () and state.faults == ()
    assert state.inputs[24].open


def test_lists_read_in_open_session():
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.open_session()
        state = await client.read_open_states(structure)
        await client.close_session()
        return state

    state = run(panel, body)
    assert state.inputs[18].tamper
    assert "breakings" in panel.calls and "failures" in panel.calls


def test_open_session_reads_with_one_login():
    panel = FakePanel()
    panel.settle = 0.2
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.open_session()
        assert client.connected and panel.session is not None
        states = [await client.read_open_states(structure) for _ in range(3)]
        await client.close_session()
        return states

    states = run(panel, body, settle=0.3)
    assert all(s.inputs[24].open for s in states)
    assert panel.calls.count("login") == 1
    assert panel.calls.count("logout") == 1
    assert panel.session is None


def test_open_session_waits_until_ready():
    panel = FakePanel()
    panel.settle = 1.0
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.open_session()
        state = await client.read_open_states(structure)
        await client.close_session()
        return state

    state = run(panel, body, settle=0.05)
    assert state.inputs[24].open and state.alarm
    assert panel.calls.count("login") == 1


def test_open_session_never_ready_is_released():
    panel = FakePanel()
    panel.settle = 10

    async def body(client):
        try:
            await client.open_session()
        except api.It500WebError:
            assert not client.connected
            return
        raise AssertionError("expected It500WebError")

    run(panel, body, settle=0.05, ready_timeout=0.6)
    assert panel.calls[-1] == "logout"
    assert panel.session is None


def test_keep_alive_holds_the_session():
    panel = FakePanel()
    panel.idle_timeout = 0.3
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.open_session()
        for _ in range(3):
            await asyncio.sleep(0.2)
            await client.keep_alive()
        state = await client.read_open_states(structure)
        await client.close_session()
        return state

    state = run(panel, body)
    assert state.inputs[24].open
    assert panel.calls.count("login") == 1


def test_lost_session_is_reported():
    panel = FakePanel()
    panel.idle_timeout = 0.1
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.open_session()
        await asyncio.sleep(0.2)
        try:
            await client.read_open_states(structure)
        except api.SessionLost:
            assert not client.connected
        else:
            raise AssertionError("expected SessionLost")
        await client.open_session()  # reconnect
        state = await client.read_open_states(structure)
        await client.close_session()
        return state

    state = run(panel, body)
    assert state.inputs[24].open
    assert panel.calls.count("login") == 2
    assert panel.session is None


def test_open_session_on_busy_panel():
    panel = FakePanel()
    panel.session = "f" * 32

    async def body(client):
        try:
            await client.open_session()
        except api.PanelBusy:
            assert not client.connected
            await client.close_session()  # harmless when not connected
            return
        raise AssertionError("expected PanelBusy")

    run(panel, body)
    assert "login" not in panel.calls and "logout" not in panel.calls
    assert panel.session == "f" * 32


def test_restarting_module_is_busy():
    # Seen after a restart of the module: 503 for a while, then normal again.
    panel = FakePanel()
    panel.unavailable = True
    structure = model.parse_structure(STRUCTURE)
    try:
        run(panel, lambda c: c.read_states(structure))
    except api.PanelBusy:
        assert "login" not in panel.calls
        return
    raise AssertionError("expected PanelBusy")


def test_structure_read_inside_open_session():
    # The options flow may re-read the structure while the session is held.
    panel = FakePanel()

    async def body(client):
        await client.open_session()
        structure = await client.read_structure()
        assert client.connected
        await client.close_session()
        return structure

    structure = run(panel, body)
    assert sorted(structure.inputs) == [18, 24]
    assert panel.calls.count("login") == 1


def test_page_above_level_is_not_a_lost_session():
    # getctime.cgi needs the code: at the base level the module answers 404,
    # but the session is still valid and must not be reopened.
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.open_session()
        try:
            await client._in_open_session(lambda: client._get_data("/spweco/getctime.cgi"))
        except api.AccessDenied:
            assert client.connected
        else:
            raise AssertionError("expected AccessDenied")
        state = await client.read_open_states(structure)
        await client.close_session()
        return state

    state = run(panel, body)
    assert state.inputs[24].open
    assert panel.calls.count("login") == 1
    assert "user_info" in panel.calls


def test_read_clock_in_short_session():
    panel = FakePanel()
    clock = run(panel, lambda c: c.read_clock(CODE))
    assert clock == model.panel_time(CLOCK)
    assert panel.calls.index("access") < panel.calls.index("getctime")
    assert panel.content_types["access"] == "application/json"
    assert panel.calls[-1] == "logout" and panel.session is None


def test_code_leaves_the_open_session():
    # After a code, the open session is logged out: the next one starts at
    # the base level, so Home Assistant never stays connected with the code.
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.open_session()
        clock = await client.read_clock(CODE)
        assert not client.connected and panel.session is None
        await client.open_session()
        assert panel.level == 1
        state = await client.read_open_states(structure)
        await client.close_session()
        return clock, state

    clock, state = run(panel, body)
    assert clock == model.panel_time(CLOCK)
    assert state.inputs[24].open
    assert panel.calls.count("login") == 2
    assert panel.calls.count("access") == 1


def test_wrong_code_is_sent_once():
    panel = FakePanel()

    async def body(client):
        try:
            await client.read_clock("000000")
        except api.InvalidCode as err:
            assert err.locked_for == 60
            assert "000000" not in str(err)
            return
        raise AssertionError("expected InvalidCode")

    run(panel, body)
    assert panel.calls.count("access") == 1
    assert "getctime" not in panel.calls
    assert panel.calls[-1] == "logout" and panel.session is None


def test_wrong_code_keeps_the_open_session():
    # A refused code leaves the session at the base level: nothing to leave.
    panel = FakePanel()

    async def body(client):
        await client.open_session()
        try:
            await client.read_clock("000000")
        except api.InvalidCode:
            assert client.connected
        else:
            raise AssertionError("expected InvalidCode")
        await client.close_session()

    run(panel, body)
    assert panel.calls.count("login") == 1 and panel.calls.count("logout") == 1


def test_set_clock():
    panel = FakePanel()
    when = datetime(2026, 12, 18, 19, 5, 3)
    clock = run(panel, lambda c: c.set_clock(CODE, when))
    assert panel.clock == {"DAY": 18, "MT": 12, "YR": 26, "HR": 19, "MIN": 5, "SEC": 3}
    assert panel.content_types["setctime"] == "application/json"
    assert clock == when
    calls = panel.calls
    assert calls.index("access") < calls.index("setctime") < calls.index("getctime")
    assert calls.count("setctime") == 1
    assert panel.session is None


def test_set_clock_writes_again_after_a_season_change():
    # After a reset the panel believes it is in summer: the first write to a
    # winter date is followed by its own change back to standard time.
    panel = FakePanel()
    panel.season_shifts = [-1]
    when = datetime(2026, 12, 18, 21, 35, 28)
    clock = run(panel, lambda c: c.set_clock(CODE, when))
    assert clock == when
    assert panel.calls.count("setctime") == 2
    assert panel.calls.count("access") == 1
    assert panel.session is None


def test_set_clock_writes_again_only_once():
    panel = FakePanel()
    panel.season_shifts = [-1, -1]
    when = datetime(2026, 12, 18, 21, 35, 28)
    clock = run(panel, lambda c: c.set_clock(CODE, when))
    assert clock == when - timedelta(hours=1)
    assert panel.calls.count("setctime") == 2
    assert panel.session is None


def test_set_clock_refuses_dates_before_any_request():
    panel = FakePanel()
    try:
        run(panel, lambda c: c.set_clock(CODE, datetime(2009, 12, 31)))
    except ValueError:
        assert panel.calls == []
        return
    raise AssertionError("expected ValueError")


def test_read_history():
    panel = FakePanel()
    panel.history_delay = 0.35
    api.HISTORY_REFRESH_EVERY = 0.1
    clock, entries = run(panel, lambda c: c.read_history(CODE, 30))
    assert clock == model.panel_time(CLOCK)
    assert [e.description for e in entries] == ["Codice valido"]
    assert panel.history_body == {"event": 0, "period": 30}
    assert panel.content_types["gethistory"] == "application/json"
    # The session is refreshed while the module builds the history.
    start = panel.calls.index("gethistory")
    assert "refresh" in panel.calls[start:]
    assert panel.calls[-1] == "logout" and panel.session is None


def test_history_period_checked():
    panel = FakePanel()
    try:
        run(panel, lambda c: c.read_history(CODE, 2))
    except ValueError:
        assert panel.calls == []
        return
    raise AssertionError("expected ValueError")


def test_unreachable_panel():
    async def body():
        async with ClientSession(cookie_jar=DummyCookieJar()) as session:
            client = api.It500WebClient(session, "127.0.0.1:9", USER, "x" * 32, timeout=2)
            await client.read_structure()

    try:
        asyncio.run(body())
    except api.CannotConnect:
        return
    raise AssertionError("expected CannotConnect")


def test_arm_sectors():
    panel = FakePanel()
    panel.auto_inhibit = set()
    run(panel, lambda c: c.arm(CODE, [4, 3]))
    assert panel.commands == [("activate", {"zone": [3, 4]})]
    assert panel.content_types["activate"] == "application/json"
    assert panel.calls.index("access") < panel.calls.index("activate")
    assert panel.calls[-1] == "logout" and panel.session is None
    assert panel.armed == {3, 4}


def test_arm_isolates_open_inputs_with_auto_inhibition():
    # Input 24 is open and sector 3 has auto-inhibition: the panel isolates it.
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.arm(CODE, [3])
        return await client.read_states(structure)

    state = run(panel, body)
    assert state.armed_sectors == frozenset({3})
    assert state.inputs[24].excluded and state.inputs[24].open


def test_disarm_sectors():
    panel = FakePanel()

    async def body(client):
        await client.arm(CODE, [3, 4])
        await client.disarm(CODE, [3])

    run(panel, body)
    assert panel.commands[-1] == ("deactivate", {"zone": [3]})
    assert panel.armed == {4}
    # Disarming sector 3 brings back the input it isolated by itself.
    assert panel.excluded_auto == set()
    assert panel.calls.count("access") == 2
    assert panel.calls[-1] == "logout" and panel.session is None


def test_exclude_and_include_inputs():
    panel = FakePanel()

    async def body(client):
        await client.exclude(CODE, [24, 18])
        await client.arm(CODE, [3])
        await client.disarm(CODE, [3])
        assert panel.excluded_by_hand == {18, 24}  # isolated by hand: stays
        await client.include(CODE, [18, 24])

    run(panel, body)
    paths = [path for path, _ in panel.commands]
    assert paths == ["exclude", "activate", "deactivate", "include"]
    assert panel.commands[0] == ("exclude", {"sensor": [18, 24]})
    assert panel.commands[-1] == ("include", {"sensor": [18, 24]})
    assert panel.excluded_by_hand == set()
    assert panel.session is None


def test_glitch_after_isolation():
    # The fake panel reproduces the real one: right after an input is
    # isolated, it reads open and in alarm for a moment.
    panel = FakePanel()
    panel.detailed_data = dict(DETAILED, sensorstate=[{"A": 1, "ID": 18, "O": 0, "X": 0}])
    structure = model.parse_structure(STRUCTURE)

    async def body(client):
        await client.exclude(CODE, [24])
        first = await client.read_states(structure)
        await client.read_states(structure)
        return first, await client.read_states(structure)

    first, later = run(panel, body)
    assert first.inputs[24].open and first.inputs[24].excluded
    assert not later.inputs[24].open and later.inputs[24].excluded


def test_refused_command():
    panel = FakePanel()
    panel.refuse_commands = True
    try:
        run(panel, lambda c: c.arm(CODE, [3]))
    except api.CommandRefused as err:
        assert "activate" in str(err)
        assert panel.calls[-1] == "logout" and panel.session is None
        return
    raise AssertionError("expected CommandRefused")


def test_command_with_wrong_code_is_not_sent():
    panel = FakePanel()
    try:
        run(panel, lambda c: c.disarm("000000", [3]))
    except api.InvalidCode:
        assert panel.commands == []
        assert panel.calls.count("access") == 1
        return
    raise AssertionError("expected InvalidCode")


def test_command_needs_numbers():
    for method in ("arm", "disarm", "exclude", "include"):
        panel = FakePanel()
        try:
            run(panel, lambda c, m=method: getattr(c, m)(CODE, []))
        except ValueError:
            assert panel.calls == [], method
            continue
        raise AssertionError(f"{method} with no numbers must raise ValueError")


def test_command_leaves_the_open_session():
    panel = FakePanel()

    async def body(client):
        await client.open_session()
        await client.arm(CODE, [4])
        assert not client.connected and panel.session is None
        await client.open_session()
        assert panel.level == 1
        await client.close_session()

    run(panel, body)
    assert panel.armed == {4}


def test_open_session_rides_out_a_short_nak():
    # After a command the module answers NAK for about a second: the read
    # retries within the same update instead of failing.
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)
    api.RETRY_EVERY = 0.05

    async def body(client):
        await client.open_session()
        panel.nak_reads = 3
        state = await client.read_open_states(structure)
        await client.close_session()
        return state

    state = run(panel, body)
    assert state.inputs[24].open
    assert panel.nak_reads == 0


def test_open_session_nak_that_lasts_is_not_ready():
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)
    api.RETRY_EVERY = 0.05

    async def body(client):
        await client.open_session()
        panel.nak_reads = 1000
        try:
            await client.read_open_states(structure)
        except api.NotReady:
            assert client.connected  # the caller decides whether to drop the session
            await client.close_session()
            return
        raise AssertionError("expected NotReady")

    run(panel, body, ready_timeout=0.3)
    assert panel.session is None


def calls_after_access(panel):
    return panel.calls[panel.calls.index("access") + 1 :]


def test_read_enables():
    panel = FakePanel()
    enables = run(panel, lambda c: c.read_enables(CODE))
    assert [k.number for k in enables.keys] == [1, 2, 3, 4, 5]
    assert all(k.enabled for k in enables.keys)
    assert [u.number for u in enables.users] == list(range(2, 31))
    assert enables.users[0].name == "" and not enables.users[0].enabled
    assert enables.remote_access and not enables.remote_disarm
    # As the web page: enter the enables page, read, leave it; then log out.
    assert calls_after_access(panel) == ["section 1", "getenable", "section 0", "logout"]
    assert panel.content_types["access"] == "application/json"
    assert panel.session is None


def test_set_enables():
    panel = FakePanel()
    enables = run(
        panel,
        lambda c: c.set_enables(
            CODE,
            enable_keys=[5, 5],
            enable_users=[3],
            disable_keys=[2],
            remote_disarm=True,
            technician=True,
        ),
    )
    assert panel.settings == [
        ("setenable", {"general": ["locsupp", "remswoff"], "users": [3], "keys": [5]}),
        ("clearenable", {"general": [], "users": [], "keys": [2]}),
    ]
    assert [k.number for k in enables.keys if not k.enabled] == [2]
    assert [u.number for u in enables.users if u.enabled] == [3]
    assert enables.remote_disarm
    assert panel.enables["locsupp"] == 1  # until the next code
    assert calls_after_access(panel) == [
        "section 1",
        "getenable",
        "setenable",
        "clearenable",
        "getenable",
        "section 0",
        "logout",
    ]


def test_set_enables_one_direction_sends_one_command():
    panel = FakePanel()
    run(panel, lambda c: c.set_enables(CODE, remote_disarm=False))
    assert panel.settings == [("clearenable", {"general": ["remswoff"], "users": [], "keys": []})]


def test_technician_enable_is_revoked_by_the_next_code():
    panel = FakePanel()

    async def body(client):
        await client.set_enables(CODE, technician=True)
        assert panel.enables["locsupp"] == 1
        await client.read_enables(CODE)

    run(panel, body)
    assert panel.enables["locsupp"] == 0


def test_set_enables_refuses_unknown_items():
    panel = FakePanel()

    async def body(client):
        try:
            await client.set_enables(CODE, enable_keys=[9], disable_users=[1])
        except api.UnknownEnableItems as err:
            assert (err.keys, err.users) == ((9,), (1,))
            return
        raise AssertionError("expected UnknownEnableItems")

    run(panel, body)
    assert panel.settings == []
    assert calls_after_access(panel) == ["section 1", "getenable", "section 0", "logout"]


def test_set_enables_needs_a_change():
    panel = FakePanel()

    async def body(client):
        try:
            await client.set_enables(CODE, remote_disarm=None)
        except ValueError:
            return
        raise AssertionError("expected ValueError")

    run(panel, body)
    assert panel.calls == []


def test_refused_enables():
    panel = FakePanel()
    panel.refuse_commands = True

    async def body(client):
        try:
            await client.set_enables(CODE, disable_keys=[1])
        except api.CommandRefused:
            return
        raise AssertionError("expected CommandRefused")

    run(panel, body)
    assert panel.calls[-2:] == ["section 0", "logout"]


def test_enables_and_contacts_need_the_master_code():
    panel = FakePanel()
    operations = (
        lambda c: c.read_enables(USER_CODE),
        lambda c: c.set_enables(USER_CODE, enable_keys=[1]),
        lambda c: c.read_contacts(USER_CODE),
        lambda c: c.edit_contact(USER_CODE, "voice", 1, "3290000024"),
        lambda c: c.delete_contact(USER_CODE, "voice", 1, "3290000023"),
    )

    async def body(client):
        for operation in operations:
            try:
                await operation(client)
            except api.LevelTooLow:
                assert panel.session is None  # logged out, level 2 never kept
                continue
            raise AssertionError("expected LevelTooLow")

    run(panel, body)
    assert not {"section 1", "getenable", "getcontacts", "setcontacts"} & set(panel.calls)


def test_master_code_needed_leaves_the_open_session():
    panel = FakePanel()

    async def body(client):
        await client.open_session()
        try:
            await client.read_enables(USER_CODE)
        except api.LevelTooLow:
            assert not client.connected
            return
        raise AssertionError("expected LevelTooLow")

    run(panel, body)
    assert panel.session is None


def test_read_contacts():
    panel = FakePanel()
    contacts = run(panel, lambda c: c.read_contacts(CODE))
    assert [(c.kind, c.number, c.address) for c in contacts] == [
        ("email", 1, "someone@example.com"),
        ("voice", 1, "3290000023"),
        ("voice", 2, "3380000013"),
    ]
    assert calls_after_access(panel) == ["getcontacts", "logout"]


def test_edit_contact():
    panel = FakePanel()
    contact = run(panel, lambda c: c.edit_contact(CODE, "voice", 1, "+39 329 000 0024"))
    # The whole object as read, only "data" changed, as the web page does.
    assert panel.settings == [
        ("setcontacts", {"mode": 0, "data": {**CONTACTS[1], "data": "+393290000024"}})
    ]
    assert contact.address == "+393290000024" and contact.sectors == (1, 2)
    assert panel.contacts[0] == CONTACTS[0] and panel.contacts[2] == CONTACTS[2]
    assert calls_after_access(panel) == ["getcontacts", "setcontacts", "getcontacts", "logout"]


def test_edit_contact_checks_the_address_first():
    panel = FakePanel()

    async def body(client):
        for kind, value in (("email", "a+b@example.com"), ("voice", "329-000")):
            try:
                await client.edit_contact(CODE, kind, 1, value)
            except ValueError:
                continue
            raise AssertionError(f"{value} accepted")

    run(panel, body)
    assert panel.calls == []


def test_edit_unknown_contact():
    panel = FakePanel()

    async def body(client):
        try:
            await client.edit_contact(CODE, "sms", 1, "3290000024")
        except api.ContactNotFound:
            return
        raise AssertionError("expected ContactNotFound")

    run(panel, body)
    assert panel.settings == []
    assert panel.session is None


def test_delete_contact():
    panel = FakePanel()
    deleted = run(panel, lambda c: c.delete_contact(CODE, "voice", 2, "338 000 0013"))
    assert deleted.address == "3380000013"
    assert panel.settings == [("setcontacts", {"mode": -1, "data": CONTACTS[2]})]
    assert panel.contacts == CONTACTS[:2]


def test_delete_contact_needs_its_address():
    panel = FakePanel()

    async def body(client):
        try:
            await client.delete_contact(CODE, "voice", 1, "3380000013")
        except api.ContactMismatch:
            return
        raise AssertionError("expected ContactMismatch")

    run(panel, body)
    assert panel.settings == []
    assert panel.contacts == CONTACTS


def test_refused_contact_change():
    panel = FakePanel()
    panel.refuse_commands = True

    async def body(client):
        for operation in (
            lambda: client.edit_contact(CODE, "email", 1, "other@example.com"),
            lambda: client.delete_contact(CODE, "email", 1, "someone@example.com"),
        ):
            try:
                await operation()
            except api.CommandRefused:
                continue
            raise AssertionError("expected CommandRefused")

    run(panel, body)
    assert panel.contacts == CONTACTS


def test_connection_test_needs_no_code():
    panel = FakePanel()
    panel.concheck_delay = 0.2
    result = run(panel, lambda c: c.test_connection())
    assert result.internet and result.vpn
    assert result.emails == (("someone@example.com", True),)
    assert "access" not in panel.calls
    assert panel.calls[-2:] == ["concheck", "logout"]


def test_connection_test_in_the_open_session():
    panel = FakePanel()

    async def body(client):
        await client.open_session()
        await client.test_connection()
        assert client.connected  # no code: the session stays at the base level

    run(panel, body)
    assert "logout" not in panel.calls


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
