"""Entry point for Slay the Spire 2 Real-Time Win-Rate Assistant."""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time
from pathlib import Path

from sts_assistant.ui.overlay import OverlayApp

APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
PID_FILE = APP_DIR / ".assistant.pid"
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _terminate_previous_instance() -> None:
    """Ensure only one assistant window exists by closing any previous run_assistant instance."""
    if not PID_FILE.exists():
        return
    try:
        old_pid = int(PID_FILE.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return
    if old_pid <= 0 or old_pid == os.getpid():
        return

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, old_pid)
    if not handle:
        return
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = ctypes.c_uint32(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            exe_name = Path(buf.value).name.lower()
            allowed_names = {"python.exe", "pythonw.exe", Path(sys.executable).name.lower()}
            if exe_name in allowed_names:
                kernel32.TerminateProcess(handle, 0)
                time.sleep(0.1)
    finally:
        kernel32.CloseHandle(handle)


def main() -> None:
    parser = argparse.ArgumentParser(description="杀戮尖塔2实时胜率辅助悬浮窗")
    parser.add_argument(
        "--demo",
        choices=["combat", "draft", "map", "shop", "event"],
        default="combat",
        help="启动时默认展示的演练场景",
    )
    args = parser.parse_args()

    _terminate_previous_instance()
    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass

    _enable_dpi_awareness()
    app = OverlayApp(initial_demo=args.demo)
    try:
        app.run()
    finally:
        try:
            if PID_FILE.exists() and PID_FILE.read_text(encoding="utf-8").strip() == str(os.getpid()):
                PID_FILE.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
