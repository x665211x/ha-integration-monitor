"""核心监测逻辑：扫描集成与应用（附加组件）状态，按设定重试，超限后推送企业微信。"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import (
    ADDON_BUSY_STATES,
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
    FAILURE_STATES,
    KIND_ADDON,
    KIND_ENTRY,
)
from .wecom import (
    async_send_wecom,
    build_failure_message,
    build_recovery_message,
    build_test_message,
    normalize_webhook,
)

_LOGGER = logging.getLogger(__name__)


def state_name(entry: ConfigEntry) -> str:
    """把 ConfigEntryState 统一成小写字符串，兼容不同 HA 版本。"""
    state = getattr(entry, "state", None)
    name = getattr(state, "name", None) or str(state)
    return str(name).lower()


def _fmt_ts(value: float | None) -> str | None:
    if not value:
        return None
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class FailingTracker:
    """一个加载失败的集成条目或异常应用（附加组件）及其重试记录。"""

    kind: str
    ref: str
    title: str
    code: str
    state: str
    reason: str | None = None
    attempts: int = 0
    last_attempt: float | None = None
    first_seen: float = field(default_factory=time.time)
    gave_up: bool = False
    notified: bool = False
    notify_attempts: int = 0
    last_error: str | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ref}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "kind_label": "应用" if self.kind == KIND_ADDON else "集成",
            "ref": self.ref,
            "domain": self.code,
            "slug": self.code if self.kind == KIND_ADDON else None,
            "title": self.title,
            "state": self.state,
            "reason": self.reason,
            "attempts": self.attempts,
            "last_attempt": _fmt_ts(self.last_attempt),
            "first_seen": _fmt_ts(self.first_seen),
            "gave_up": self.gave_up,
            "notified": self.notified,
            "last_error": self.last_error,
        }


class IntegrationMonitorCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """周期扫描集成与应用（附加组件）状态。"""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        options = {**entry.data, **entry.options}
        self.webhook = normalize_webhook(options.get(CONF_WEBHOOK, DEFAULT_WEBHOOK))
        self.msgtype = str(options.get(CONF_MSGTYPE, DEFAULT_MSGTYPE) or DEFAULT_MSGTYPE).lower()
        if self.msgtype not in ("text", "markdown"):
            self.msgtype = DEFAULT_MSGTYPE
        self.max_retries = int(options.get(CONF_MAX_RETRIES, DEFAULT_MAX_RETRIES))
        self.retry_interval = int(options.get(CONF_RETRY_INTERVAL, DEFAULT_RETRY_INTERVAL))
        self.scan_interval = int(options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        self.notify_recovery = bool(options.get(CONF_NOTIFY_RECOVERY, DEFAULT_NOTIFY_RECOVERY))
        self.monitor_never_loaded = bool(
            options.get(CONF_MONITOR_NEVER_LOADED, DEFAULT_MONITOR_NEVER_LOADED)
        )
        self.monitor_entries = bool(
            options.get(CONF_MONITOR_ENTRIES, DEFAULT_MONITOR_ENTRIES)
        )
        self.monitor_addons = bool(
            options.get(CONF_MONITOR_ADDONS, DEFAULT_MONITOR_ADDONS)
        )
        self.startup_delay = max(
            0, int(options.get(CONF_STARTUP_DELAY, DEFAULT_STARTUP_DELAY))
        )
        raw_exclude = options.get(CONF_EXCLUDE_DOMAINS, DEFAULT_EXCLUDE_DOMAINS) or ""
        self.exclude_domains = {
            d.strip() for d in str(raw_exclude).replace("，", ",").split(",") if d.strip()
        }
        self.exclude_domains.add(DOMAIN)
        self.excluded_entries = set(options.get(CONF_EXCLUDED_ENTRIES, []) or [])
        self.excluded_addons = set(options.get(CONF_EXCLUDED_ADDONS, []) or [])

        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=self.scan_interval),
        )

        self.failing: dict[str, FailingTracker] = {}
        self.seen_loaded: set[str] = set()
        self.seen_started: set[str] = set()
        self._inflight: set[str] = set()
        # 宽限计时从核心进入 RUNNING 后开始，避免把启动顺序中的未加载对象误判为故障
        self._started_at: float | None = None
        self.last_check: float | None = None
        self.monitored_entries = 0
        self.monitored_addons = 0
        self.last_notify_result: str | None = None
        self.last_addon_error: str | None = None

    # ------------------------------------------------------------ 探测入口
    def _hassio_module(self) -> Any | None:
        try:
            return getattr(getattr(self.hass, "components", None), "hassio", None)
        except Exception:  # noqa: BLE001
            return None

    def _supervisor_client(self) -> Any | None:
        """拿到 aiohasupervisor SupervisorClient 实例。"""
        client = self.hass.data.get("supervisor_client")
        if client is not None:
            return client
        mod = self._hassio_module()
        getter = getattr(mod, "get_supervisor_client", None) if mod is not None else None
        if getter is not None:
            try:
                return getter(self.hass)
            except Exception:  # noqa: BLE001
                return None
        return None

    async def _addons_list(self) -> list[dict[str, Any]]:
        """读取已安装附加组件列表，兼容客户端模型对象与模块字典。"""
        client = self._supervisor_client()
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
            mod = self._hassio_module()
            getter = getattr(mod, "get_addons_list", None) if mod is not None else None
            if getter is not None:
                try:
                    data = getter(self.hass)
                    if isinstance(data, dict):
                        data = data.get("addons", [])
                    raw = list(data or [])
                except Exception:  # noqa: BLE001
                    raw = []
        return [self._addon_dict(item) for item in raw]

    @staticmethod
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

    # ------------------------------------------------------------------ 扫描
    def _in_grace(self, now: float) -> bool:
        """是否仍处于开机宽限期（宽限从核心 RUNNING 后开始计时）。"""
        if self.startup_delay <= 0:
            return False
        if self._started_at is None:
            return True
        return now - self._started_at < self.startup_delay

    async def _async_update_data(self) -> dict[str, Any]:
        now = time.time()
        self.last_check = now

        if self.hass.state is not CoreState.running:
            return self._snapshot()

        if self._started_at is None:
            self._started_at = now

        current: dict[str, FailingTracker] = {}
        if self.monitor_entries:
            current.update(self._scan_entries())
        if self.monitor_addons:
            current.update(await self._scan_addons())

        if self._in_grace(now):
            # 宽限期内只预热“已加载/已启动”集合，不记录故障、不重试、不通知
            self.failing.clear()
            return self._snapshot()

        recovered = self._reconcile(current, now)
        await self._maybe_notify_recovery(recovered)
        await self._schedule_attempts(current, now)
        await self._maybe_notify_failures(now)
        return self._snapshot()

    def _scan_entries(self) -> dict[str, FailingTracker]:
        current: dict[str, FailingTracker] = {}
        entries = [
            e
            for e in self.hass.config_entries.async_entries()
            if e.entry_id != self.entry.entry_id
            and e.entry_id not in self.excluded_entries
            and e.domain not in self.exclude_domains
            and not getattr(e, "disabled_by", None)
        ]
        self.monitored_entries = len(entries)

        for entry in entries:
            state = state_name(entry)
            if state == "loaded":
                self.seen_loaded.add(entry.entry_id)
                continue
            if state in ("setup_in_progress", "unload_in_progress"):
                continue
            if state in FAILURE_STATES:
                is_failure = True
            elif state == "not_loaded":
                is_failure = self.monitor_never_loaded or entry.entry_id in self.seen_loaded
            else:
                is_failure = False
            if is_failure:
                tracker = FailingTracker(
                    kind=KIND_ENTRY,
                    ref=entry.entry_id,
                    title=entry.title or entry.domain,
                    code=entry.domain,
                    state=state,
                    reason=self._entry_reason(entry),
                )
                current[tracker.key] = tracker
        return current

    async def _scan_addons(self) -> dict[str, FailingTracker]:
        """应用扫描外层包装：失败不影响集成监测。"""
        self.last_addon_error = None
        try:
            return await self._scan_addons_inner()
        except Exception as err:  # noqa: BLE001
            self.last_addon_error = f"{type(err).__name__}: {err}"
            _LOGGER.warning("应用扫描失败：%s", self.last_addon_error)
            self.monitored_addons = 0
            return {}

    async def _scan_addons_inner(self) -> dict[str, FailingTracker]:
        current: dict[str, FailingTracker] = {}
        addons = await self._addons_list()
        if not addons and self._supervisor_client() is None:
            self.monitored_addons = 0
            return current

        self.monitored_addons = 0
        for addon in addons or []:
            slug = addon.get("slug")
            if not slug or slug in self.excluded_addons:
                continue
            self.monitored_addons += 1
            state = str(addon.get("state") or "").lower()
            if state == "started":
                self.seen_started.add(slug)
                continue
            if state in ADDON_BUSY_STATES:
                continue
            # 只有曾经运行过之后才停止（或报错），才判定为异常；
            # 开机即手动停止的附加组件不打扰。
            is_failure = state == "error" or slug in self.seen_started
            if is_failure:
                tracker = FailingTracker(
                    kind=KIND_ADDON,
                    ref=slug,
                    title=addon.get("name") or slug,
                    code=slug,
                    state=state,
                    reason="附加组件运行异常" if state == "error" else "附加组件已停止",
                )
                current[tracker.key] = tracker
        return current

    def _reconcile(
        self, current: dict[str, FailingTracker], now: float
    ) -> list[dict[str, Any]]:
        recovered: list[dict[str, Any]] = []
        for key in list(self.failing):
            if key not in current:
                tracker = self.failing.pop(key)
                if tracker.attempts or tracker.notified:
                    recovered.append(tracker.as_dict())
                _LOGGER.info(
                    "%s %s(%s) 已恢复正常",
                    "应用" if tracker.kind == KIND_ADDON else "集成",
                    tracker.title,
                    tracker.code,
                )
        for key, tracker in current.items():
            old = self.failing.get(key)
            if old is None:
                self.failing[key] = tracker
                _LOGGER.warning(
                    "检测到%s异常：%s(%s) 状态=%s",
                    "应用" if tracker.kind == KIND_ADDON else "集成",
                    tracker.title,
                    tracker.code,
                    tracker.state,
                )
            else:
                old.state = tracker.state
                old.reason = tracker.reason or old.reason
        return recovered

    @staticmethod
    def _entry_reason(entry: ConfigEntry) -> str | None:
        reason = getattr(entry, "reason", None)
        if reason:
            return str(reason)
        key = getattr(entry, "error_reason_translation_key", None)
        return str(key) if key else None

    # ------------------------------------------------------------ 重试调度
    async def _schedule_attempts(
        self, current: dict[str, FailingTracker], now: float
    ) -> None:
        if self._in_grace(now):
            return
        for key, tracker in current.items():
            if tracker.gave_up or key in self._inflight:
                continue
            if tracker.attempts >= self.max_retries:
                continue
            if tracker.last_attempt and now - tracker.last_attempt < self.retry_interval:
                continue
            self.hass.async_create_task(self._async_attempt(key))

    async def _async_attempt(self, key: str) -> None:
        if key in self._inflight:
            return
        tracker = self.failing.get(key)
        if tracker is None:
            return

        self._inflight.add(key)
        tracker.attempts += 1
        tracker.last_attempt = time.time()
        label = "应用" if tracker.kind == KIND_ADDON else "集成"
        _LOGGER.warning(
            "第 %s/%s 次尝试处理%s %s(%s)，当前状态=%s",
            tracker.attempts,
            self.max_retries,
            label,
            tracker.title,
            tracker.code,
            tracker.state,
        )
        try:
            if tracker.kind == KIND_ADDON:
                await self._restart_addon(tracker)
            else:
                await self._reload_entry(tracker)
        except Exception as err:  # noqa: BLE001
            tracker.last_error = str(err)
            _LOGGER.error("处理%s %s(%s) 抛出异常：%s", label, tracker.title, tracker.code, err)
        finally:
            self._inflight.discard(key)
            await self.async_request_refresh()

    async def _reload_entry(self, tracker: FailingTracker) -> None:
        entry = self.hass.config_entries.async_get_entry(tracker.ref)
        if entry is None:
            tracker.last_error = "条目不存在"
            return
        state = state_name(entry)
        if state in ("not_loaded", "setup_retry"):
            ok = await self.hass.config_entries.async_setup(tracker.ref)
            if ok is False and state == "setup_retry":
                ok = await self.hass.config_entries.async_reload(tracker.ref)
        else:
            ok = await self.hass.config_entries.async_reload(tracker.ref)
        tracker.last_error = None if ok else "加载返回 False"
        _LOGGER.info(
            "重载集成 %s(%s) 结果：%s", tracker.title, tracker.code, "成功" if ok else "失败"
        )

    async def _restart_addon(self, tracker: FailingTracker) -> None:
        client = self._supervisor_client()
        if client is None:
            tracker.last_error = "hassio 不可用"
            return
        try:
            try:
                await client.addons.start_addon(tracker.ref)
            except Exception:  # noqa: BLE001
                try:
                    await client.addons.stop_addon(tracker.ref)
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(3)
                await client.addons.start_addon(tracker.ref)
            tracker.last_error = None
            _LOGGER.info("重启应用 %s(%s) 成功", tracker.title, tracker.code)
        except Exception as err:  # noqa: BLE001
            tracker.last_error = str(err)
            raise

    # ------------------------------------------------------------ 通知
    async def _maybe_notify_failures(self, now: float) -> None:
        if self._in_grace(now):
            return
        ready: list[FailingTracker] = []
        for tracker in self.failing.values():
            if tracker.notified:
                continue
            if tracker.attempts < self.max_retries and self.max_retries > 0:
                continue
            if self.max_retries > 0 and tracker.last_attempt:
                if now - tracker.last_attempt < min(30, self.retry_interval or 30):
                    continue
            ready.append(tracker)
        if not ready:
            return
        for tracker in ready:
            tracker.gave_up = True
            tracker.notify_attempts += 1
        payload = [t.as_dict() for t in ready]
        message = build_failure_message(
            self.hass.config.location_name or "Home Assistant",
            payload,
            self.max_retries,
            self.retry_interval,
            self.msgtype,
        )
        ok, detail = await async_send_wecom(self.hass, self.webhook, message, self.msgtype)
        self.last_notify_result = ("成功" if ok else "失败：" + detail) + " @ " + (
            datetime.now().strftime("%H:%M:%S")
        )
        if ok:
            for tracker in ready:
                tracker.notified = True
            _LOGGER.warning("已推送企业微信通知（%s 个对象重试超限）", len(ready))
            return
        _LOGGER.error("企业微信通知推送失败：%s", detail)
        for tracker in ready:
            # 推送失败时保留待推送状态，下一轮最多再尝试 2 次
            tracker.notified = tracker.notify_attempts >= 3

    async def _maybe_notify_recovery(self, recovered: list[dict[str, Any]]) -> None:
        if not recovered or not self.notify_recovery:
            return
        message = build_recovery_message(
            self.hass.config.location_name or "Home Assistant", recovered, self.msgtype
        )
        ok, detail = await async_send_wecom(self.hass, self.webhook, message, self.msgtype)
        self.last_notify_result = ("恢复通知成功" if ok else "恢复通知失败：" + detail) + " @ " + (
            datetime.now().strftime("%H:%M:%S")
        )
        if ok:
            _LOGGER.warning("已推送企业微信恢复通知（%s 个对象）", len(recovered))
        else:
            _LOGGER.error("企业微信恢复通知推送失败：%s", detail)

    async def async_test_notification(self) -> tuple[bool, str]:
        message = build_test_message(
            self.hass.config.location_name or "Home Assistant", self.webhook, self.msgtype
        )
        ok, detail = await async_send_wecom(self.hass, self.webhook, message, self.msgtype)
        self.last_notify_result = ("成功" if ok else "失败：" + detail) + " @ " + (
            datetime.now().strftime("%H:%M:%S")
        )
        self.async_set_updated_data(self._snapshot())
        if ok:
            _LOGGER.warning("企业微信测试消息推送成功")
        else:
            _LOGGER.error("企业微信测试消息推送失败：%s", detail)
        return ok, detail

    # ------------------------------------------------------------ 对外操作
    def reset(self, key: str | None = None) -> None:
        if key is None:
            self.failing.clear()
        else:
            self.failing.pop(key, None)
        self.async_set_updated_data(self._snapshot())

    async def async_force_reload_failed(self) -> int:
        count = 0
        for tracker in list(self.failing.values()):
            tracker.gave_up = False
            tracker.attempts = 0
            tracker.notified = False
            tracker.last_attempt = None
        await self.async_request_refresh()
        for key in list(self.failing):
            self.hass.async_create_task(self._async_attempt(key))
            count += 1
        return count

    def _snapshot(self) -> dict[str, Any]:
        failed = [t.as_dict() for t in self.failing.values()]
        entries_failed = [t for t in self.failing.values() if t.kind == KIND_ENTRY]
        addons_failed = [t for t in self.failing.values() if t.kind == KIND_ADDON]
        now = time.time()
        if self._started_at is None:
            grace_remaining = self.startup_delay
        else:
            grace_remaining = max(0, self.startup_delay - (now - self._started_at))
        return {
            "failed": failed,
            "failed_count": len(failed),
            "failed_entries_count": len(entries_failed),
            "failed_addons_count": len(addons_failed),
            "gave_up_count": len([t for t in self.failing.values() if t.gave_up]),
            "monitored_count": self.monitored_entries,
            "monitored_entries": self.monitored_entries,
            "monitored_addons": self.monitored_addons,
            "last_check": _fmt_ts(self.last_check),
            "last_notify_result": self.last_notify_result,
            "max_retries": self.max_retries,
            "retry_interval": self.retry_interval,
            "msgtype": self.msgtype,
            "monitor_entries": self.monitor_entries,
            "monitor_addons": self.monitor_addons,
            "startup_delay": self.startup_delay,
            "grace_remaining": int(grace_remaining),
            "in_grace": self._in_grace(now),
            "last_addon_error": self.last_addon_error,
        }
