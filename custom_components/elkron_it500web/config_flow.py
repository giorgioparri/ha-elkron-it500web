"""Config and options flow.

Connection first, then the reading mode (a persistent session, the default,
or polling, with its session duration and interval), then one page with a
name per input, one with a type per input, one with a name per sector, one
with a device class per sector ("automatic" follows its inputs), and one with
the sectors of each partial arming mode (home, night, vacation; a mode left
empty is not offered).
In polling mode the interval must be at least three times the session
duration, so the module stays free most of the time. Every field is prefilled with what the
panel returns: nothing is guessed from the panel's names. The option pages are
the same, so names and types can be changed later.

Field labels are built from the panel data ("07 · <panel name>"), so they
have no translation: the step descriptions explain them.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import aiohttp
import probatio as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_SCAN_INTERVAL, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    CannotConnect,
    Identity,
    InvalidAuth,
    It500WebClient,
    It500WebError,
    PanelBusy,
    hash_password,
)
from .const import (
    ARM_MODES,
    CONF_ARM_MODES,
    CONF_FIRMWARE,
    CONF_INPUTS,
    CONF_MODE,
    CONF_MODEL,
    CONF_PASSWORD_HASH,
    CONF_REREAD,
    CONF_SECTORS,
    CONF_SESSION_DURATION,
    DEFAULT_INPUT_TYPE,
    DEFAULT_MODE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SESSION_DURATION,
    DOMAIN,
    INPUT_TYPES,
    MAX_SCAN_INTERVAL,
    MAX_SESSION_DURATION,
    MIN_SCAN_INTERVAL,
    MIN_SESSION_DURATION,
    MODE_POLLING,
    MODES,
    SECTOR_CLASSES,
    min_scan_interval,
)
from .model import PlantStructure

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
TYPE_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=INPUT_TYPES, translation_key="input_type", mode=SelectSelectorMode.DROPDOWN
    )
)
# "auto": no class stored, the sector's inputs decide.
SECTOR_AUTO = "auto"
SECTOR_CLASS_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[SECTOR_AUTO, *SECTOR_CLASSES],
        translation_key="sector_class",
        mode=SelectSelectorMode.DROPDOWN,
    )
)
MODE_SELECTOR = SelectSelector(
    SelectSelectorConfig(options=MODES, translation_key="mode", mode=SelectSelectorMode.LIST)
)
DURATION_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=MIN_SESSION_DURATION,
        max=MAX_SESSION_DURATION,
        step=1,
        unit_of_measurement="s",
        mode=NumberSelectorMode.BOX,
    )
)
INTERVAL_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=MIN_SCAN_INTERVAL,
        max=MAX_SCAN_INTERVAL,
        step=1,
        unit_of_measurement="s",
        mode=NumberSelectorMode.BOX,
    )
)


def _label(number: int, text: str) -> str:
    return f"{number:02d} · {text}"


def _number(label: str) -> int:
    return int(label.split(" ", 1)[0])


async def _read_panel(host: str, user: str, password_hash: str) -> tuple[Identity, PlantStructure]:
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as session:
        client = It500WebClient(session, host, user, password_hash)
        identity = await client.read_identity()
        structure = await client.read_structure()
    return identity, structure


def _error_key(err: Exception) -> str:
    if isinstance(err, PanelBusy):
        return "panel_busy"
    if isinstance(err, InvalidAuth):
        return "invalid_auth"
    if isinstance(err, CannotConnect):
        return "cannot_connect"
    return "unknown"


class _SharedSteps:
    """Polling settings, input names, input types and sector names: both flows."""

    _structure: PlantStructure
    _inputs: dict[str, dict[str, str]]
    _sectors: dict[str, dict[str, str]]
    _arm_modes: dict[str, list[int]]
    _mode: str
    _session_duration: int
    _scan_interval: int

    async def _async_finish(self) -> ConfigFlowResult:
        raise NotImplementedError

    async def _async_after_mode(self) -> ConfigFlowResult:
        if self._mode == MODE_POLLING:
            return await self.async_step_polling()
        return await self.async_step_input_names()

    async def async_step_polling(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._session_duration = int(user_input[CONF_SESSION_DURATION])
            self._scan_interval = int(user_input[CONF_SCAN_INTERVAL])
            if self._scan_interval >= min_scan_interval(self._session_duration):
                return await self.async_step_input_names()
            errors[CONF_SCAN_INTERVAL] = "interval_too_short"
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SESSION_DURATION, default=self._session_duration
                ): DURATION_SELECTOR,
                vol.Required(CONF_SCAN_INTERVAL, default=self._scan_interval): INTERVAL_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="polling",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "min_interval": str(min_scan_interval(self._session_duration))
            },
        )

    async def async_step_input_names(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            for label, name in user_input.items():
                self._inputs.setdefault(str(_number(label)), {})["name"] = name.strip()
            return await self.async_step_input_types()
        schema = {
            vol.Required(
                _label(number, item.name),
                default=self._inputs.get(str(number), {}).get("name", item.name),
            ): str
            for number, item in sorted(self._structure.inputs.items())
        }
        return self.async_show_form(step_id="input_names", data_schema=vol.Schema(schema))

    async def async_step_input_types(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            for label, kind in user_input.items():
                self._inputs.setdefault(str(_number(label)), {})["type"] = kind
            return await self.async_step_sectors()
        schema = {
            vol.Required(
                _label(number, self._inputs.get(str(number), {}).get("name") or item.name),
                default=self._inputs.get(str(number), {}).get("type", DEFAULT_INPUT_TYPE),
            ): TYPE_SELECTOR
            for number, item in sorted(self._structure.inputs.items())
        }
        return self.async_show_form(step_id="input_types", data_schema=vol.Schema(schema))

    async def async_step_sectors(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            for label, name in user_input.items():
                self._sectors.setdefault(str(_number(label)), {})["name"] = name.strip()
            return await self.async_step_sector_types()
        schema = {
            vol.Required(
                _label(number, item.name),
                default=self._sectors.get(str(number), {}).get("name", item.name),
            ): str
            for number, item in sorted(self._structure.sectors.items())
        }
        return self.async_show_form(step_id="sectors", data_schema=vol.Schema(schema))

    def _sector_label(self, number: int) -> str:
        name = self._sectors.get(str(number), {}).get("name")
        return _label(number, name or self._structure.sectors[number].name)

    async def async_step_sector_types(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            for label, kind in user_input.items():
                sector = self._sectors.setdefault(str(_number(label)), {})
                if kind == SECTOR_AUTO:
                    sector.pop("class", None)
                else:
                    sector["class"] = kind
            return await self.async_step_arm_modes()
        schema = {
            vol.Required(
                self._sector_label(number),
                default=self._sectors.get(str(number), {}).get("class", SECTOR_AUTO),
            ): SECTOR_CLASS_SELECTOR
            for number in sorted(self._structure.sectors)
        }
        return self.async_show_form(step_id="sector_types", data_schema=vol.Schema(schema))

    async def async_step_arm_modes(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        known = set(self._structure.sectors)
        if user_input is not None:
            self._arm_modes = {
                mode: sorted(int(n) for n in user_input.get(mode, []) if int(n) in known)
                for mode in ARM_MODES
            }
            return await self._async_finish()
        selector = SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=str(number), label=self._sector_label(number))
                    for number in sorted(known)
                ],
                multiple=True,
                mode=SelectSelectorMode.LIST,
            )
        )
        schema = {
            vol.Optional(
                mode,
                default=[str(n) for n in self._arm_modes.get(mode, []) if n in known],
            ): selector
            for mode in ARM_MODES
        }
        return self.async_show_form(step_id="arm_modes", data_schema=vol.Schema(schema))


class ElkronConfigFlow(_SharedSteps, ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._title = ""
        self._inputs = {}
        self._sectors = {}
        self._arm_modes = {}
        self._mode = DEFAULT_MODE
        self._session_duration = DEFAULT_SESSION_DURATION
        self._scan_interval = DEFAULT_SCAN_INTERVAL

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            password_hash = hash_password(user_input[CONF_PASSWORD])
            try:
                identity, structure = await _read_panel(
                    user_input[CONF_HOST], user_input[CONF_USERNAME], password_hash
                )
            except It500WebError as err:
                errors["base"] = _error_key(err)
            else:
                await self.async_set_unique_id(identity.mac or None)
                self._abort_if_unique_id_configured(updates={CONF_HOST: user_input[CONF_HOST]})
                self._structure = structure
                self._title = identity.model or "Elkron"
                self._data = {
                    CONF_HOST: user_input[CONF_HOST],
                    CONF_USERNAME: user_input[CONF_USERNAME],
                    CONF_PASSWORD_HASH: password_hash,
                    CONF_MODEL: identity.model,
                    CONF_FIRMWARE: identity.firmware,
                }
                return await self.async_step_mode()
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST): str,
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def async_step_mode(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._mode = user_input[CONF_MODE]
            return await self._async_after_mode()
        schema = vol.Schema({vol.Required(CONF_MODE, default=self._mode): MODE_SELECTOR})
        return self.async_show_form(step_id="mode", data_schema=schema)

    async def _async_finish(self) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._title,
            data=self._data,
            options={
                CONF_MODE: self._mode,
                CONF_SESSION_DURATION: self._session_duration,
                CONF_SCAN_INTERVAL: self._scan_interval,
                CONF_INPUTS: self._inputs,
                CONF_SECTORS: self._sectors,
                CONF_ARM_MODES: self._arm_modes,
            },
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            password_hash = hash_password(user_input[CONF_PASSWORD])
            try:
                await _read_panel(entry.data[CONF_HOST], entry.data[CONF_USERNAME], password_hash)
            except It500WebError as err:
                errors["base"] = _error_key(err)
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD_HASH: password_hash}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR}),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ElkronOptionsFlow()


class ElkronOptionsFlow(_SharedSteps, OptionsFlow):
    def __init__(self) -> None:
        self._arm_modes = {}
        self._mode = DEFAULT_MODE
        self._session_duration = DEFAULT_SESSION_DURATION
        self._scan_interval = DEFAULT_SCAN_INTERVAL

    async def _async_read_structure(self) -> PlantStructure:
        entry = self.config_entry
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is not None:
            # Same client as the coordinator: works inside a persistent session too.
            return await coordinator.client.read_structure()
        _, structure = await _read_panel(
            entry.data[CONF_HOST], entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD_HASH]
        )
        return structure

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        errors: dict[str, str] = {}
        current_mode = entry.options.get(CONF_MODE, DEFAULT_MODE)
        if user_input is not None:
            self._mode = user_input[CONF_MODE]
            self._session_duration = min(
                max(
                    int(entry.options.get(CONF_SESSION_DURATION, DEFAULT_SESSION_DURATION)),
                    MIN_SESSION_DURATION,
                ),
                MAX_SESSION_DURATION,
            )
            self._scan_interval = min(
                max(
                    int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)),
                    min_scan_interval(self._session_duration),
                ),
                MAX_SCAN_INTERVAL,
            )
            self._inputs = {k: dict(v) for k, v in entry.options.get(CONF_INPUTS, {}).items()}
            self._sectors = {k: dict(v) for k, v in entry.options.get(CONF_SECTORS, {}).items()}
            self._arm_modes = {
                mode: list(numbers)
                for mode, numbers in entry.options.get(CONF_ARM_MODES, {}).items()
            }
            coordinator = getattr(entry, "runtime_data", None)
            if user_input.get(CONF_REREAD) or coordinator is None:
                try:
                    self._structure = await self._async_read_structure()
                except It500WebError as err:
                    errors["base"] = _error_key(err)
            else:
                self._structure = coordinator.structure
            if not errors:
                return await self._async_after_mode()
        schema = vol.Schema(
            {
                vol.Required(CONF_MODE, default=current_mode): MODE_SELECTOR,
                vol.Optional(CONF_REREAD, default=False): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def _async_finish(self) -> ConfigFlowResult:
        return self.async_create_entry(
            data={
                CONF_MODE: self._mode,
                CONF_SESSION_DURATION: self._session_duration,
                CONF_SCAN_INTERVAL: self._scan_interval,
                CONF_INPUTS: self._inputs,
                CONF_SECTORS: self._sectors,
                CONF_ARM_MODES: self._arm_modes,
            }
        )
