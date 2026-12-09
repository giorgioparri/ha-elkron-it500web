"""Coordinator: reads the panel in polling or persistent mode.

Persistent (the default): one session kept open, read every second and kept
alive with refresh.cgi; the "release" switch closes it for a few minutes so
the app or the web page can log in.
Polling: one short session per update, held for the session duration; the
module is free in between. The interval is at least three times the duration.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import InvalidAuth, It500WebClient, It500WebError, PanelBusy, SessionLost
from .const import (
    CONF_MODE,
    CONF_SESSION_DURATION,
    DEFAULT_MODE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SESSION_DURATION,
    DOMAIN,
    KEEP_ALIVE_EVERY,
    MAX_SCAN_INTERVAL,
    MAX_SESSION_DURATION,
    MIN_SESSION_DURATION,
    MODE_PERSISTENT,
    PERSISTENT_INTERVAL,
    RECONNECT_EVERY,
    RELEASE_FOR,
    STALE_AFTER,
    min_scan_interval,
)
from .model import EmptyStatesError, PanelState, PlantStructure

_LOGGER = logging.getLogger(__name__)

type ElkronConfigEntry = ConfigEntry[ElkronCoordinator]


def session_duration(entry: ConfigEntry) -> int:
    """Polling mode: seconds each short session is held, within the limits."""
    duration = int(entry.options.get(CONF_SESSION_DURATION, DEFAULT_SESSION_DURATION))
    return min(max(duration, MIN_SESSION_DURATION), MAX_SESSION_DURATION)


class ElkronCoordinator(DataUpdateCoordinator[PanelState]):
    """Keeps the panel states, and the module free whenever the mode allows."""

    config_entry: ElkronConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ElkronConfigEntry, client: It500WebClient
    ) -> None:
        self.persistent = entry.options.get(CONF_MODE, DEFAULT_MODE) == MODE_PERSISTENT
        if self.persistent:
            interval = PERSISTENT_INTERVAL
        else:
            duration = session_duration(entry)
            seconds = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            seconds = min(max(int(seconds), min_scan_interval(duration)), MAX_SCAN_INTERVAL)
            interval = timedelta(seconds=seconds)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=interval,
        )
        self.client = client
        self.structure: PlantStructure | None = None
        self.busy = False
        self._last_read: datetime | None = None
        self._released_until: datetime | None = None
        self._next_connect: datetime | None = None
        self._last_keep_alive: datetime | None = None

    @property
    def released(self) -> bool:
        """Persistent mode only: the session is closed on request for a while."""
        return self._released_until is not None and dt_util.utcnow() < self._released_until

    async def async_release(self) -> None:
        self._released_until = dt_util.utcnow() + RELEASE_FOR
        await self.client.close_session()
        _LOGGER.debug("Module released until %s", self._released_until)
        self.async_update_listeners()

    async def async_resume(self) -> None:
        self._released_until = None
        self._next_connect = None
        await self.async_request_refresh()

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        await self.client.close_session()

    async def _async_setup(self) -> None:
        try:
            self.structure = await self.client.read_structure()
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except It500WebError as err:
            raise UpdateFailed(f"Cannot read the panel structure: {err}") from err

    async def _async_update_data(self) -> PanelState:
        assert self.structure is not None
        if self.persistent and self.released:
            await self.client.close_session()
            self.busy = False
            return self._last_states("Module released, states unknown")
        try:
            if self.persistent:
                state = await self._read_persistent()
                if state is None:
                    return self._last_states("Waiting to reconnect")
            else:
                state = await self.client.read_states(self.structure)
        except PanelBusy as err:
            # The web page or the app is using the only session.
            self.busy = True
            return self._last_states(f"Panel busy: {err}", err)
        except SessionLost as err:
            # Persistent mode: dropped by the module. Reconnect on the next update.
            _LOGGER.debug("Session lost: %s", err)
            self._next_connect = None
            return self._last_states(f"Session lost: {err}", err)
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (It500WebError, EmptyStatesError) as err:
            raise UpdateFailed(str(err)) from err
        self.busy = False
        self._last_read = dt_util.utcnow()
        return state

    async def _read_persistent(self) -> PanelState | None:
        """States from the open session; None while waiting to reconnect."""
        assert self.structure is not None
        now = dt_util.utcnow()
        self._released_until = None
        if not self.client.connected:
            if self._next_connect is not None and now < self._next_connect:
                return None
            self._next_connect = now + RECONNECT_EVERY
            await self.client.open_session()
            _LOGGER.debug("Session opened")
            self._next_connect = None
            self._last_keep_alive = now
        elif self._last_keep_alive is None or now - self._last_keep_alive >= KEEP_ALIVE_EVERY:
            await self.client.keep_alive()
            self._last_keep_alive = now
        return await self.client.read_open_states(self.structure)

    def _last_states(self, reason: str, err: Exception | None = None) -> PanelState:
        """The last states while they are recent, then admit they are unknown."""
        if (
            self.data is None
            or self._last_read is None
            or dt_util.utcnow() - self._last_read > STALE_AFTER
        ):
            raise UpdateFailed(reason) from err
        return self.data
