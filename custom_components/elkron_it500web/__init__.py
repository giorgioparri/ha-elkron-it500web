"""Elkron MP500 alarm panels through the IT500WEB network module."""

from __future__ import annotations

from aiohttp import DummyCookieJar
from homeassistant.const import CONF_HOST, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import It500WebClient
from .const import CONF_PASSWORD_HASH
from .coordinator import ElkronConfigEntry, ElkronCoordinator

PLATFORMS = [Platform.ALARM_CONTROL_PANEL, Platform.BINARY_SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ElkronConfigEntry) -> bool:
    # The client sends the TRACKID cookie itself: the session must not keep cookies.
    session = async_create_clientsession(hass, cookie_jar=DummyCookieJar())
    client = It500WebClient(
        session,
        entry.data[CONF_HOST],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD_HASH],
    )
    coordinator = ElkronCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ElkronConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: ElkronConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
