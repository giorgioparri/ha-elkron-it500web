"""Repair flow: set the panel clock to Home Assistant's time, with the user code."""

from __future__ import annotations

import re

import voluptuous as vol
from homeassistant.components.repairs import RepairsFlow, RepairsFlowResult
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import ATTR_CODE, CODE_PATTERN, DOMAIN

# Errors of the coordinator shown as they are in the form; anything else is "unknown".
FORM_ERRORS = {"invalid_code", "code_locked", "access_denied", "panel_busy", "cannot_connect"}


class ClockFixFlow(RepairsFlow):
    """Ask the user code, then synchronise the clock; the issue clears on success."""

    def __init__(self, entry_id: str) -> None:
        self._entry_id = entry_id

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None or entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input[ATTR_CODE].strip()
            if not re.fullmatch(CODE_PATTERN, code):
                errors[ATTR_CODE] = "code_format"
            else:
                try:
                    await entry.runtime_data.async_sync_clock(code)
                except HomeAssistantError as err:
                    key = err.translation_key
                    errors["base"] = key if key in FORM_ERRORS else "unknown"
                else:
                    return self.async_create_entry(data={})
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, self.issue_id)
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(ATTR_CODE): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            description_placeholders=issue.translation_placeholders if issue else None,
            errors=errors,
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, str | int | float | None] | None
) -> RepairsFlow:
    return ClockFixFlow(str((data or {})["entry_id"]))
