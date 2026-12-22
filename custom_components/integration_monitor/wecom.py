"""企业微信机器人消息发送。

支持两种消息类型：
- text（默认）：企业微信「文本」消息，微信端、企业微信端都能正常显示，最长 2048 字节，超长自动分片；
- markdown：仅企业微信客户端可见，微信端会提示「暂不支持此消息类型」。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

WECOM_API = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key="

# 企业微信限制：文本 2048 字节、markdown 4096 字节，这里预留余量
TEXT_LIMIT = 1900
MARKDOWN_LIMIT = 3800


def normalize_webhook(raw: str | None) -> str:
    """把用户填写的完整地址或纯 key 统一成可用的 webhook 地址。"""
    if not raw:
        return ""
    value = str(raw).strip()
    if not value:
        return ""
    if value.startswith("http://") or value.startswith("https://"):
        return value
    if "key=" in value:
        return "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?" + value.lstrip("?&")
    return WECOM_API + value


def _chunk_text(text: str, limit: int) -> list[str]:
    """按 UTF-8 字节数切分消息，尽量保持整行。"""
    chunks: list[str] = []
    current: list[str] = []
    current_bytes = 0

    for line in text.split("\n"):
        line_bytes = len(line.encode("utf-8")) + 1
        if line_bytes > limit:
            if current:
                chunks.append("\n".join(current))
                current, current_bytes = [], 0
            piece = ""
            for char in line:
                if len((piece + char).encode("utf-8")) > limit:
                    chunks.append(piece)
                    piece = char
                else:
                    piece += char
            if piece:
                current, current_bytes = [piece], len(piece.encode("utf-8")) + 1
            continue
        if current and current_bytes + line_bytes > limit:
            chunks.append("\n".join(current))
            current, current_bytes = [], 0
        current.append(line)
        current_bytes += line_bytes

    if current:
        chunks.append("\n".join(current))
    return [c for c in chunks if c.strip()]


async def async_send_wecom(
    hass: HomeAssistant, webhook: str, content: str, msgtype: str = "text"
) -> tuple[bool, str]:
    """发送企业微信机器人消息，返回 (是否成功, 说明)。超长内容自动分片发送。"""
    url = normalize_webhook(webhook)
    if not url:
        return False, "未配置企业微信 Webhook 地址"

    msgtype = (msgtype or "text").lower()
    if msgtype == "markdown":
        chunks = _chunk_text(content, MARKDOWN_LIMIT)
    else:
        msgtype = "text"
        chunks = _chunk_text(content, TEXT_LIMIT)
    if not chunks:
        chunks = ["（空消息）"]

    total = len(chunks)
    timeout = aiohttp.ClientTimeout(total=20)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            for index, chunk in enumerate(chunks, start=1):
                body = chunk if total == 1 else "%s\n（%s/%s）" % (chunk, index, total)
                if msgtype == "markdown":
                    payload: dict[str, Any] = {
                        "msgtype": "markdown",
                        "markdown": {"content": body},
                    }
                else:
                    payload = {"msgtype": "text", "text": {"content": body}}

                async with session.post(url, json=payload) as resp:
                    text = await resp.text()
                    if resp.status != 200:
                        _LOGGER.error("企业微信推送失败 HTTP %s: %s", resp.status, text[:300])
                        return False, "HTTP %s" % resp.status

                try:
                    data = json.loads(text)
                except Exception:  # noqa: BLE001
                    data = {}
                errcode = data.get("errcode")
                if errcode not in (0, None):
                    _LOGGER.error("企业微信推送被拒绝: %s", text[:300])
                    return False, "errcode=%s %s" % (errcode, data.get("errmsg", ""))
    except Exception as err:  # noqa: BLE001
        detail = f"{type(err).__name__}: {err}".strip(": ").strip()
        _LOGGER.error("企业微信推送异常: %s", detail)
        return False, detail

    return True, "ok"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _kind_label(item: dict[str, Any]) -> str:
    return item.get("kind_label") or ("应用" if item.get("kind") == "addon" else "集成")


def _item_line(index: int, item: dict[str, Any]) -> list[str]:
    title = item.get("title") or item.get("domain") or item.get("slug") or item.get("ref")
    code = item.get("domain") or item.get("slug") or ""
    lines = [
        "%s) 【%s】%s（%s）" % (index, _kind_label(item), title, code),
        "   状态：%s｜已重试 %s 次" % (item.get("state"), item.get("attempts")),
    ]
    reason = item.get("reason")
    if reason:
        lines.append("   原因：%s" % str(reason)[:120])
    return lines


def build_failure_message(
    ha_name: str,
    failures: list[dict[str, Any]],
    max_retries: int,
    retry_interval: int,
    msgtype: str = "text",
) -> str:
    """生成“重试失败”通知内容（集成与应用分组列出）。"""
    now = _now()
    entries = [f for f in failures if f.get("kind") != "addon"]
    addons = [f for f in failures if f.get("kind") == "addon"]
    if (msgtype or "text").lower() == "markdown":
        lines = [
            "## ⚠️ Home Assistant 对象运行异常",
            "> 实例：**%s**" % ha_name,
            "> 时间：%s" % now,
            "> 已重试 **%s** 次（间隔 %ss）仍失败：**%s** 个（集成 %s / 应用 %s）"
            % (max_retries, retry_interval, len(failures), len(entries), len(addons)),
            "",
        ]
        for group, label in ((entries, "集成"), (addons, "应用")):
            if not group:
                continue
            lines.append("### %s（%s）" % (label, len(group)))
            for item in group[:12]:
                lines.append(
                    "**%s**（`%s`）\n> 状态：%s ｜ 重试：%s 次"
                    % (
                        item.get("title") or item.get("domain"),
                        item.get("domain") or item.get("slug"),
                        item.get("state"),
                        item.get("attempts"),
                    )
                )
                reason = item.get("reason")
                if reason:
                    lines.append("> 原因：%s" % str(reason)[:160])
                lines.append("")
        if len(failures) > 12:
            lines.append("> 其余 %s 个请到 Home Assistant 查看" % (len(failures) - 12))
        lines.append("")
        lines.append("请在 **设置 → 设备与服务 / 附加组件** 中检查上述对象。")
        return "\n".join(lines)

    lines = [
        "【HA 告警】%s" % ha_name,
        now,
        "",
        "以下 %s 个对象重试 %s 次（间隔 %ss）后仍异常（集成 %s / 应用 %s）："
        % (len(failures), max_retries, retry_interval, len(entries), len(addons)),
        "",
    ]
    index = 1
    for group, label in ((entries, "集成"), (addons, "应用")):
        if not group:
            continue
        lines.append("— %s（%s）—" % (label, len(group)))
        for item in group[:10]:
            lines.extend(_item_line(index, item))
            index += 1
    if len(failures) > 10:
        lines.append("…另有 %s 个，请到 HA 查看" % (len(failures) - 10))
    lines.append("")
    lines.append("请到「设置 → 设备与服务 / 附加组件」检查上述对象。")
    return "\n".join(lines)


def build_recovery_message(
    ha_name: str, recovered: list[dict[str, Any]], msgtype: str = "text"
) -> str:
    """生成“已恢复”通知内容（集成与应用分组列出）。"""
    now = _now()
    entries = [r for r in recovered if r.get("kind") != "addon"]
    addons = [r for r in recovered if r.get("kind") == "addon"]
    if (msgtype or "text").lower() == "markdown":
        lines = [
            "## ✅ Home Assistant 对象已恢复",
            "> 实例：**%s**" % ha_name,
            "> 时间：%s" % now,
            "",
        ]
        for group, label in ((entries, "集成"), (addons, "应用")):
            if not group:
                continue
            lines.append("### %s（%s）" % (label, len(group)))
            for item in group[:12]:
                lines.append(
                    "**%s**（`%s`）已恢复正常"
                    % (item.get("title") or item.get("domain"), item.get("domain") or item.get("slug"))
                )
        if len(recovered) > 12:
            lines.append("> 其余 %s 个也已恢复" % (len(recovered) - 12))
        return "\n".join(lines)

    lines = [
        "【HA 恢复通知】%s" % ha_name,
        now,
        "",
        "已恢复正常（%s 个，集成 %s / 应用 %s）："
        % (len(recovered), len(entries), len(addons)),
    ]
    index = 1
    for group, label in ((entries, "集成"), (addons, "应用")):
        if not group:
            continue
        lines.append("— %s（%s）—" % (label, len(group)))
        for item in group[:10]:
            lines.append(
                "%s) 【%s】%s（%s）"
                % (
                    index,
                    label,
                    item.get("title") or item.get("domain"),
                    item.get("domain") or item.get("slug"),
                )
            )
            index += 1
    if len(recovered) > 10:
        lines.append("…另有 %s 个也已恢复" % (len(recovered) - 10))
    return "\n".join(lines)


def build_test_message(ha_name: str, webhook: str, msgtype: str = "text") -> str:
    now = _now()
    key_hint = webhook.rsplit("key=", 1)[-1][:8] if "key=" in webhook else "自定义地址"
    if (msgtype or "text").lower() == "markdown":
        return (
            "## 🔔 集成状态监测 · 测试消息\n"
            "> 实例：**%s**\n"
            "> 时间：%s\n"
            "> Webhook：`%s...`\n\n"
            "收到这条消息说明企业微信机器人配置正确，集成加载失败时会自动推送。"
            % (ha_name, now, key_hint)
        )
    return "\n".join(
        [
            "【集成状态监测 · 测试】%s" % ha_name,
            now,
            "Webhook：%s..." % key_hint,
            "",
            "收到这条消息说明企业微信机器人配置正确，",
            "集成加载失败时会自动推送纯文本告警。",
        ]
    )
