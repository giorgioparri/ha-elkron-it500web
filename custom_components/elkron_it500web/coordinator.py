"""Polling coordinator: one short panel session per update."""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import InvalidAuth, It500WebClient, It500WebError, PanelBusy
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN, STALE_AFTER
from .model import EmptyStatesError, PanelState, PlantStructure

_LOGGER = logging.getLogger(__name__)

type ElkronConfigEntry = ConfigEntry[ElkronCoordinator]


class ElkronCoordinator(DataUpdateCoordinator[PanelState]):
    """Reads the panel with a login/read/logout cycle and leaves it free in between."""

    config_entry: ElkronConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: ElkronConfigEntry, client: It500WebClient
    ) -> None:
        interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )
        self.client = client
        self.structure: PlantStructure | None = None
        self.busy = False
        self._last_read = None

    async def _async_setup(self) -> None:
        try:
            self.structure = await self.client.read_structure()
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except It500WebError as err:
            raise UpdateFailed(f"Cannot read the panel structure: {err}") from err

    async def _async_update_data(self) -> PanelState:
        assert self.structure is not None
        try:
            state = await self.client.read_states(self.structure)
        except PanelBusy as err:
            # The web page or the app is using the only session: keep the last
            # states for a while, then admit they are unknown.
            self.busy = True
            if self.data is None or self._last_read is None:
                raise UpdateFailed(f"Panel busy: {err}") from err
            if dt_util.utcnow() - self._last_read > STALE_AFTER:
                raise UpdateFailed("Panel busy for too long, states unknown") from err
            return self.data
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (It500WebError, EmptyStatesError) as err:
            raise UpdateFailed(str(err)) from err
        self.busy = False
        self._last_read = dt_util.utcnow()
        return state
