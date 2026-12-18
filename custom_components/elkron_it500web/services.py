"""Actions that need the user code: read or set the panel clock, read the event history.

The code is a field of each call and is never stored or logged. An accepted
code can add a "valid code" entry to the panel's own history.
"""

from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import (
    ATTR_CODE,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_PERIOD,
    CODE_PATTERN,
    DEFAULT_HISTORY_PERIOD,
    DOMAIN,
    SERVICE_GET_HISTORY,
    SERVICE_READ_CLOCK,
    SERVICE_SYNC_CLOCK,
)
from .coordinator import ElkronCoordinator
from .model import HISTORY_PERIODS

# vol.Match: its error does not repeat the value, so a mistyped code is not echoed.
_CODE = vol.All(cv.string, vol.Match(CODE_PATTERN))

CLOCK_SCHEMA = vol.Schema(
    {vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string, vol.Required(ATTR_CODE): _CODE}
)
HISTORY_SCHEMA = CLOCK_SCHEMA.extend(
    {
        vol.Optional(ATTR_PERIOD, default=DEFAULT_HISTORY_PERIOD): vol.All(
            vol.Coerce(int), vol.In(HISTORY_PERIODS)
        )
    }
)


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> ElkronCoordinator:
    entry = hass.config_entries.async_get_entry(call.data[ATTR_CONFIG_ENTRY_ID])
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_found")
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
    return entry.runtime_data


async def _read_clock(call: ServiceCall) -> ServiceResponse:
    result = await _coordinator(call.hass, call).async_read_clock(call.data[ATTR_CODE])
    return result if call.return_response else None


async def _sync_clock(call: ServiceCall) -> ServiceResponse:
    result = await _coordinator(call.hass, call).async_sync_clock(call.data[ATTR_CODE])
    return result if call.return_response else None


async def _get_history(call: ServiceCall) -> ServiceResponse:
    return await _coordinator(call.hass, call).async_get_history(
        call.data[ATTR_CODE], call.data[ATTR_PERIOD]
    )


def async_setup_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN, SERVICE_READ_CLOCK, _read_clock, CLOCK_SCHEMA, SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, SERVICE_SYNC_CLOCK, _sync_clock, CLOCK_SCHEMA, SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, SERVICE_GET_HISTORY, _get_history, HISTORY_SCHEMA, SupportsResponse.ONLY
    )
