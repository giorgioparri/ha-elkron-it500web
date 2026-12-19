"""Actions that need the user code.

Read or set the panel clock, read the event history, arm sectors (with the
option to arm even with open inputs, for automations), isolate inputs and
bring them back. The code is a field of each call and is never stored or
logged. An accepted code can add a "valid code" entry to the panel's own
history.
"""

from __future__ import annotations

import probatio as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .const import (
    ARM_SERVICE_MODES,
    ATTR_ALLOW_OPEN,
    ATTR_CODE,
    ATTR_CONFIG_ENTRY_ID,
    ATTR_INPUTS,
    ATTR_MODE,
    ATTR_PERIOD,
    ATTR_SECTORS,
    CODE_PATTERN,
    DEFAULT_HISTORY_PERIOD,
    DOMAIN,
    SERVICE_ARM,
    SERVICE_EXCLUDE,
    SERVICE_GET_HISTORY,
    SERVICE_INCLUDE,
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


ARM_SCHEMA = vol.All(
    CLOCK_SCHEMA.extend(
        {
            vol.Exclusive(ATTR_MODE, "what"): vol.In(ARM_SERVICE_MODES),
            vol.Exclusive(ATTR_SECTORS, "what"): vol.All(
                cv.ensure_list, [vol.Coerce(int)], vol.Length(min=1)
            ),
            vol.Optional(ATTR_ALLOW_OPEN, default=False): cv.boolean,
        }
    ),
    cv.has_at_least_one_key(ATTR_MODE, ATTR_SECTORS),
)
INPUTS_SCHEMA = vol.Schema(
    {vol.Required(ATTR_INPUTS): cv.entity_ids, vol.Required(ATTR_CODE): _CODE}
)
INPUT_KEY = "_input_"


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> ElkronCoordinator:
    return _loaded(hass, call.data[ATTR_CONFIG_ENTRY_ID])


def _loaded(hass: HomeAssistant, entry_id: str) -> ElkronCoordinator:
    entry = hass.config_entries.async_get_entry(entry_id)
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


async def _arm(call: ServiceCall) -> ServiceResponse:
    coordinator = _coordinator(call.hass, call)
    assert coordinator.structure is not None
    sectors = set(call.data.get(ATTR_SECTORS, []))
    mode = call.data.get(ATTR_MODE)
    if mode == "away":
        sectors = set(coordinator.structure.sectors)
    elif mode is not None:
        modes = coordinator.arm_modes()
        if mode not in modes:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="mode_not_configured",
                translation_placeholders={"mode": mode},
            )
        sectors = set(modes[mode])
    armed = await coordinator.async_arm(
        call.data[ATTR_CODE], sectors, allow_open=call.data[ATTR_ALLOW_OPEN]
    )
    return {"sectors": armed} if call.return_response else None


def _inputs(call: ServiceCall) -> tuple[ElkronCoordinator, list[int]]:
    """The coordinator and the input numbers of the input entities named in the call."""
    registry = er.async_get(call.hass)
    entry_ids: set[str] = set()
    numbers: list[int] = []
    for entity_id in call.data[ATTR_INPUTS]:
        item = registry.async_get(entity_id)
        if (
            item is None
            or item.platform != DOMAIN
            or item.config_entry_id is None
            or INPUT_KEY not in item.unique_id
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="not_an_input",
                translation_placeholders={"entity_id": entity_id},
            )
        entry_ids.add(item.config_entry_id)
        numbers.append(int(item.unique_id.rsplit(INPUT_KEY, 1)[1]))
    if len(entry_ids) != 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="one_panel")
    return _loaded(call.hass, entry_ids.pop()), numbers


async def _exclude(call: ServiceCall) -> ServiceResponse:
    coordinator, numbers = _inputs(call)
    result = await coordinator.async_exclude(call.data[ATTR_CODE], numbers)
    return result if call.return_response else None


async def _include(call: ServiceCall) -> ServiceResponse:
    coordinator, numbers = _inputs(call)
    result = await coordinator.async_include(call.data[ATTR_CODE], numbers)
    return result if call.return_response else None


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
    hass.services.async_register(DOMAIN, SERVICE_ARM, _arm, ARM_SCHEMA, SupportsResponse.OPTIONAL)
    hass.services.async_register(
        DOMAIN, SERVICE_EXCLUDE, _exclude, INPUTS_SCHEMA, SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN, SERVICE_INCLUDE, _include, INPUTS_SCHEMA, SupportsResponse.OPTIONAL
    )
