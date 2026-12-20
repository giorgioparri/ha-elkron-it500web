"""Coordinator: reads the panel in polling or persistent mode.

Persistent (the default): one session kept open, read every second and kept
alive with refresh.cgi; the "release" switch closes it for a few minutes so
the app or the web page can log in.
Polling: one short session per update, held for the session duration; the
module is free in between. The interval is at least three times the duration.

Operations with the user code (clock, history, arming, isolation, enables,
contacts) run through the client's with_code(), which leaves the session
afterwards: in persistent mode the next update reopens it at the base level.
The connection test needs no code and runs in the session as it is.

After a command the coordinator holds the input readings for a few seconds
(the module reports freshly isolated inputs as open and in alarm for a
moment) and reports arming or disarming until the armed sectors show the
change. Arming with open inputs, and deleting a contact, need the same
request twice: the first one only lists the open inputs, or says what would
be deleted, and sends nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    AccessDenied,
    CannotConnect,
    CommandRefused,
    ContactMismatch,
    ContactNotFound,
    InvalidAuth,
    InvalidCode,
    It500WebClient,
    It500WebError,
    LevelTooLow,
    NotReady,
    PanelBusy,
    SessionLost,
    UnknownEnableItems,
)
from .const import (
    ARM_MODES,
    CLOCK_ISSUE,
    CLOCK_TOLERANCE,
    CONF_ARM_MODES,
    CONF_INPUTS,
    CONF_MODE,
    CONF_SECTORS,
    CONF_SESSION_DURATION,
    CONFIRM_DELETE_WITHIN,
    CONFIRM_OPEN_WITHIN,
    DEFAULT_MODE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SESSION_DURATION,
    DOMAIN,
    HOLD_INPUTS_AFTER_COMMAND,
    KEEP_ALIVE_EVERY,
    MAX_SCAN_INTERVAL,
    MAX_SESSION_DURATION,
    MIN_SESSION_DURATION,
    MODE_PERSISTENT,
    PERSISTENT_INTERVAL,
    RECONNECT_EVERY,
    RELEASE_FOR,
    STALE_AFTER,
    STALE_AFTER_ERROR,
    TRANSITION_TIMEOUT,
    min_scan_interval,
)
from .model import (
    EmptyStatesError,
    HistoryEntry,
    PanelState,
    PlantStructure,
    WouldDisarmError,
    armed_sectors_of,
    clean_address,
    not_excludable,
    open_inputs,
    sectors_to_arm,
)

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
        # After a command: input readings held until then (see the module docstring).
        self._hold_inputs_until: datetime | None = None
        # "arming" or "disarming" these sectors, until they show or the timeout.
        self._transition: tuple[str, frozenset[int], datetime] | None = None
        # Sectors of an arming refused for open inputs, and until when the same
        # request counts as the confirmation.
        self._confirm: tuple[frozenset[int], datetime] | None = None
        # Contact of a deletion asked once, and until when the same request deletes it.
        self._confirm_delete: tuple[tuple[str, int, str], datetime] | None = None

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
        except (NotReady, CannotConnect) as err:
            # Seen for about a second after each command, and while the module
            # restarts: keep the last states briefly and start a new session.
            _LOGGER.debug("Module not answering: %s", err)
            if self.persistent and self.client.connected:
                # Reconnect at once; a failed reconnection waits RECONNECT_EVERY.
                await self.client.close_session()
                self._next_connect = None
            return self._last_states(f"Module not answering: {err}", err, STALE_AFTER_ERROR)
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (It500WebError, EmptyStatesError) as err:
            raise UpdateFailed(str(err)) from err
        self.busy = False
        self._last_read = dt_util.utcnow()
        return self._after_command(state)

    def _after_command(self, state: PanelState) -> PanelState:
        """Hold the input readings right after a command; end a finished transition."""
        now = dt_util.utcnow()
        if self._hold_inputs_until is not None and now < self._hold_inputs_until:
            if self.data is not None:
                # Keep what was read before, but take the isolation flags: they are right.
                state = replace(
                    state,
                    inputs={
                        number: replace(self.data.inputs.get(number, new), excluded=new.excluded)
                        for number, new in state.inputs.items()
                    },
                )
        else:
            self._hold_inputs_until = None
        if self._transition is not None:
            kind, sectors, _until = self._transition
            armed = state.armed_sectors
            if (kind == "arming" and sectors <= armed) or (
                kind == "disarming" and not sectors & armed
            ):
                self._transition = None
        return state

    def sector_transition(self, sector: int) -> str | None:
        """Arming or disarming, when the pending command concerns this sector."""
        transition = self.transition
        if transition is None or self._transition is None or sector not in self._transition[1]:
            return None
        return transition

    @property
    def transition(self) -> str | None:
        """Arming or disarming, while the panel has not shown the command yet."""
        if self._transition is None:
            return None
        if dt_util.utcnow() >= self._transition[2]:
            self._transition = None
            return None
        return self._transition[0]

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

    async def _with_code[T](
        self, operation: Callable[[], Awaitable[T]], *, leaves_session: bool = True
    ) -> T:
        """Run a client operation that sends the user code; errors for the user.

        leaves_session: False for an operation without code, which keeps the
        open session as it is.
        """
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
        except LevelTooLow as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="master_code_needed"
            ) from err
        except AccessDenied as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="access_denied"
            ) from err
        except UnknownEnableItems as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_enable_items",
                translation_placeholders={
                    "keys": ", ".join(map(str, err.keys)) or "-",
                    "users": ", ".join(map(str, err.users)) or "-",
                },
            ) from err
        except ContactNotFound as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="contact_not_found"
            ) from err
        except ContactMismatch as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="contact_mismatch"
            ) from err
        except PanelBusy as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="panel_busy"
            ) from err
        except (CannotConnect, SessionLost) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cannot_connect"
            ) from err
        except CommandRefused as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_refused"
            ) from err
        except It500WebError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="panel_error",
                translation_placeholders={"error": str(err)},
            ) from err
        finally:
            if self.persistent and leaves_session:
                # with_code() left the open session: reopen it at the base level now.
                self._next_connect = None
                await self.async_request_refresh()

    def arm_modes(self) -> dict[str, frozenset[int]]:
        """The partial modes with sectors chosen in the options, unknown sectors dropped."""
        assert self.structure is not None
        chosen = self.config_entry.options.get(CONF_ARM_MODES, {})
        known = set(self.structure.sectors)
        modes = {
            mode: frozenset(int(n) for n in chosen.get(mode, [])) & known for mode in ARM_MODES
        }
        return {mode: numbers for mode, numbers in modes.items() if numbers}

    def input_name(self, number: int) -> str:
        """The name chosen in the options, or the panel's."""
        assert self.structure is not None
        chosen = self.config_entry.options.get(CONF_INPUTS, {}).get(str(number), {}).get("name")
        item = self.structure.inputs.get(number)
        return chosen or (item.name if item else str(number))

    def sector_name(self, number: int) -> str:
        assert self.structure is not None
        chosen = self.config_entry.options.get(CONF_SECTORS, {}).get(str(number), {}).get("name")
        item = self.structure.sectors.get(number)
        return chosen or (item.name if item else str(number))

    async def _send(
        self,
        command: Callable[[], Awaitable[None]],
        transition: str | None = None,
        sectors: frozenset[int] = frozenset(),
    ) -> None:
        """Send a command with the code; hold the inputs and follow the transition."""

        async def operation() -> None:
            await command()
            now = dt_util.utcnow()
            self._hold_inputs_until = now + HOLD_INPUTS_AFTER_COMMAND
            if transition is not None:
                self._transition = (transition, sectors, now + TRANSITION_TIMEOUT)

        await self._with_code(operation)
        self.async_update_listeners()

    def _expected(self) -> PanelState:
        """The last states, with the armed sectors a pending command will lead to.

        Decisions right after a command (arm again, disarm, isolate) must not use
        the armed sectors read before the panel showed it.
        """
        assert self.data is not None
        transition = self.transition
        if transition is None or self._transition is None:
            return self.data
        sectors = self._transition[1]
        armed = self.data.armed_sectors
        armed = armed | sectors if transition == "arming" else armed - sectors
        return replace(self.data, armed_sectors=frozenset(armed))

    def _confirmed(self, sectors: frozenset[int]) -> bool:
        """True for the second identical request within the confirmation time."""
        now = dt_util.utcnow()
        if self._confirm is not None and self._confirm[0] == sectors and now < self._confirm[1]:
            self._confirm = None
            return True
        self._confirm = (sectors, now + CONFIRM_OPEN_WITHIN)
        return False

    async def async_arm(
        self,
        code: str,
        sectors: Iterable[int],
        *,
        allow_open: bool = False,
        keep_armed: bool = False,
    ) -> list[int]:
        """Arm the sectors not yet armed; returns them. Never disarms a sector.

        keep_armed: the sectors are added to those already armed (a sector's own
        entity); otherwise any other armed sector makes the request fail.
        """
        assert self.structure is not None and self.data is not None
        expected = self._expected()
        target = set(sectors)
        if keep_armed:
            target |= expected.armed_sectors & set(self.structure.sectors)
        try:
            to_arm = sectors_to_arm(expected, self.structure, target)
        except WouldDisarmError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="would_disarm",
                translation_placeholders={
                    "sectors": ", ".join(self.sector_name(n) for n in err.sectors)
                },
            ) from err
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_sectors"
            ) from err
        if not to_arm:
            return []
        open_now = open_inputs(self.data, self.structure, to_arm)
        if open_now and not allow_open and not self._confirmed(to_arm):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="open_inputs",
                translation_placeholders={
                    "inputs": ", ".join(self.input_name(n) for n in open_now),
                    "seconds": str(int(CONFIRM_OPEN_WITHIN.total_seconds())),
                },
            )
        await self._send(lambda: self.client.arm(code, to_arm), "arming", to_arm)
        return sorted(to_arm)

    async def async_disarm(self, code: str, sectors: Iterable[int] | None = None) -> list[int]:
        """Disarm these sectors, or every armed sector; returns those sent."""
        assert self.structure is not None and self.data is not None
        armed = frozenset(self._expected().armed_sectors & set(self.structure.sectors))
        if sectors is not None:
            armed &= frozenset(sectors)
        if not armed:
            return []
        await self._send(lambda: self.client.disarm(code, armed), "disarming", armed)
        return sorted(armed)

    async def async_exclude(self, code: str, inputs: Iterable[int]) -> dict[str, Any]:
        """Isolate inputs, armed sectors included, as the panel allows."""
        assert self.structure is not None and self.data is not None
        numbers = sorted(set(inputs))
        refused = not_excludable(self.structure, numbers)
        if refused or not numbers:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_excludable",
                translation_placeholders={"inputs": ", ".join(self.input_name(n) for n in refused)},
            )
        touched = armed_sectors_of(self._expected(), self.structure, numbers)
        if touched:
            _LOGGER.warning(
                "Isolating inputs %s that belong to armed sectors %s", numbers, list(touched)
            )
        await self._send(lambda: self.client.exclude(code, numbers))
        return {"inputs": numbers, "armed_sectors": list(touched)}

    async def async_include(self, code: str, inputs: Iterable[int]) -> dict[str, Any]:
        """Bring isolated inputs back."""
        assert self.structure is not None and self.data is not None
        numbers = sorted(set(inputs))
        unknown = [n for n in numbers if n not in self.structure.inputs]
        if unknown or not numbers:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_excludable",
                translation_placeholders={"inputs": ", ".join(str(n) for n in unknown)},
            )
        await self._send(lambda: self.client.include(code, numbers))
        return {
            "inputs": numbers,
            "armed_sectors": list(armed_sectors_of(self._expected(), self.structure, numbers)),
        }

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

    async def async_get_enables(self, code: str) -> dict[str, Any]:
        enables = await self._with_code(lambda: self.client.read_enables(code))
        return enables.as_dict()

    async def async_set_enables(
        self,
        code: str,
        *,
        enable_keys: Iterable[int] = (),
        disable_keys: Iterable[int] = (),
        enable_users: Iterable[int] = (),
        disable_users: Iterable[int] = (),
        remote_disarm: bool | None = None,
    ) -> dict[str, Any]:
        """Enable and disable keys and user codes, allow or forbid remote disarm."""
        keys_on, keys_off = set(enable_keys), set(disable_keys)
        users_on, users_off = set(enable_users), set(disable_users)
        both = sorted(keys_on & keys_off) + sorted(users_on & users_off)
        if both:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="enable_conflict",
                translation_placeholders={"numbers": ", ".join(map(str, both))},
            )
        if not (keys_on or keys_off or users_on or users_off) and remote_disarm is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="nothing_to_change"
            )
        enables = await self._with_code(
            lambda: self.client.set_enables(
                code,
                enable_keys=keys_on,
                disable_keys=keys_off,
                enable_users=users_on,
                disable_users=users_off,
                remote_disarm=remote_disarm,
            )
        )
        return enables.as_dict()

    async def async_enable_technician(self, code: str) -> None:
        """Let the technician code into the keypad menu, until any code or key is used."""
        await self._with_code(lambda: self.client.set_enables(code, technician=True))

    async def async_get_contacts(self, code: str) -> dict[str, Any]:
        contacts = await self._with_code(lambda: self.client.read_contacts(code))
        return {"contacts": [contact.as_dict() for contact in contacts]}

    def _check_address(self, kind: str, address: str) -> None:
        try:
            clean_address(kind, address)
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_address",
                translation_placeholders={"kind": kind},
            ) from err

    async def async_edit_contact(
        self, code: str, kind: str, number: int, address: str
    ) -> dict[str, Any]:
        """Change the address of a contact; it keeps its events and sectors."""
        self._check_address(kind, address)
        contact = await self._with_code(
            lambda: self.client.edit_contact(code, kind, number, address)
        )
        return {"contact": contact.as_dict()}

    async def async_delete_contact(
        self, code: str, kind: str, number: int, address: str
    ) -> dict[str, Any]:
        """Delete a contact: the same request twice within the confirmation time.

        The first one sends nothing. The panel then deletes the contact only when
        its address is the one given.
        """
        key = (kind, number, address.strip().lower().replace(" ", ""))
        now = dt_util.utcnow()
        pending = self._confirm_delete
        if pending is None or pending[0] != key or now >= pending[1]:
            self._confirm_delete = (key, now + CONFIRM_DELETE_WITHIN)
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="confirm_delete",
                translation_placeholders={
                    "kind": kind,
                    "number": str(number),
                    "seconds": str(int(CONFIRM_DELETE_WITHIN.total_seconds())),
                },
            )
        self._confirm_delete = None
        contact = await self._with_code(
            lambda: self.client.delete_contact(code, kind, number, address)
        )
        return {"deleted": contact.as_dict()}

    async def async_test_connection(self) -> dict[str, Any]:
        """Internet, VPN and a test email to every address; no code needed."""
        result = await self._with_code(self.client.test_connection, leaves_session=False)
        return result.as_dict()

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

    def _last_states(
        self, reason: str, err: Exception | None = None, max_age: timedelta = STALE_AFTER
    ) -> PanelState:
        """The last states while they are recent, then admit they are unknown."""
        if (
            self.data is None
            or self._last_read is None
            or dt_util.utcnow() - self._last_read > max_age
        ):
            raise UpdateFailed(reason) from err
        return self.data
