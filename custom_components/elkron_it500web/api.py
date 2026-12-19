"""HTTP client for the IT500WEB web API.

No Home Assistant imports. Two ways to read:

- short sessions: cookie-less /sys/info.cgi (free? TRACKID) -> login ->
  hold the session for its duration -> reads -> logout. The module is free
  in between;
- an open session: login once, wait until ready, then read as often as
  needed, with /user/refresh.cgi to keep it alive. The web page and the app
  stay locked out until close_session(). This is what the module's own web
  page does: it reads the states once a second.

The module serves one session at a time, shared with the web page and the
app, so a short session is always released, even after an error. The
module refreshes the states from the panel only while a session is open:
right after the login it answers with the snapshot of the previous session,
and a change made meanwhile shows up only seconds later (0 to 2.6 s
measured, once more than 10 s). Some sessions also get NAK from
detailedstates.cgi at first. So a short read holds the session for
SESSION_DURATION, an open session waits SETTLE_DELAY, then the client reads
detailedstates.cgi, retrying on NAK for up to READY_TIMEOUT, and reads
globalstates.cgi only once detailedstates.cgi answered.

The A flag of globalstates.cgi covers both alarm memories and tampers, F
covers faults: when they are set the client also reads getbreakings.cgi and
getfailures.cgi, the lists the web page shows, to tell them apart.

Some pages need the user code: the clock (getctime/setctime), the event
history, arming and disarming sectors (activate/deactivate) and isolating
inputs (exclude/include). with_code() sends the code to access.cgi, which raises the level of
the session (authlevel), runs the operation, then logs out so the session never
stays at that level: the next read logs in again at the base level. The code is
never kept. An accepted code can add a "valid code" entry to the panel history.
A page above the session's level answers 404 like a dropped session: the
client asks /user/info.cgi to tell the two apart.

The aiohttp session passed in must not keep cookies (DummyCookieJar): the
TRACKID cookie is handled here, explicitly.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timedelta

import aiohttp

from .model import (
    HISTORY_PERIODS,
    EmptyStatesError,
    HistoryEntry,
    PanelState,
    PlantStructure,
    clock_body,
    panel_time,
    parse_history,
    parse_states,
    parse_structure,
)

_LOGGER = logging.getLogger(__name__)

FORM = "application/x-www-form-urlencoded; charset=UTF-8"
# The web page posts everything but the login as JSON.
JSON = "application/json"
DETAILED = "/spweco/detailedstates.cgi"
USER_INFO = "/user/info.cgi"
ACCESS = "/spweco/access.cgi"
GET_CLOCK = "/spweco/getctime.cgi"
SET_CLOCK = "/spweco/setctime.cgi"
HISTORY = "/spweco/gethistory.cgi"
ARM = "/spweco/activate.cgi"
DISARM = "/spweco/deactivate.cgi"
EXCLUDE = "/spweco/exclude.cgi"
INCLUDE = "/spweco/include.cgi"

# Lowest authlevel at which the web page offers the pages that need a code.
CODE_LEVEL = 2
# The history takes 15-20 s to build; the web page waits with no limit and
# refreshes the session every few seconds meanwhile.
HISTORY_TIMEOUT = 180.0
HISTORY_REFRESH_EVERY = 5.0
# The panel changes daylight saving time by itself. Right after a reset it
# believes it is in summer, so the first write to a winter date is followed
# by its own change back by an hour (and the other way round). A second write
# then holds. A clock read back further than this from what was written is
# written once more.
CLOCK_RECHECK = timedelta(minutes=1)

# Seconds between the login and the first read of an open session: later
# changes arrive while it stays open anyway.
SETTLE_DELAY = 0.8
# Seconds a short read holds the session before reading (polling mode).
SESSION_DURATION = 5.0
# Seconds after that wait during which a NAK from detailedstates.cgi is retried.
READY_TIMEOUT = 4.0
# Seconds between two reads of detailedstates.cgi while it answers NAK.
RETRY_EVERY = 0.5


class It500WebError(Exception):
    """Unexpected answer from the module."""


class CannotConnect(It500WebError):
    """The module could not be reached."""


class InvalidAuth(It500WebError):
    """The web user or password was refused."""


class PanelBusy(It500WebError):
    """Someone else (web page, app, Hi-Connect) holds the only session.

    Also raised on HTTP 503, which the module answers while it restarts.
    """


class NotReady(It500WebError):
    """detailedstates.cgi kept answering NAK until READY_TIMEOUT."""


class SessionLost(It500WebError):
    """The module answered 404: the session expired or was dropped."""


class AccessDenied(It500WebError):
    """The module answered 404 to a page above the level of a session still valid."""


class CommandRefused(It500WebError):
    """The module answered NAK to a command: arming, disarming, isolating an input."""


class InvalidCode(It500WebError):
    """access.cgi refused the user code. locked_for: seconds of lockout, when given."""

    def __init__(self, message: str, locked_for: int | None = None) -> None:
        super().__init__(message)
        self.locked_for = locked_for


@dataclass(frozen=True, slots=True)
class Identity:
    mac: str
    model: str
    firmware: str
    backend: str


def hash_password(password: str) -> str:
    """The web page sends md5(md5(password)) as lowercase hex."""
    first = hashlib.md5(password.encode()).hexdigest()
    return hashlib.md5(first.encode()).hexdigest()


class It500WebClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        user: str,
        password_hash: str,
        timeout: float = 10.0,
        settle: float = SETTLE_DELAY,
        ready_timeout: float = READY_TIMEOUT,
        session_duration: float = SESSION_DURATION,
    ) -> None:
        self._session = session
        self._base = f"http://{host}"
        self._user = user
        self._password_hash = password_hash
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._settle = settle
        self._ready_timeout = ready_timeout
        self._session_duration = session_duration
        self._login_at = 0.0
        self._cookie: str | None = None
        self._open = False
        # One request sequence at a time: a second login would find the
        # module busy with our own session.
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        """True while an open session (open_session) is held."""
        return self._open

    async def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        cookie: bool = True,
        as_json: bool = False,
        wait: float | None = None,
    ) -> dict:
        headers = {}
        if cookie and self._cookie:
            headers["Cookie"] = f"TRACKID={self._cookie}"
        data = None
        if body is not None:
            data = json.dumps(body)
            headers["Content-Type"] = JSON if as_json else FORM
        limit = aiohttp.ClientTimeout(total=wait) if wait else self._timeout
        try:
            async with self._session.request(
                method, self._base + path, data=data, headers=headers, timeout=limit
            ) as response:
                status = response.status
                text = await response.text()
                set_cookie = response.headers.get("Set-Cookie", "")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect(f"{path}: {err!r}") from err
        if "TRACKID=" in set_cookie:
            self._cookie = set_cookie.split("TRACKID=", 1)[1].split(";", 1)[0]
        if status == 404:
            if cookie and self._cookie and path != USER_INFO and await self._session_valid():
                raise AccessDenied(f"{path}: 404, above the level of this session")
            raise SessionLost(f"{path}: 404, session not valid")
        if status == 503:
            raise PanelBusy(f"{path}: HTTP 503, module restarting")
        if status != 200:
            raise It500WebError(f"{path}: HTTP {status}")
        try:
            payload = json.loads(text)
        except ValueError as err:
            raise It500WebError(f"{path}: answer is not JSON") from err
        return payload

    async def _session_valid(self) -> bool:
        """After a 404: True when the session still answers /user/info.cgi."""
        try:
            payload = await self._request("GET", USER_INFO)
        except It500WebError:
            return False
        return payload.get("result") == "ACK"

    async def _info(self) -> dict:
        """Cookie-less, so it never touches a session; refreshes the TRACKID."""
        payload = await self._request("GET", "/sys/info.cgi", cookie=False)
        return payload.get("data") or {}

    async def is_busy(self) -> bool:
        return (await self._info()).get("sesstate", -1) != -1

    async def _login(self) -> None:
        info = await self._info()
        if info.get("sesstate", -1) != -1:
            raise PanelBusy(f"session in use (sesstate {info.get('sesstate')})")
        if not self._cookie:
            raise It500WebError("no TRACKID from /sys/info.cgi")
        result = await self._request(
            "POST", "/user/login.cgi", {"user": self._user, "pwd": self._password_hash}
        )
        if result.get("result") != "ACK":
            # Someone may have logged in between the check and the login.
            if await self.is_busy():
                raise PanelBusy("session taken during login")
            raise InvalidAuth("web user or password refused")
        self._login_at = asyncio.get_running_loop().time()

    async def _logout(self) -> None:
        # Best effort: the module drops the session after 120 s anyway.
        # RuntimeError: the aiohttp session is already closed.
        with suppress(It500WebError, RuntimeError):
            await asyncio.shield(self._request("POST", "/user/logout.cgi", {}))

    @asynccontextmanager
    async def _logged_in(self) -> AsyncIterator[None]:
        """A short session, or the open one if held (then nothing to log out)."""
        async with self._lock:
            if self._open:
                try:
                    yield
                except SessionLost:
                    self._open = False
                    raise
                return
            await self._login()
            try:
                yield
            finally:
                await self._logout()

    async def _get_data(self, path: str) -> dict | None:
        payload = await self._request("GET", path)
        if payload.get("result") != "ACK":
            raise It500WebError(f"{path}: {payload.get('result')}")
        return payload.get("data")

    async def _wait_ready(self, delay: float) -> dict | None:
        """After the login: wait delay, then until detailedstates.cgi stops answering NAK.

        Returns the "data" of its first ACK, so the caller need not ask again.
        """
        await asyncio.sleep(delay)
        loop = asyncio.get_running_loop()
        naks = 0
        while True:
            payload = await self._request("GET", DETAILED)
            elapsed = loop.time() - self._login_at
            if payload.get("result") == "ACK":
                # Timings only: tells whether SETTLE_DELAY and READY_TIMEOUT fit the module.
                _LOGGER.debug("States ready %.2f s after the login, after %d NAK", elapsed, naks)
                return payload.get("data")
            naks += 1
            if elapsed >= delay + self._ready_timeout:
                _LOGGER.debug("States not ready %.2f s after the login, %d NAK", elapsed, naks)
                raise NotReady(f"{DETAILED}: {payload.get('result')} after {self._ready_timeout} s")
            await asyncio.sleep(RETRY_EVERY)

    async def read_structure(self) -> PlantStructure:
        async with self._logged_in():
            return parse_structure(await self._get_data("/spweco/plantstructure.cgi") or {})

    async def read_identity(self) -> Identity:
        info = await self._info()
        async with self._logged_in():
            net = await self._get_data("/sys/netinfo.cgi") or {}
        return Identity(
            mac=str(net.get("macadd", "")).lower(),
            model=str(info.get("cmodel", "")),
            firmware=str(info.get("cver", "")),
            backend=str(info.get("backend", "")),
        )

    async def _read_states(self, structure: PlantStructure, detailed: dict | None) -> PanelState:
        """Complete a read from the "data" of detailedstates.cgi, already fetched.

        detailedstates.cgi comes first: once it answers, globalstates.cgi is fresh.
        """
        if not detailed:
            # Seen after a Hi-Connect session: reading the structure
            # makes the module prepare the detailed states again.
            await self._get_data("/spweco/plantstructure.cgi")
            detailed = await self._get_data(DETAILED)
        global_data = await self._get_data("/spweco/globalstates.cgi") or {}
        breakings = await self._get_data("/spweco/getbreakings.cgi") if global_data.get("A") else []
        failures = await self._get_data("/spweco/getfailures.cgi") if global_data.get("F") else []
        return parse_states(global_data, detailed, structure, breakings or [], failures or [])

    async def _read_open(self, structure: PlantStructure) -> PanelState:
        """Read from a session that is already fresh.

        Right after a command the module answers NAK for about a second even
        in a fresh session: retried for up to READY_TIMEOUT, then NotReady.
        """
        loop = asyncio.get_running_loop()
        give_up = loop.time() + self._ready_timeout
        while True:
            payload = await self._request("GET", DETAILED)
            if payload.get("result") == "ACK":
                return await self._read_states(structure, payload.get("data"))
            if loop.time() >= give_up:
                raise NotReady(f"{DETAILED}: {payload.get('result')} for {self._ready_timeout} s")
            await asyncio.sleep(RETRY_EVERY)

    async def read_states(self, structure: PlantStructure) -> PanelState:
        """One short session: login, wait for fresh states, read, logout."""
        async with self._logged_in():
            if self._open:
                return await self._read_open(structure)
            ready = await self._wait_ready(self._session_duration)
            return await self._read_states(structure, ready)

    async def open_session(self) -> None:
        """Log in and keep the session; returns once the states are fresh."""
        async with self._lock:
            if self._open:
                return
            await self._login()
            self._open = True
            try:
                await self._wait_ready(self._settle)
            except BaseException:
                self._open = False
                await self._logout()
                raise

    async def _in_open_session(self, call):
        if not self._open:
            raise SessionLost("no open session")
        try:
            return await call()
        except SessionLost:
            self._open = False
            raise

    async def read_open_states(self, structure: PlantStructure) -> PanelState:
        async with self._lock:
            return await self._in_open_session(lambda: self._read_open(structure))

    async def keep_alive(self) -> None:
        """Reset the module's 120 s idle timer of the open session."""
        async with self._lock:
            await self._in_open_session(lambda: self._get_data("/user/refresh.cgi"))

    async def close_session(self) -> None:
        """Release the open session, if any. Safe to call at any time."""
        async with self._lock:
            if not self._open:
                return
            self._open = False
            await self._logout()

    async def _raise_level(self, code: str) -> None:
        """Send the user code once. Never retried: wrong codes lock the access."""
        payload = await self._request("POST", ACCESS, {"code": code}, as_json=True)
        level = (payload.get("data") or {}).get("authlevel", -1)
        if payload.get("result") == "ACK" and isinstance(level, int) and level >= CODE_LEVEL:
            return
        info = payload.get("info") or {}
        locked_for = info.get("time") if info.get("state") == "INHIBIT" else None
        raise InvalidCode(
            "user code refused" + (f", access locked for {locked_for} s" if locked_for else ""),
            locked_for if isinstance(locked_for, int) else None,
        )

    async def with_code[T](self, code: str, operation: Callable[[], Awaitable[T]]) -> T:
        """Run operation at the level the user code gives, then leave that level.

        Uses the open session if held, a short one otherwise. After an accepted
        code the session is logged out either way: an open session is closed,
        and the caller reopens it with open_session() at the base level.
        """
        async with self._lock:
            if not self._open:
                await self._login()
            raised = False
            try:
                await self._raise_level(code)
                raised = True
                return await operation()
            except SessionLost:
                self._open = False
                raise
            finally:
                if raised or not self._open:
                    self._open = False
                    await self._logout()

    async def _get_clock(self) -> datetime:
        clock = panel_time(await self._get_data(GET_CLOCK))
        if clock is None:
            raise It500WebError(f"{GET_CLOCK}: no valid date")
        return clock

    async def read_clock(self, code: str) -> datetime:
        """The panel clock, as a naive datetime: the panel has no time zone."""
        return await self.with_code(code, self._get_clock)

    async def set_clock(self, code: str, when: datetime) -> datetime:
        """Set the panel clock to when (naive, the panel's local time); returns it read back."""
        clock_body(when)  # refuse an out-of-range date before any request
        started = time.monotonic()

        async def write() -> datetime:
            now = when + timedelta(seconds=time.monotonic() - started)
            payload = await self._request("POST", SET_CLOCK, clock_body(now), as_json=True)
            if payload.get("result") != "ACK":
                raise It500WebError(f"{SET_CLOCK}: {payload.get('result')}")
            return now

        async def operation() -> datetime:
            written = await write()
            clock = await self._get_clock()
            if abs(clock - written) > CLOCK_RECHECK:
                _LOGGER.debug("Panel clock moved by itself after the write: writing again")
                await write()
                clock = await self._get_clock()
            return clock

        return await self.with_code(code, operation)

    async def _command(self, code: str, path: str, key: str, numbers: Iterable[int]) -> None:
        """Post {key: [numbers]} to path at the code's level, as the web page does."""
        body = {key: sorted({int(n) for n in numbers})}
        if not body[key]:
            raise ValueError(f"{path}: nothing to send")

        async def operation() -> None:
            payload = await self._request("POST", path, body, as_json=True)
            if payload.get("result") != "ACK":
                raise CommandRefused(f"{path}: {payload.get('result')}")

        await self.with_code(code, operation)

    async def arm(self, code: str, sectors: Iterable[int]) -> None:
        """Arm these sectors (activate.cgi). The panel answers in about 1.5 s."""
        await self._command(code, ARM, "zone", sectors)

    async def disarm(self, code: str, sectors: Iterable[int]) -> None:
        """Disarm these sectors (deactivate.cgi)."""
        await self._command(code, DISARM, "zone", sectors)

    async def exclude(self, code: str, inputs: Iterable[int]) -> None:
        """Isolate these inputs (exclude.cgi), until include() or the keypad brings them back."""
        await self._command(code, EXCLUDE, "sensor", inputs)

    async def include(self, code: str, inputs: Iterable[int]) -> None:
        """Bring isolated inputs back (include.cgi)."""
        await self._command(code, INCLUDE, "sensor", inputs)

    async def _keep_refreshing(self) -> None:
        while True:
            await asyncio.sleep(HISTORY_REFRESH_EVERY)
            with suppress(It500WebError):
                await self._request("GET", "/user/refresh.cgi")

    async def read_history(
        self, code: str, period: int
    ) -> tuple[datetime, tuple[HistoryEntry, ...]]:
        """The panel clock and the event history of the last period days, newest first."""
        if period not in HISTORY_PERIODS:
            raise ValueError(f"period must be one of {HISTORY_PERIODS}")

        async def operation() -> tuple[datetime, tuple[HistoryEntry, ...]]:
            clock = await self._get_clock()
            refresher = asyncio.ensure_future(self._keep_refreshing())
            try:
                payload = await self._request(
                    "POST",
                    HISTORY,
                    {"event": 0, "period": period},
                    as_json=True,
                    wait=HISTORY_TIMEOUT,
                )
            finally:
                refresher.cancel()
                with suppress(asyncio.CancelledError):
                    await refresher
            if payload.get("result") != "ACK":
                raise It500WebError(f"{HISTORY}: {payload.get('result')}")
            return clock, parse_history(payload.get("data"))

        return await self.with_code(code, operation)


__all__ = [
    "AccessDenied",
    "CannotConnect",
    "CommandRefused",
    "EmptyStatesError",
    "Identity",
    "InvalidAuth",
    "InvalidCode",
    "It500WebClient",
    "It500WebError",
    "NotReady",
    "PanelBusy",
    "READY_TIMEOUT",
    "RETRY_EVERY",
    "SESSION_DURATION",
    "SETTLE_DELAY",
    "SessionLost",
    "hash_password",
]
