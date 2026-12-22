"""集成状态监测 Integration Monitor。"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from .const import (
    DOMAIN,
    PLATFORMS,
    SERVICE_CHECK_NOW,
    SERVICE_RELOAD_FAILED,
    SERVICE_RESET,
    SERVICE_TEST_NOTIFICATION,
)
from .coordinator import IntegrationMonitorCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORM_LIST = [Platform.SENSOR, Platform.BINARY_SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """建立配置条目。"""
    coordinator = IntegrationMonitorCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORM_LIST)
    _async_register_services(hass)

    _LOGGER.info(
        "集成状态监测已启动：监听 %s 个集成、%s 个应用，最大重试 %s 次 / 间隔 %s 秒",
        coordinator.monitored_entries,
        coordinator.monitored_addons,
        coordinator.max_retries,
        coordinator.retry_interval,
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """卸载配置条目。"""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORM_LIST)
    if unloaded:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        if not hass.data.get(DOMAIN):
            hass.data.pop(DOMAIN, None)
    return unloaded


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _get_coordinator(hass: HomeAssistant, entry_id: str | None = None):
    data = hass.data.get(DOMAIN) or {}
    if not data:
        return None
    if entry_id:
        return data.get(entry_id)
    return next(iter(data.values()), None)


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_CHECK_NOW):
        return

    async def _handle_check_now(call: ServiceCall) -> None:
        coordinator = _get_coordinator(hass)
        if coordinator:
            await coordinator.async_request_refresh()

    async def _handle_reload_failed(call: ServiceCall) -> dict[str, Any]:
        coordinator = _get_coordinator(hass)
        if not coordinator:
            return {"reloaded": 0}
        count = await coordinator.async_force_reload_failed()
        return {"reloaded": count}

    async def _handle_test_notification(call: ServiceCall) -> dict[str, Any]:
        coordinator = _get_coordinator(hass)
        if not coordinator:
            return {"success": False, "message": "集成状态监测未配置"}
        ok, detail = await coordinator.async_test_notification()
        return {"success": ok, "message": detail}

    async def _handle_reset(call: ServiceCall) -> None:
        coordinator = _get_coordinator(hass)
        if not coordinator:
            return
        entry_id = call.data.get("entry_id")
        coordinator.reset(f"entry:{entry_id}" if entry_id else None)

    hass.services.async_register(DOMAIN, SERVICE_CHECK_NOW, _handle_check_now)
    hass.services.async_register(DOMAIN, SERVICE_RELOAD_FAILED, _handle_reload_failed)
    hass.services.async_register(DOMAIN, SERVICE_TEST_NOTIFICATION, _handle_test_notification)
    hass.services.async_register(
        DOMAIN,
        SERVICE_RESET,
        _handle_reset,
        schema=vol.Schema({vol.Optional("entry_id"): cv.string}),
    )
