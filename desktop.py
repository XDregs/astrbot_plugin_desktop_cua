"""desktop.py - 本机桌面操作封装（截图 / 鼠标 / 键盘 / 审计）。

设计要点：
- 截图用 Pillow ImageGrab（多显示器 all_screens=True），零新增二进制依赖；
- 鼠标键盘用 pynput（requirements.txt 唯一依赖）；
- 坐标缩放：截图会按 long_edge 下采样省 token，模型给的坐标是**缩放后**
  的像素——本模块负责乘回原始分辨率，调用方无需关心；
- 所有动作写 JSONL 审计日志（plugin_data/desktop_cua_audit.jsonl），
  开源默认：不做任何白名单之外的隐藏行为。

开源说明：本文件不含任何用户个人信息，路径全部来自 AstrBot 数据目录 API。
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import time
from pathlib import Path
from typing import Any

AUDIT_NAME = "desktop_cua_audit.jsonl"

# 「先说再做」的有效期：announce 之后 120 秒内的点击/打字放行
ANNOUNCE_TTL = 120.0

_announce_ts: dict[str, float] = {}  # sender_id -> 最后一次 announce 的时间


def _audit_file() -> Path:
    from astrbot.core.utils.astrbot_path import get_astrbot_data_path
    d = Path(get_astrbot_data_path()) / "plugin_data" / "astrbot_plugin_desktop_cua"
    d.mkdir(parents=True, exist_ok=True)
    return d / AUDIT_NAME


def audit(sender: str, action: str, detail: dict[str, Any]) -> None:
    try:
        rec = {"ts": time.time(), "sender": sender, "action": action, **detail}
        with _audit_file().open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass  # 审计失败不阻塞动作本身


def sender_allowed(sender: str, allowed: list[str]) -> bool:
    return bool(sender) and sender in {str(x).strip() for x in allowed}


def note_announce(sender: str, intent: str) -> None:
    _announce_ts[sender] = time.time()
    audit(sender, "announce", {"intent": str(intent)[:200]})


def announce_ok(sender: str) -> bool:
    ts = _announce_ts.get(sender, 0.0)
    return (time.time() - ts) <= ANNOUNCE_TTL


def announce_left(sender: str) -> int:
    ts = _announce_ts.get(sender, 0.0)
    return max(0, int(ANNOUNCE_TTL - (time.time() - ts)))


# ---------------------------------------------------------------- 截图

def compute_scale(orig_w: int, orig_h: int, long_edge: int) -> float:
    """截图缩放比（真实 / 缩放后）。模型坐标 × scale = 真实屏幕坐标。"""
    m = max(int(orig_w), int(orig_h))
    return 1.0 if m <= long_edge else m / float(long_edge)


def take_screenshot(long_edge: int = 2048) -> dict[str, Any]:
    """全屏截图（含多显示器）。返回 base64 与坐标缩放信息。

    返回 {b64, mime, scaled_w, scaled_h, orig_w, orig_h, scale}。
    scale = orig / scaled，模型坐标 × scale = 真实屏幕坐标。
    """
    from PIL import Image, ImageGrab

    img: Image.Image = ImageGrab.grab(all_screens=True)
    orig_w, orig_h = img.size
    m = max(orig_w, orig_h)
    if m > long_edge:
        ratio = long_edge / m
        img = img.resize((max(1, int(orig_w * ratio)), max(1, int(orig_h * ratio))))
    scaled_w, scaled_h = img.size
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)  # 无透明通道，JPEG 省 60% 体积
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    scale = compute_scale(orig_w, orig_h, long_edge)
    return {"b64": b64, "mime": "image/jpeg",
            "scaled_w": scaled_w, "scaled_h": scaled_h,
            "orig_w": orig_w, "orig_h": orig_h, "scale": scale}


# ---------------------------------------------------------------- 鼠标键盘

def _mouse():
    from pynput.mouse import Controller
    return Controller()


def _keyboard():
    from pynput.keyboard import Controller, Key
    return Controller(), Key


def mouse_click(x: int, y: int, scale: float, button: str = "left",
                clicks: int = 1) -> dict[str, int]:
    real_x = int(x * scale)
    real_y = int(y * scale)

    def _do():
        m = _mouse()
        m.position = (real_x, real_y)
        m.click(_btn(button), clicks)

    asyncio.get_running_loop().run_in_executor(None, _do)
    # pynput 是同步快操作，executor 异步跑完即可；给一点点击落定时间
    time.sleep(0.05)
    return {"x": real_x, "y": real_y}


def _btn(name: str):
    from pynput.mouse import Button
    return {"left": Button.left, "right": Button.right,
            "middle": Button.middle}.get(name, Button.left)


def mouse_scroll(x: int, y: int, steps: int, scale: float) -> dict[str, int]:
    """滚动。steps>0 向上，<0 向下（pynput 的 scroll 单位就是「格」）。"""
    real_x, real_y = int(x * scale), int(y * scale)
    steps = max(-30, min(30, int(steps) or (1 if steps else 1)))

    def _do():
        m = _mouse()
        m.position = (real_x, real_y)
        m.scroll(0, steps)

    asyncio.get_running_loop().run_in_executor(None, _do)
    time.sleep(0.05)
    return {"x": real_x, "y": real_y, "steps": steps}


_KEY_ALIASES = {
    "enter": "enter", "return": "enter", "esc": "esc", "escape": "esc",
    "tab": "tab", "space": "space", "backspace": "backspace",
    "delete": "delete", "del": "delete", "home": "home", "end": "end",
    "pageup": "page_up", "page_up": "page_up", "pagedown": "page_down",
    "page_down": "page_down", "up": "up", "down": "down",
    "left": "left", "right": "right", "win": "cmd", "meta": "cmd",
}


def key_press(key: str, modifiers: list[str] | None = None) -> dict[str, Any]:
    """按一次键（可带修饰键，如 key='a', modifiers=['ctrl']）。"""
    from pynput.keyboard import Controller as KController

    def _do():
        kb = KController()
        mods = []
        for m in (modifiers or []):
            k = _resolve_key(m)
            if k is not None:
                mods.append(k)
        target = _resolve_key(key)
        if target is None:
            raise ValueError(f"未知按键名：{key}")
        with kb.pressed(*mods):
            kb.press(target)
            kb.release(target)

    asyncio.get_running_loop().run_in_executor(None, _do)
    time.sleep(0.05)
    return {"key": key, "modifiers": modifiers or []}


def _resolve_key(name: str):
    from pynput.keyboard import Key, KeyCode
    n = str(name).strip().lower()
    n = _KEY_ALIASES.get(n, n)
    if len(n) == 1:
        return KeyCode.from_char(n)
    attr = n if hasattr(Key, n) else None
    return getattr(Key, attr) if attr else None


def type_text(text: str) -> dict[str, Any]:
    def _do():
        kb, _ = _keyboard()
        kb.type(str(text))

    asyncio.get_running_loop().run_in_executor(None, _do)
    time.sleep(0.05)
    return {"chars": len(text)}


def mouse_position() -> dict[str, int]:
    x, y = _mouse().position
    return {"x": int(x), "y": int(y)}
