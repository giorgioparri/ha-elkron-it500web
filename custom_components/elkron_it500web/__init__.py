"""Elkron MP500 alarm panels through the IT500WEB network module."""

from __future__ import annotations

from aiohttp import DummyCookieJar
from homeassistant.const import CONF_HOST, CONF_USERNAME, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import It500WebClient
from .const import CONF_PASSWORD_HASH
from .coordinator import ElkronConfigEntry, ElkronCoordinator, session_duration

PLATFORMS = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.EVENT,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: ElkronConfigEntry) -> bool:
    # The client sends the TRACKID cookie itself: the session must not keep cookies.
    session = async_create_clientsession(hass, cookie_jar=DummyCookieJar())
    client = It500WebClient(
        session,
        entry.data[CONF_HOST],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD_HASH],
        session_duration=session_duration(entry),
    )
    coordinator = ElkronCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()

    # Home Assistant does not unload config entries when it stops: close an
    # open session explicitly, or the module stays locked for 120 s.
    async def _async_close_session(_event: Event) -> None:
        await coordinator.client.close_session()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_close_session)
    )
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ElkronConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        # Stop the updates and log out now: the HTTP session is closed right
        # after this returns, too late for the logout.
        await entry.runtime_data.async_shutdown()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: ElkronConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
