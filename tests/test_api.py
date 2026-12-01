"""Tests for the IT500WEB HTTP client against a fake panel, run as a plain script.

The fake panel reproduces what the captures and the DS9 tests showed:
- a cookie-less GET /sys/info.cgi hands out a TRACKID and reports sesstate;
- only one session at a time: a second login gets NAK;
- /spweco/* and /sys/netinfo.cgi answer 404 without a valid session;
- logout needs a request body (lighttpd refuses a POST without one).
"""

import asyncio
import hashlib
import importlib.util
import json
import sys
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
DETAILED = {
    "activezone": [],
    "sensorstate": [{"A": 1, "ID": 18, "O": 0, "X": 0}, {"A": 0, "ID": 24, "O": 1, "X": 0}],
    "zonestate": [],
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

    def cookie(self, request):
        return request.cookies.get("TRACKID")

    def authorised(self, request):
        return self.session is not None and self.cookie(request) == self.session

    async def info(self, request):
        self.calls.append("info")
        response = ack(
            "/sys/info.cgi",
            {"cmodel": "ELKRON - MP500/8", "cver": "01.10", "backend": "it500web 2.0.170615",
             "sesstate": -1 if self.session is None else 1, "sysmode": 1},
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
        return ack("/user/login.cgi", {"authlevel": 1, "userid": -1, "username": "..."})

    async def logout(self, request):
        self.calls.append("logout")
        if not await request.text():
            raise web.HTTPLengthRequired()
        if self.authorised(request):
            self.session = None
        return ack("/user/logout.cgi")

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
        return ack("/spweco/globalstates.cgi", GLOBAL)

    async def detailedstates(self, request):
        self.calls.append("detailed")
        if not self.authorised(request):
            raise web.HTTPNotFound()
        if self.empty_detailed:
            self.empty_detailed -= 1
            return web.json_response({"data": None, "result": "ACK", "title": "x"})
        return ack("/spweco/detailedstates.cgi", DETAILED)

    def app(self):
        app = web.Application()
        app.router.add_get("/sys/info.cgi", self.info)
        app.router.add_post("/user/login.cgi", self.login)
        app.router.add_post("/user/logout.cgi", self.logout)
        app.router.add_get("/sys/netinfo.cgi", self.netinfo)
        app.router.add_get("/spweco/plantstructure.cgi", self.structure)
        app.router.add_get("/spweco/globalstates.cgi", self.globalstates)
        app.router.add_get("/spweco/detailedstates.cgi", self.detailedstates)
        return app


async def with_panel(panel, body, password=PASSWORD):
    runner = web.AppRunner(panel.app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with ClientSession(cookie_jar=DummyCookieJar()) as session:
            client = api.It500WebClient(
                session, f"127.0.0.1:{port}", USER, api.hash_password(password)
            )
            return await body(client)
    finally:
        await runner.cleanup()


def run(panel, body, password=PASSWORD):
    return asyncio.run(with_panel(panel, body, password))


def test_hash_password():
    first = hashlib.md5(b"abc").hexdigest()
    assert api.hash_password("abc") == hashlib.md5(first.encode()).hexdigest()
    assert len(api.hash_password("abc")) == 32


def test_read_states_frees_panel():
    panel = FakePanel()
    structure = model.parse_structure(STRUCTURE)
    state = run(panel, lambda c: c.read_states(structure))
    assert state.inputs[24].open and state.inputs[18].alarm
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
