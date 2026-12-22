"""配置流程：首次添加与选项设置（参数页 + 监测对象选择页）。"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult
import homeassistant.helpers.config_validation as cv

from .const import (
    CONF_EXCLUDE_DOMAINS,
    CONF_EXCLUDED_ADDONS,
    CONF_EXCLUDED_ENTRIES,
    CONF_MAX_RETRIES,
    CONF_MONITOR_ADDONS,
    CONF_MONITOR_ENTRIES,
    CONF_MONITOR_NEVER_LOADED,
    CONF_MSGTYPE,
    CONF_NOTIFY_RECOVERY,
    CONF_RETRY_INTERVAL,
    CONF_SCAN_INTERVAL,
    CONF_SELECTED_ADDONS,
    CONF_SELECTED_ENTRIES,
    CONF_STARTUP_DELAY,
    CONF_WEBHOOK,
    DEFAULT_EXCLUDE_DOMAINS,
    DEFAULT_MAX_RETRIES,
    DEFAULT_MONITOR_ADDONS,
    DEFAULT_MONITOR_ENTRIES,
    DEFAULT_MONITOR_NEVER_LOADED,
    DEFAULT_MSGTYPE,
    DEFAULT_NOTIFY_RECOVERY,
    DEFAULT_RETRY_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_STARTUP_DELAY,
    DEFAULT_WEBHOOK,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


def _init_schema(defaults: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_WEBHOOK, default=defaults.get(CONF_WEBHOOK, DEFAULT_WEBHOOK)
            ): cv.string,
            vol.Required(
                CONF_MSGTYPE, default=defaults.get(CONF_MSGTYPE, DEFAULT_MSGTYPE)
            ): vol.In(["text", "markdown"]),
            vol.Required(
                CONF_MAX_RETRIES, default=defaults.get(CONF_MAX_RETRIES, DEFAULT_MAX_RETRIES)
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=20)),
            vol.Required(
                CONF_RETRY_INTERVAL,
                default=defaults.get(CONF_RETRY_INTERVAL, DEFAULT_RETRY_INTERVAL),
            ): vol.All(vol.Coerce(int), vol.Range(min=10, max=3600)),
            vol.Required(
                CONF_SCAN_INTERVAL, default=defaults.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ): vol.All(vol.Coerce(int), vol.Range(min=10, max=3600)),
            vol.Required(
                CONF_STARTUP_DELAY,
                default=defaults.get(CONF_STARTUP_DELAY, DEFAULT_STARTUP_DELAY),
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=600)),
            vol.Required(
                CONF_NOTIFY_RECOVERY,
                default=defaults.get(CONF_NOTIFY_RECOVERY, DEFAULT_NOTIFY_RECOVERY),
            ): cv.boolean,
            vol.Required(
                CONF_MONITOR_NEVER_LOADED,
                default=defaults.get(CONF_MONITOR_NEVER_LOADED, DEFAULT_MONITOR_NEVER_LOADED),
            ): cv.boolean,
            vol.Required(
                CONF_MONITOR_ENTRIES,
                default=defaults.get(CONF_MONITOR_ENTRIES, DEFAULT_MONITOR_ENTRIES),
            ): cv.boolean,
            vol.Required(
                CONF_MONITOR_ADDONS,
                default=defaults.get(CONF_MONITOR_ADDONS, DEFAULT_MONITOR_ADDONS),
            ): cv.boolean,
            vol.Optional(
                CONF_EXCLUDE_DOMAINS,
                default=defaults.get(CONF_EXCLUDE_DOMAINS, DEFAULT_EXCLUDE_DOMAINS),
            ): cv.string,
        }
    )


def _entry_options(hass: HomeAssistant, self_entry_id: str) -> dict[str, str]:
    entries = [
        e
        for e in hass.config_entries.async_entries()
        if e.entry_id != self_entry_id and not getattr(e, "disabled_by", None)
    ]
    return {e.entry_id: f"{e.title}（{e.domain}）" for e in entries}


def _hassio_module(hass: HomeAssistant) -> Any | None:
    return getattr(getattr(hass, "components", None), "hassio", None)


def _addon_dict(obj: Any) -> dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        try:
            converted = to_dict()
            if isinstance(converted, dict):
                return converted
        except Exception:  # noqa: BLE001
            pass
    return {
        "slug": getattr(obj, "slug", None),
        "name": getattr(obj, "name", None),
        "state": getattr(obj, "state", None),
        "version": getattr(obj, "version", None),
    }


async def _addon_options(hass: HomeAssistant) -> dict[str, str]:
    """读取已安装附加组件：优先 supervisor 客户端，回退模块接口。"""
    client = hass.data.get("supervisor_client")
    if client is None:
        mod = _hassio_module(hass)
        getter = getattr(mod, "get_supervisor_client", None) if mod is not None else None
        if getter is not None:
            try:
                client = getter(hass)
            except Exception:  # noqa: BLE001
                client = None

    raw: list[Any] = []
    if client is not None:
        try:
            data = await client.addons.list()
            if isinstance(data, dict):
                data = data.get("addons", [])
            raw = list(data or [])
        except Exception:  # noqa: BLE001
            raw = []
    if not raw:
        mod = _hassio_module(hass)
        getter = getattr(mod, "get_addons_list", None) if mod is not None else None
        if getter is not None:
            try:
                data = getter(hass)
                if isinstance(data, dict):
                    data = data.get("addons", [])
                raw = list(data or [])
            except Exception:  # noqa: BLE001
                raw = []

    options: dict[str, str] = {}
    for addon in raw:
        info = _addon_dict(addon)
        slug = info.get("slug")
        if slug:
            options[slug] = f"{info.get('name') or slug}（{slug}）"
    return options


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """添加集成状态监测。"""

    VERSION = 1

    def __init__(self) -> None:
        self._common: dict[str, Any] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        errors: dict[str, str] = {}
        if user_input is not None:
            self._common = dict(user_input)
            return await self.async_step_select()

        return self.async_show_form(
            step_id="user",
            data_schema=_init_schema({}),
            errors=errors,
        )

    async def async_step_select(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        entry_options = _entry_options(self.hass, self._common.get("entry_id", ""))
        addon_options = await _addon_options(self.hass)

        defaults = {**self._common}
        excluded_entries = set(defaults.get(CONF_EXCLUDED_ENTRIES, []) or [])
        excluded_addons = set(defaults.get(CONF_EXCLUDED_ADDONS, []) or [])
        checked_entries = [k for k in entry_options if k not in excluded_entries]
        checked_addons = [k for k in addon_options if k not in excluded_addons]

        if user_input is not None:
            selected_entries = set(user_input.get(CONF_SELECTED_ENTRIES, []) or [])
            selected_addons = set(user_input.get(CONF_SELECTED_ADDONS, []) or [])
            data = {
                **self._common,
                CONF_EXCLUDED_ENTRIES: sorted(set(entry_options) - selected_entries),
                CONF_EXCLUDED_ADDONS: sorted(set(addon_options) - selected_addons),
            }
            await self.async_set_unique_id(DOMAIN)
            return self.async_create_entry(title="集成状态监测", data=data)

        schema = vol.Schema(
            {
                vol.Optional(CONF_SELECTED_ENTRIES, default=checked_entries): cv.multi_select(
                    entry_options
                ),
                vol.Optional(CONF_SELECTED_ADDONS, default=checked_addons): cv.multi_select(
                    addon_options
                ),
            }
        )
        return self.async_show_form(step_id="select", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        return OptionsFlowHandler(config_entry)


class OptionsFlowHandler(config_entries.OptionsFlow):
    """修改重试次数、间隔、Webhook、监测对象等参数。"""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry
        self._common: dict[str, Any] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            self._common = dict(user_input)
            return await self.async_step_select()

        defaults = {**self._entry.data, **self._entry.options}
        return self.async_show_form(step_id="init", data_schema=_init_schema(defaults))

    async def async_step_select(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        entry_options = _entry_options(self.hass, self._entry.entry_id)
        addon_options = await _addon_options(self.hass)

        defaults = {**self._entry.data, **self._entry.options, **self._common}
        excluded_entries = set(defaults.get(CONF_EXCLUDED_ENTRIES, []) or [])
        excluded_addons = set(defaults.get(CONF_EXCLUDED_ADDONS, []) or [])
        checked_entries = [k for k in entry_options if k not in excluded_entries]
        checked_addons = [k for k in addon_options if k not in excluded_addons]

        if user_input is not None:
            selected_entries = set(user_input.get(CONF_SELECTED_ENTRIES, []) or [])
            selected_addons = set(user_input.get(CONF_SELECTED_ADDONS, []) or [])
            data = {
                **self._common,
                CONF_EXCLUDED_ENTRIES: sorted(set(entry_options) - selected_entries),
                CONF_EXCLUDED_ADDONS: sorted(set(addon_options) - selected_addons),
            }
            return self.async_create_entry(title="", data=data)

        schema = vol.Schema(
            {
                vol.Optional(CONF_SELECTED_ENTRIES, default=checked_entries): cv.multi_select(
                    entry_options
                ),
                vol.Optional(CONF_SELECTED_ADDONS, default=checked_addons): cv.multi_select(
                    addon_options
                ),
            }
        )
        return self.async_show_form(step_id="select", data_schema=schema)
