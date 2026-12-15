"""tools.py - desktop_cua 的 LLM 工具集。

实现走新运行时的 `call(context)` 签名，返回 mcp.types.CallToolResult：
截图以 ImageContent 回传，框架缓存后送入模型上下文（她真的能「看到」屏幕）。
点击/打字在 confirm 模式下要求 120 秒内先调过 desktop_announce——先说再做。

权限：AstrBot 管理员（admins_id）始终可用；allowed_senders 配置（QQ 号列表）
可额外放行其他人。空列表 = 仅管理员可用（开源安全默认）。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import mcp.types as mcp_types

from astrbot.core.agent.tool import FunctionTool

from .desktop import (
    announce_left,
    announce_ok,
    audit,
    compute_scale,
    key_press,
    mouse_click,
    mouse_scroll,
    note_announce,
    sender_allowed,
    take_screenshot,
    type_text,
)


def _txt(text: str) -> mcp_types.TextContent:
    return mcp_types.TextContent(type="text", text=text)


def _img(b64: str, mime: str) -> mcp_types.ImageContent:
    return mcp_types.ImageContent(type="image", data=b64, mimeType=mime)


def _err(msg: str) -> mcp_types.CallToolResult:
    return mcp_types.CallToolResult(content=[_txt(msg)], isError=True)


def _screen_size() -> tuple[int, int]:
    from PIL import ImageGrab
    im = ImageGrab.grab(all_screens=True)
    return im.size


@dataclass
class _Base:
    """公共配置。allowed_senders 空 = 全拒绝（安全默认）。"""

    allowed_senders: list[str] = field(default_factory=list)
    consent_mode: str = "confirm"          # confirm | allow
    screenshot_long_edge: int = 2048

    def _perm(self, context) -> tuple[bool, str]:
        """(通过?, sender 或 错误文本)。"""
        ev = getattr(context.context, "event", None)
        sender = str(getattr(ev, "get_sender_id", lambda: "")() or "")
        is_admin = False
        try:
            is_admin = bool(ev is not None and getattr(ev, "is_admin", lambda: False)())
        except Exception:
            is_admin = False
        if not (is_admin or sender_allowed(sender, self.allowed_senders)):
            audit(sender, "denied", {"tool": "permission"})
            return False, (
                f"调用者（{sender or '未知'}）不在 desktop_cua 的 allowed_senders "
                f"名单里，已拒绝。该工具会直接操作部署者的真实电脑，"
                f"只有部署者在插件配置中显式列出的发送者，或 AstrBot 管理员（admins_id），可以使用。"
            )
        return True, sender

    def _gate(self, sender: str, action: str) -> str | None:
        """confirm 模式下，click/type/key 需要先 announce。"""
        if self.consent_mode == "allow":
            return None
        if announce_ok(sender):
            return None
        return (
            f"当前是 confirm 模式：{action} 之前必须先调用 desktop_announce "
            f"说明你要做什么（意图 + 目标窗口），然后再发一次这个调用。"
        )


@dataclass
class DesktopScreenshotTool(_Base, FunctionTool):
    name: str = "desktop_screenshot"
    description: str = (
        "截取部署者电脑的当前屏幕（含多显示器），截图作为图片返回给你直接查看。"
        "返回文本注明原始/缩放分辨率：你看到的是缩放图，你在图上估算的坐标"
        "直接传给 desktop_click / desktop_scroll（工具内部换算真实分辨率）。"
        "看屏幕、确认界面状态、寻找可点目标时用。"
    )
    parameters: dict = field(default_factory=lambda: {"type": "object", "properties": {}})

    async def call(self, context, **_kw) -> mcp_types.CallToolResult:
        ok, sender = self._perm(context)
        if not ok:
            return _err(sender)
        loop = asyncio.get_running_loop()
        try:
            info = await loop.run_in_executor(
                None, take_screenshot, int(self.screenshot_long_edge))
        except Exception as e:
            audit(sender, "screenshot", {"error": str(e)[:150]})
            return _err(f"截图失败：{type(e).__name__}: {e}")
        audit(sender, "screenshot", {"orig": f"{info['orig_w']}x{info['orig_h']}"})
        note = (
            f"截图成功。原始分辨率 {info['orig_w']}x{info['orig_h']}，"
            f"你看到的这张图是 {info['scaled_w']}x{info['scaled_h']}（缩放比 "
            f"{info['scale']:.3f}）。你在图上估算的坐标直接传给 desktop_click / "
            f"desktop_scroll 即可，工具内部会乘回真实分辨率。"
        )
        return mcp_types.CallToolResult(
            content=[_txt(note), _img(info["b64"], info["mime"])])


@dataclass
class DesktopAnnounceTool(_Base, FunctionTool):
    name: str = "desktop_announce"
    description: str = (
        "声明你接下来要对部署者电脑执行的操作意图（confirm 模式下点击/打字前的必要步骤）。"
        "intent 用一两句话说清楚：对哪个窗口/控件做什么、为什么。"
        "声明后 120 秒内的 desktop_click / desktop_type / desktop_key 会放行。"
    )
    parameters: dict = field(default_factory=lambda: {
        "type": "object",
        "properties": {
            "intent": {
                "type": "string",
                "description": "操作意图，例：『点击记事本的保存按钮，保存刚才的修改』",
            },
        },
        "required": ["intent"],
    })

    async def call(self, context, intent: str = "", **_kw) -> mcp_types.CallToolResult:
        ok, sender = self._perm(context)
        if not ok:
            return _err(sender)
        if not str(intent or "").strip():
            return _err("intent 不能为空：说清楚要对哪里做什么。")
        note_announce(sender, intent)
        return mcp_types.CallToolResult(content=[_txt(
            f"已记录操作意图（{announce_left(sender)} 秒内点击/打字放行）：{intent}")])


@dataclass
class DesktopClickTool(_Base, FunctionTool):
    name: str = "desktop_click"
    description: str = (
        "在部署者电脑屏幕上点击一个坐标（传缩放截图上的坐标，无需换算）。"
        "confirm 模式下需要先 desktop_announce。"
    )
    parameters: dict = field(default_factory=lambda: {
        "type": "object",
        "properties": {
            "x": {"type": "integer", "description": "缩放截图上的横坐标"},
            "y": {"type": "integer", "description": "缩放截图上的纵坐标"},
            "button": {"type": "string", "enum": ["left", "right", "middle"],
                       "description": "鼠标键，默认 left"},
            "double": {"type": "boolean", "description": "是否双击，默认 false"},
        },
        "required": ["x", "y"],
    })

    async def call(self, context, x: int = 0, y: int = 0, button: str = "left",
                   double: bool = False, **_kw) -> mcp_types.CallToolResult:
        ok, sender = self._perm(context)
        if not ok:
            return _err(sender)
        if gate := self._gate(sender, "点击"):
            return _err(gate)
        loop = asyncio.get_running_loop()
        try:
            ow, oh = await loop.run_in_executor(None, _screen_size)
            scale = compute_scale(ow, oh, int(self.screenshot_long_edge))
            pos = await loop.run_in_executor(
                None, lambda: mouse_click(int(x), int(y), scale,
                                          button or "left", 2 if double else 1))
        except Exception as e:
            audit(sender, "click", {"error": str(e)[:150]})
            return _err(f"点击失败：{type(e).__name__}: {e}")
        audit(sender, "click", {"scaled": [x, y], "real": [pos["x"], pos["y"]],
                                "button": button, "double": bool(double)})
        return mcp_types.CallToolResult(content=[_txt(
            f"已在真实屏幕 ({pos['x']}, {pos['y']}) {'双击' if double else '点击'}"
            f"（{button} 键）。建议截一张新图确认结果。")])


@dataclass
class DesktopTypeTool(_Base, FunctionTool):
    name: str = "desktop_type"
    description: str = (
        "向部署者电脑当前聚焦的输入框键入文本（先用 desktop_click 让目标获得焦点）。"
        "支持中文。confirm 模式下需要先 desktop_announce。"
    )
    parameters: dict = field(default_factory=lambda: {
        "type": "object",
        "properties": {"text": {"type": "string", "description": "要键入的文本"}},
        "required": ["text"],
    })

    async def call(self, context, text: str = "", **_kw) -> mcp_types.CallToolResult:
        ok, sender = self._perm(context)
        if not ok:
            return _err(sender)
        if gate := self._gate(sender, "键入"):
            return _err(gate)
        if not str(text):
            return _err("text 不能为空。")
        loop = asyncio.get_running_loop()
        try:
            info = await loop.run_in_executor(None, type_text, str(text))
        except Exception as e:
            audit(sender, "type", {"error": str(e)[:150]})
            return _err(f"键入失败：{type(e).__name__}: {e}")
        audit(sender, "type", {"chars": info["chars"]})
        return mcp_types.CallToolResult(content=[_txt(
            f"已键入 {info['chars']} 个字符到当前焦点窗口。建议截一张新图确认结果。")])


@dataclass
class DesktopKeyTool(_Base, FunctionTool):
    name: str = "desktop_key"
    description: str = (
        "按一次键或快捷键：key='enter'，或 key='s' + modifiers=['ctrl'] 表示 Ctrl+S。"
        "confirm 模式下需要先 desktop_announce。"
    )
    parameters: dict = field(default_factory=lambda: {
        "type": "object",
        "properties": {
            "key": {"type": "string",
                    "description": "键名：enter/esc/tab/space/up/down 或单个字符"},
            "modifiers": {"type": "array", "items": {"type": "string"},
                          "description": "修饰键，如 ['ctrl'] / ['alt'] / ['win']"},
        },
        "required": ["key"],
    })

    async def call(self, context, key: str = "", modifiers: list | None = None,
                   **_kw) -> mcp_types.CallToolResult:
        ok, sender = self._perm(context)
        if not ok:
            return _err(sender)
        if gate := self._gate(sender, "按键"):
            return _err(gate)
        loop = asyncio.get_running_loop()
        try:
            info = await loop.run_in_executor(
                None, lambda: key_press(str(key),
                                        [str(m) for m in (modifiers or [])]))
        except Exception as e:
            audit(sender, "key", {"error": str(e)[:150]})
            return _err(f"按键失败：{type(e).__name__}: {e}")
        audit(sender, "key", info)
        prefix = " + ".join(info["modifiers"])
        return mcp_types.CallToolResult(content=[_txt(
            f"已按 {prefix + ' + ' if prefix else ''}{info['key']}。"
            f"建议截一张新图确认结果。")])


@dataclass
class DesktopScrollTool(_Base, FunctionTool):
    name: str = "desktop_scroll"
    description: str = (
        "在屏幕坐标处滚动滚轮。steps 正数向上、负数向下，一格约一行。无需 announce。"
    )
    parameters: dict = field(default_factory=lambda: {
        "type": "object",
        "properties": {
            "x": {"type": "integer", "description": "缩放截图上的横坐标"},
            "y": {"type": "integer", "description": "缩放截图上的纵坐标"},
            "steps": {"type": "integer", "description": "滚动格数，正上负下，默认 3"},
        },
        "required": ["x", "y"],
    })

    async def call(self, context, x: int = 0, y: int = 0, steps: int = 3,
                   **_kw) -> mcp_types.CallToolResult:
        ok, sender = self._perm(context)
        if not ok:
            return _err(sender)
        loop = asyncio.get_running_loop()
        try:
            info = await loop.run_in_executor(
                None, lambda: mouse_scroll(int(x), int(y), int(steps), 1.0))
        except Exception as e:
            audit(sender, "scroll", {"error": str(e)[:150]})
            return _err(f"滚动失败：{type(e).__name__}: {e}")
        audit(sender, "scroll", info)
        return mcp_types.CallToolResult(content=[_txt(
            f"已在 ({info['x']}, {info['y']}) 滚动 {info['steps']} 格。")])


def build_tools(allowed_senders: list[str], consent_mode: str,
                screenshot_long_edge: int) -> list[FunctionTool]:
    common = dict(allowed_senders=list(allowed_senders or []),
                  consent_mode=str(consent_mode or "confirm"),
                  screenshot_long_edge=int(screenshot_long_edge or 2048))
    return [
        DesktopScreenshotTool(**common),
        DesktopAnnounceTool(**common),
        DesktopClickTool(**common),
        DesktopTypeTool(**common),
        DesktopKeyTool(**common),
        DesktopScrollTool(**common),
    ]
