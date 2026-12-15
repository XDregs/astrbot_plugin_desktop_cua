"""astrbot_plugin_desktop_cua - 本机桌面 Computer Use 插件：截图与模拟键鼠操作。

六个工具：desktop_screenshot / desktop_announce / desktop_click /
desktop_type / desktop_key / desktop_scroll。

安全模型（开源默认就绪）：
- 默认 enabled=false，安装后不自动生效；
- AstrBot 管理员（admins_id）可用，allowed_senders 可额外放行其他人；
- confirm 模式默认开启：点击/打字/按键前必须先 desktop_announce 声明意图；
- 全部动作写 JSONL 审计日志（plugin_data/astrbot_plugin_desktop_cua/desktop_cua_audit.jsonl）。

开源说明：本插件不含任何个人配置；部署者的配置只存在于其本地
data/config/astrbot_plugin_desktop_cua_config.json，不会进仓库。
"""
from __future__ import annotations

from astrbot.api import logger
from astrbot.api.star import Context, Star, register

from .tools import build_tools


@register("astrbot_plugin_desktop_cua", "Jade",
          "本机桌面 Computer Use：截图与模拟键鼠操作",
          "0.1.0",
          "https://github.com/your-name/astrbot_plugin_desktop_cua")
class DesktopCuaPlugin(Star):
    def __init__(self, context: Context, config: dict | None = None):
        super().__init__(context, config)
        self.config = config or {}
        self._tools: list = []

    async def initialize(self) -> None:
        config = getattr(self, "config", None) or {}
        if not config.get("enabled", False):
            logger.info("[desktop_cua] enabled=false，不注册任何工具")
            return
        allowed = [str(x) for x in (config.get("allowed_senders") or [])]
        mode = str(config.get("consent_mode") or "confirm")
        edge = int(config.get("screenshot_long_edge") or 2048)
        if not allowed:
            logger.warning(
                "[desktop_cua] allowed_senders 为空：只有 AstrBot 管理员（admins_id）可以使用；"
                "如需让其他人用，请在插件配置里填入发送者 QQ 号。")
        self._tools = build_tools(allowed, mode, edge)
        for t in self._tools:
            try:
                self.context.add_llm_tools(t)
                logger.info(f"[desktop_cua] 已注册工具 {getattr(t, 'name', '?')}")
            except Exception as e:
                logger.warning(f"[desktop_cua] 注册 {getattr(t, 'name', '?')} 失败：{e}")
        logger.info(
            f"[desktop_cua] 就绪：consent_mode={mode}, "
            f"allowed_senders={len(allowed)} 人, long_edge={edge}")

    async def terminate(self):
        # AstrBot 插件卸载会按归属清理本插件注册的工具，这里无需手动摘除
        self._tools = []
        logger.info("[desktop_cua] 已卸载")
