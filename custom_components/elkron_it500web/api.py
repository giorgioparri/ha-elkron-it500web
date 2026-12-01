"""HTTP client for the IT500WEB web API.

No Home Assistant imports. Every reading is one short session:
cookie-less /sys/info.cgi (free? TRACKID) -> login -> reads -> logout.
The module serves one session at a time, shared with the web page and the
app, so the session is always released, even after an error.

The aiohttp session passed in must not keep cookies (DummyCookieJar): the
TRACKID cookie is handled here, explicitly.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

import aiohttp

from .model import EmptyStatesError, PanelState, PlantStructure, parse_states, parse_structure

FORM = "application/x-www-form-urlencoded; charset=UTF-8"


class It500WebError(Exception):
    """Unexpected answer from the module."""


class CannotConnect(It500WebError):
    """The module could not be reached."""


class InvalidAuth(It500WebError):
    """The web user or password was refused."""


class PanelBusy(It500WebError):
    """Someone else (web page, app, Hi-Connect) holds the only session."""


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
    ) -> None:
        self._session = session
        self._base = f"http://{host}"
        self._user = user
        self._password_hash = password_hash
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._cookie: str | None = None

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
            raise It500WebError(f"{path}: 404, session not valid")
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

    @asynccontextmanager
    async def _logged_in(self) -> AsyncIterator[None]:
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
        try:
            yield
        finally:
            # Best effort: the module drops the session after 120 s anyway.
            with suppress(It500WebError):
                await asyncio.shield(self._request("POST", "/user/logout.cgi", {}))

    async def _get_data(self, path: str) -> dict | None:
        payload = await self._request("GET", path)
        if payload.get("result") != "ACK":
            raise It500WebError(f"{path}: {payload.get('result')}")
        return payload.get("data")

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

    async def read_states(self, structure: PlantStructure) -> PanelState:
        async with self._logged_in():
            global_data = await self._get_data("/spweco/globalstates.cgi") or {}
            detailed = await self._get_data("/spweco/detailedstates.cgi")
            if not detailed:
                # Seen after a Hi-Connect session: reading the structure
                # makes the module prepare the detailed states again.
                await self._get_data("/spweco/plantstructure.cgi")
                detailed = await self._get_data("/spweco/detailedstates.cgi")
            return parse_states(global_data, detailed, structure)


__all__ = [
    "CannotConnect",
    "EmptyStatesError",
    "Identity",
    "InvalidAuth",
    "It500WebClient",
    "It500WebError",
    "PanelBusy",
    "hash_password",
]
