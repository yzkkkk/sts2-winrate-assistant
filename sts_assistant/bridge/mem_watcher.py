"""Background daemon running Sts2MemReader.exe + SaveFileWatcher for zero-mod memory telemetry."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from sts_assistant.bridge.comm_parser import parse_comm_payload
from sts_assistant.bridge.save_watcher import SaveFileWatcher
from sts_assistant.models import GameState, ScreenType


def _resolve_mem_reader_exe() -> Path:
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        meipass = Path(getattr(sys, "_MEIPASS", exe_dir))
        for candidate in (
            exe_dir / "bin" / "Sts2MemReader.exe",
            meipass / "bin" / "Sts2MemReader.exe",
        ):
            if candidate.exists():
                return candidate
        return exe_dir / "bin" / "Sts2MemReader.exe"
    return Path(__file__).resolve().parents[2] / "bin" / "Sts2MemReader.exe"


MEM_READER_EXE = _resolve_mem_reader_exe()


class MemoryWatcher:
    """Reads live Slay the Spire 2 .NET 9 memory via ClrMD + exact map from current_run.save."""

    def __init__(
        self,
        on_state: Callable[[GameState | None, str], None],
        on_status: Callable[[str], None] | None = None,
        interval: float = 0.5,
    ) -> None:
        self.on_state = on_state
        self.on_status = on_status
        self.interval = interval
        self._proc: subprocess.Popen[str] | None = None
        self._save_watcher = SaveFileWatcher(on_save_state=self._on_save_update, interval=0.7)
        self._latest_save: GameState | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_raw = ""

    @property
    def is_available(self) -> bool:
        return MEM_READER_EXE.exists()

    def _on_save_update(self, gs: GameState) -> None:
        self._latest_save = gs

    def _ensure_proc(self) -> subprocess.Popen[str] | None:
        if not MEM_READER_EXE.exists():
            return None
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [str(MEM_READER_EXE), "--daemon"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return self._proc

    def start(self) -> None:
        self._save_watcher.start()
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._save_watcher.stop()
        if self._proc is not None and self._proc.poll() is None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write("__EXIT__\n")
                    self._proc.stdin.flush()
                self._proc.wait(timeout=1.5)
            except Exception:
                self._proc.kill()
        self._proc = None

    def _merge_save_context(self, gs: GameState) -> GameState:
        sv = self._latest_save
        if sv is None:
            return gs
        # Only merge fallback data from save file if it genuinely belongs to the SAME live run!
        same_run = (
            sv.character == gs.character
            and sv.ascension_level == gs.ascension_level
            and sv.act == gs.act
            and abs(sv.floor - gs.floor) <= 1
        )
        if not same_run:
            return gs
        if not gs.act_boss:
            gs.act_boss = sv.act_boss
        if not gs.map_nodes and sv.map_nodes:
            gs.map_nodes = dict(sv.map_nodes)
            gs.current_node = sv.current_node
            gs.next_nodes = list(sv.next_nodes)
        return gs

    def _run(self) -> None:
        while not self._stop_event.is_set():
            proc = self._ensure_proc()
            if proc is None:
                time.sleep(1.0)
                continue
            try:
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write("poll\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
                if not line:
                    time.sleep(self.interval)
                    continue
                line = line.strip()
                if line == self._last_raw:
                    time.sleep(self.interval)
                    continue
                self._last_raw = line
                payload = json.loads(line)
                if payload.get("in_game") is False:
                    reason = payload.get("reason", "")
                    if self.on_status:
                        msg = "等待启动《杀戮尖塔2》" if reason == "not_running" else "游戏主菜单 · 等待开局"
                        self.on_status(msg)
                    self.on_state(None, msg if reason else "游戏主菜单")
                else:
                    gs = parse_comm_payload(payload)
                    if gs is not None:
                        gs = self._merge_save_context(gs)
                        if gs.screen_type == ScreenType.NONE and gs.next_nodes:
                            gs.screen_type = ScreenType.MAP
                        self.on_state(gs, "内存直读 (免Mod)")
            except Exception:
                pass
            time.sleep(self.interval)
