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

The aiohttp session passed in must not keep cookies (DummyCookieJar): the
TRACKID cookie is handled here, explicitly.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

import aiohttp

from .model import EmptyStatesError, PanelState, PlantStructure, parse_states, parse_structure

_LOGGER = logging.getLogger(__name__)

FORM = "application/x-www-form-urlencoded; charset=UTF-8"
DETAILED = "/spweco/detailedstates.cgi"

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
        self, method: str, path: str, body: dict | None = None, *, cookie: bool = True
    ) -> dict:
        headers = {}
        if cookie and self._cookie:
            headers["Cookie"] = f"TRACKID={self._cookie}"
        data = None
        if body is not None:
            data = json.dumps(body)
            headers["Content-Type"] = FORM
        try:
            async with self._session.request(
                method, self._base + path, data=data, headers=headers, timeout=self._timeout
            ) as response:
                status = response.status
                text = await response.text()
                set_cookie = response.headers.get("Set-Cookie", "")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect(f"{path}: {err!r}") from err
        if "TRACKID=" in set_cookie:
            self._cookie = set_cookie.split("TRACKID=", 1)[1].split(";", 1)[0]
        if status == 404:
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
        """Read from a session that is already fresh."""
        return await self._read_states(structure, await self._get_data(DETAILED))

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


__all__ = [
    "CannotConnect",
    "EmptyStatesError",
    "Identity",
    "InvalidAuth",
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
