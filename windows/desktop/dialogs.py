"""原生消息框。

为什么不用 tkinter.messagebox 兜底
----------------------------------
tkinter 在 PyInstaller 里要额外带 Tcl/Tk（约 10MB），
而且它的窗口样式和 Windows 10/11 完全不搭，弹出来像上个时代的软件。
这里直接用 user32.MessageBoxW，零依赖、零体积、样式跟随系统。
"""

from __future__ import annotations

import os
import sys

MB_OK = 0x0
MB_ICONERROR = 0x10
MB_ICONWARNING = 0x30
MB_ICONINFORMATION = 0x40
MB_TOPMOST = 0x40000
MB_SETFOREGROUND = 0x10000


def _message_box(text: str, title: str, flags: int) -> None:
    if os.name != "nt":
        print(f"[{title}] {text}", file=sys.stderr)
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, flags | MB_TOPMOST)
    except Exception:
        print(f"[{title}] {text}", file=sys.stderr)


def show_error(title: str, text: str) -> None:
    _message_box(text, title, MB_OK | MB_ICONERROR | MB_SETFOREGROUND)


def show_warning(title: str, text: str) -> None:
    _message_box(text, title, MB_OK | MB_ICONWARNING | MB_SETFOREGROUND)


def show_info(title: str, text: str) -> None:
    _message_box(text, title, MB_OK | MB_ICONINFORMATION | MB_SETFOREGROUND)
