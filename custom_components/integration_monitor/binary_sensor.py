"""二元传感器：是否存在加载失败的集成。"""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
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
    async_add_entities([IntegrationProblemSensor(coordinator, entry)])


class IntegrationProblemSensor(
    CoordinatorEntity[IntegrationMonitorCoordinator], BinarySensorEntity
):
    _attr_has_entity_name = True
    _attr_name = "存在集成加载失败"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: IntegrationMonitorCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_problem"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="自定义集成",
            model="集成状态监测",
            sw_version=VERSION,
        )

    @property
    def is_on(self) -> bool:
        data: dict[str, Any] = self.coordinator.data or {}
        return bool(data.get("failed_count"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        failed = data.get("failed", [])
        return {
            "失败数量": data.get("failed_count", 0),
            "失败集成": [
                f.get("title") or f.get("domain") for f in failed if f.get("kind") != "addon"
            ],
            "失败应用": [
                f.get("title") or f.get("slug") for f in failed if f.get("kind") == "addon"
            ],
        }
