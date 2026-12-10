"""Background zero-mod screen watcher that captures STS2 and runs OCR + state extraction."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable

from sts_assistant.bridge.save_watcher import SaveFileWatcher
from sts_assistant.models import GameState, ScreenType
from sts_assistant.ui.win32_overlay import find_sts_window_info
from sts_assistant.vision.ocr_client import WinOcrClient
from sts_assistant.vision.screen_capture import capture_window
from sts_assistant.vision.screen_parser import RunMemory, extract_game_state_from_ocr


class ScreenWatcher:
    """Combines current_run.save telemetry with Windows OCR for zero-mod STS2 state."""

    def __init__(
        self,
        on_state: Callable[[GameState | None, str], None],
        on_status: Callable[[str], None] | None = None,
        ignore_box_fn: Callable[[], tuple[int, int, int, int] | None] | None = None,
        interval: float = 0.75,
    ) -> None:
        self.on_state = on_state
        self.on_status = on_status
        self.ignore_box_fn = ignore_box_fn
        self.interval = interval
        self.memory = RunMemory()
        self._save_watcher = SaveFileWatcher(on_save_state=self._on_save_update, interval=0.6)
        self._ocr = WinOcrClient()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_sig: tuple | None = None
        self.paused = False

    def _on_save_update(self, gs: GameState) -> None:
        self.memory.update_from_save(gs)
        # Emit save-backed map/deck state immediately if OCR isn't showing an active overlay screen
        if self._last_sig is None or self._last_sig[0] in (ScreenType.MAP, ScreenType.NONE):
            self.on_state(gs, "实时存档直读 (免Mod)")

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
        self._ocr.close()

    def _state_signature(self, st: GameState) -> tuple:
        hand_sig = tuple(c.id for c in st.combat.hand) if st.combat else ()
        mon_sig = tuple((m.current_hp, m.move_base_damage) for m in st.combat.monsters) if st.combat else ()
        draft_sig = tuple(c.id for c in st.card_choices)
        ev_sig = tuple(o.text for o in st.event.options) if st.event else ()
        shop_sig = (
            tuple((c.id, c.price) for c in st.shop.cards) if st.shop else (),
            tuple((r.id, r.price) for r in st.shop.relics) if st.shop else (),
        )
        return (st.screen_type, st.current_hp, st.gold, st.floor, hand_sig, mon_sig, draft_sig, ev_sig, shop_sig)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            if self.paused:
                time.sleep(0.3)
                continue

            win = find_sts_window_info()
            if win is None:
                if self.on_status:
                    self.on_status("免Mod就绪 · 等待打开《杀戮尖塔2》")
                time.sleep(self.interval)
                continue

            hwnd, rect = win
            frame = capture_window(hwnd, rect)
            if frame is None:
                time.sleep(self.interval)
                continue

            lines = self._ocr.recognize_bmp_bytes(frame.to_bmp_bytes())
            # Filter out OCR lines inside our own overlay rectangle so BitBlt never reads our HUD
            if self.ignore_box_fn is not None:
                obox = self.ignore_box_fn()
                if obox is not None:
                    ox1, oy1, ox2, oy2 = obox
                    gx1, gy1, gx2, gy2 = rect
                    gw = max(1, gx2 - gx1)
                    gh = max(1, gy2 - gy1)
                    nx1, ny1 = (ox1 - gx1) / gw, (oy1 - gy1) / gh
                    nx2, ny2 = (ox2 - gx1) / gw, (oy2 - gy1) / gh
                    lines = [l for l in lines if not (nx1 <= l.cx <= nx2 and ny1 <= l.cy <= ny2)]
            state = extract_game_state_from_ocr(lines, frame, self.memory)
            sig = self._state_signature(state)
            if sig != self._last_sig:
                self._last_sig = sig
                if state.screen_type != ScreenType.NONE or len(lines) > 0:
                    self.on_state(state, "免Mod画面实时识别")
            time.sleep(self.interval)
