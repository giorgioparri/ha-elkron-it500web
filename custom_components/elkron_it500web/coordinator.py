"""Coordinator: reads the panel in polling or persistent mode.

Persistent (the default): one session kept open, read every second and kept
alive with refresh.cgi; the "release" switch closes it for a few minutes so
the app or the web page can log in.
Polling: one short session per update, held for the session duration; the
module is free in between. The interval is at least three times the duration.

Operations with the user code (clock, history) run through the client's
with_code(), which leaves the session afterwards: in persistent mode the next
update reopens it at the base level.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    AccessDenied,
    CannotConnect,
    InvalidAuth,
    InvalidCode,
    It500WebClient,
    It500WebError,
    PanelBusy,
    SessionLost,
)
from .const import (
    CLOCK_ISSUE,
    CLOCK_TOLERANCE,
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
from .model import EmptyStatesError, HistoryEntry, PanelState, PlantStructure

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
        # Panel clock at the last reading made with the code, as Home Assistant's
        # local time (the panel has no time zone), and its offset from Home
        # Assistant's clock at that moment.
        self.panel_clock: datetime | None = None
        self.clock_offset: int | None = None
        self.clock_read_at: datetime | None = None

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

    async def _with_code[T](self, operation: Callable[[], Awaitable[T]]) -> T:
        """Run a client operation that sends the user code; errors for the user."""
        try:
            return await operation()
        except InvalidCode as err:
            if err.locked_for:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="code_locked",
                    translation_placeholders={"seconds": str(err.locked_for)},
                ) from err
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="invalid_code"
            ) from err
        except AccessDenied as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="access_denied"
            ) from err
        except PanelBusy as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="panel_busy"
            ) from err
        except (CannotConnect, SessionLost) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cannot_connect"
            ) from err
        except It500WebError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="panel_error",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            if self.persistent:
                # with_code() left the open session: reopen it at the base level now.
                self._next_connect = None
                await self.async_request_refresh()

    def clock_info(self) -> dict[str, Any]:
        """The clock fields of a service response."""
        return {
            "panel_clock": self.panel_clock.isoformat() if self.panel_clock else None,
            "clock_offset": self.clock_offset,
        }

    async def async_read_clock(self, code: str) -> dict[str, Any]:
        clock = await self._with_code(lambda: self.client.read_clock(code))
        self._set_clock(clock)
        return self.clock_info()

    async def async_sync_clock(self, code: str) -> dict[str, Any]:
        """Set the panel clock to Home Assistant's local time."""
        now = dt_util.now().replace(microsecond=0, tzinfo=None)
        clock = await self._with_code(lambda: self.client.set_clock(code, now))
        self._set_clock(clock)
        return self.clock_info()

    async def async_get_history(self, code: str, period: int) -> dict[str, Any]:
        result: tuple[datetime, tuple[HistoryEntry, ...]] = await self._with_code(
            lambda: self.client.read_history(code, period)
        )
        clock, entries = result
        self._set_clock(clock)
        return {**self.clock_info(), "entries": [entry.as_dict() for entry in entries]}

    def restore_clock(self, clock: datetime | None, offset: int | None) -> None:
        """Values the sensors kept across a restart, until the next reading."""
        if self.clock_read_at is None:
            self.panel_clock = clock if self.panel_clock is None else self.panel_clock
            self.clock_offset = offset if self.clock_offset is None else self.clock_offset

    def _set_clock(self, clock: datetime) -> None:
        now = dt_util.now()
        self.panel_clock = clock.replace(tzinfo=dt_util.get_default_time_zone())
        self.clock_offset = round((self.panel_clock - now).total_seconds())
        self.clock_read_at = now
        self._update_clock_issue()
        self.async_update_listeners()

    def _update_clock_issue(self) -> None:
        entry = self.config_entry
        issue_id = f"{CLOCK_ISSUE}_{entry.entry_id}"
        if self.clock_offset is None or abs(self.clock_offset) <= CLOCK_TOLERANCE.total_seconds():
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        assert self.panel_clock is not None
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            data={"entry_id": entry.entry_id},
            is_fixable=True,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=CLOCK_ISSUE,
            translation_placeholders={
                "panel_clock": self.panel_clock.strftime("%Y-%m-%d %H:%M"),
                "ha_clock": dt_util.now().strftime("%Y-%m-%d %H:%M"),
            },
        )

    def _last_states(self, reason: str, err: Exception | None = None) -> PanelState:
        """The last states while they are recent, then admit they are unknown."""
        if (
            self.data is None
            or self._last_read is None
            or dt_util.utcnow() - self._last_read > STALE_AFTER
        ):
            raise UpdateFailed(reason) from err
        return self.data
