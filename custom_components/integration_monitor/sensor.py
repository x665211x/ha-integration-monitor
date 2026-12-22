"""传感器实体：异常数量、监测状态、最后检查时间。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, NAME, VERSION
from .coordinator import IntegrationMonitorCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: IntegrationMonitorCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [
            FailedCountSensor(coordinator, entry),
            StatusSensor(coordinator, entry),
            LastCheckSensor(coordinator, entry),
        ]
    )


class _BaseMonitorSensor(CoordinatorEntity[IntegrationMonitorCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: IntegrationMonitorCoordinator, entry: ConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="自定义集成",
            model="集成状态监测",
            sw_version=VERSION,
        )
        self._entry = entry

    @property
    def _data(self) -> dict[str, Any]:
        return self.coordinator.data or {}


class FailedCountSensor(_BaseMonitorSensor):
    _attr_name = "异常集成数量"
    _attr_icon = "mdi:alert-circle-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_failed_count"

    @property
    def native_value(self) -> int:
        return int(self._data.get("failed_count", 0))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self._data
        failed = data.get("failed", [])
        return {
            "异常集成数量": data.get("failed_entries_count"),
            "异常应用数量": data.get("failed_addons_count"),
            "监测集成总数": data.get("monitored_entries"),
            "监测应用总数": data.get("monitored_addons"),
            "重试超限数量": data.get("gave_up_count"),
            "失败集成": [f for f in failed if f.get("kind") != "addon"],
            "失败应用": [f for f in failed if f.get("kind") == "addon"],
            "最大重试次数": data.get("max_retries"),
            "重试间隔秒": data.get("retry_interval"),
            "消息类型": data.get("msgtype"),
            "开机延迟秒": data.get("startup_delay"),
            "宽限剩余秒": data.get("grace_remaining"),
            "是否宽限期内": data.get("in_grace"),
            "最后一次检查": data.get("last_check"),
            "最后一次推送": data.get("last_notify_result"),
            "应用扫描错误": data.get("last_addon_error"),
        }


class StatusSensor(_BaseMonitorSensor):
    _attr_name = "监测状态"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_status"

    @property
    def native_value(self) -> str:
        return "异常" if self._data.get("failed_count") else "正常"

    @property
    def icon(self) -> str:
        return "mdi:check-circle" if not self._data.get("failed_count") else "mdi:alert"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "监测集成总数": self._data.get("monitored_entries"),
            "监测应用总数": self._data.get("monitored_addons"),
        }


class LastCheckSensor(_BaseMonitorSensor):
    _attr_name = "最后检查时间"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:clock-check-outline"

    def __init__(self, coordinator, entry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_last_check"

    @property
    def native_value(self) -> datetime | None:
        value = self._data.get("last_check")
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").astimezone()
        except Exception:  # noqa: BLE001
            return None
