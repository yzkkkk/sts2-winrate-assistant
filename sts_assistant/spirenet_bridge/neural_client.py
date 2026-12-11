"""Local TCP client & managed sidecar launcher for zero-mod SpireNet neural inference."""
from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from sts_assistant.models import AnalysisResult, GameState, RecommendationOption, ScreenType
from sts_assistant.engine.combat import find_guaranteed_board_lethal
from sts_assistant.spirenet_bridge.frame_builder import (
    CALC6_RESET_FLAGS,
    ActionLabel,
    SpireNetFrameBuilder,
    SpireNetVocab,
    find_spirenet_runtime_dir,
)

_U32 = struct.Struct("<I")
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 47800

_SCREEN_TITLES = {
    ScreenType.COMBAT: "出牌选择",
    ScreenType.CARD_REWARD: "抓牌选择",
    ScreenType.MAP: "路线选择",
    ScreenType.SHOP_SCREEN: "商店选择",
    ScreenType.EVENT: "事件选择",
    ScreenType.REST: "篝火选择",
    ScreenType.DECK_SELECT: "选牌决策",
}


class SpireNetAdvisorClient:
    """Connects zero-mod ClrMD GameStates to local SpireAdvisor neural inference server."""

    def __init__(
        self,
        runtime_dir: Path | None = None,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        auto_start: bool = True,
    ) -> None:
        self.runtime_dir = runtime_dir or find_spirenet_runtime_dir()
        self.host = host
        self.port = port
        self.auto_start = auto_start
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._proc: subprocess.Popen | None = None
        self._starting = False
        self._req_id = 0
        self._last_start_attempt = 0.0
        self._last_error = ""
        self._vocab: SpireNetVocab | None = None
        self._builder: SpireNetFrameBuilder | None = None

        if self.runtime_dir is not None:
            vocab_dir = self.runtime_dir / "spire-advisor" / "vocab"
            if (vocab_dir / "vocab.json").exists():
                self._vocab = SpireNetVocab(vocab_dir)
                self._builder = SpireNetFrameBuilder(self._vocab)

    @property
    def available(self) -> bool:
        return (
            self.runtime_dir is not None
            and self._builder is not None
            and (self.runtime_dir / "venv" / "Scripts" / "python.exe").exists()
            and (self.runtime_dir / "spire-advisor" / "server" / "advisor_server.py").exists()
        )

    @property
    def last_error(self) -> str:
        return self._last_error

    def start_background(self) -> None:
        """Start the local SpireNet sidecar server asynchronously (non-blocking for UI)."""
        if not self.available or self._starting:
            return
        now = time.monotonic()
        if now - self._last_start_attempt < 10.0:
            return
        self._last_start_attempt = now
        self._starting = True
        threading.Thread(target=self._ensure_server_thread, daemon=True, name="spirenet-launcher").start()

    def _ensure_server_thread(self) -> None:
        try:
            if self._probe_port():
                return
            assert self.runtime_dir is not None
            py = self.runtime_dir / "venv" / "Scripts" / "python.exe"
            srv = self.runtime_dir / "spire-advisor" / "server" / "advisor_server.py"
            vocab_dir = self.runtime_dir / "spire-advisor" / "vocab"
            models_dir = self.runtime_dir / "models"
            log_file = self.runtime_dir / "server.log"

            env = os.environ.copy()
            env["SPIREADVISOR_MODELS_DIR"] = str(models_dir)
            env["PYTHONUTF8"] = "1"
            cmd = [
                str(py),
                "-B",
                str(srv),
                "--host",
                self.host,
                "--port",
                str(self.port),
                "--device",
                "cpu",
                "--vocab-dir",
                str(vocab_dir),
                "--parent-pid",
                str(os.getpid()),
                "--log",
                str(log_file),
            ]
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            self._proc = subprocess.Popen(
                cmd,
                cwd=str(srv.parent),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            # Wait up to 25s for initial model load & TCP listen
            for _ in range(100):
                if self._probe_port():
                    return
                if self._proc.poll() is not None:
                    self._last_error = f"server exited ({self._proc.returncode})"
                    return
                time.sleep(0.25)
        except Exception as e:
            self._last_error = f"launch error: {e}"
        finally:
            self._starting = False

    def _probe_port(self) -> bool:
        try:
            with socket.create_connection((self.host, self.port), timeout=0.4):
                return True
        except OSError:
            return False

    def _close_sock(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _recv_exact(self, sock: socket.socket, n: int) -> bytes:
        buf = bytearray(n)
        view = memoryview(buf)
        got = 0
        while got < n:
            k = sock.recv_into(view[got:])
            if k == 0:
                raise OSError("unexpected EOF from SpireNet server")
            got += k
        return bytes(buf)

    def _call(self, header: dict[str, Any], frame_bytes: bytes = b"", timeout: float = 2.5) -> dict[str, Any]:
        if self._sock is None:
            s = socket.create_connection((self.host, self.port), timeout=timeout)
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.settimeout(timeout)
            self._sock = s
        jb = json.dumps(header, separators=(",", ":")).encode("utf-8")
        payload = _U32.pack(len(jb)) + jb + frame_bytes
        self._sock.sendall(_U32.pack(len(payload)) + payload)
        head = self._recv_exact(self._sock, 4)
        (n,) = _U32.unpack(head)
        body = self._recv_exact(self._sock, n)
        return json.loads(body.decode("utf-8"))

    def infer_state(self, state: GameState) -> AnalysisResult | None:
        """Run real SpireNet neural inference on GameState; returns None to trigger clean rule fallback."""
        if not self.available or self._builder is None:
            return None
        built = self._builder.build(state)
        if built is None:
            return None
        frame_bytes, action_labels, _kind = built

        with self._lock:
            if self._sock is None and not self._probe_port():
                if self.auto_start:
                    self.start_background()
                return None
            self._req_id += 1
            hdr = {
                "op": "infer",
                "id": self._req_id,
                "game": f"zeromod_{state.character}_{state.ascension_level}",
                "prev_action": -1,
                "peek": True,
                "reset_flags": CALC6_RESET_FLAGS,
                "game_mode": "Standard",
            }
            try:
                resp = self._call(hdr, frame_bytes, timeout=2.5)
            except Exception as e:
                self._last_error = str(e)
                self._close_sock()
                if self.auto_start:
                    self.start_background()
                return None

        if not resp.get("ok"):
            self._last_error = str(resp.get("error", "infer failed"))
            return None

        return self._format_result(state, resp, action_labels)

    def _format_result(
        self,
        state: GameState,
        resp: dict[str, Any],
        labels: list[ActionLabel],
    ) -> AnalysisResult:
        pwin_pct = round(max(0.0, min(100.0, float(resp.get("pwin", 0.5)) * 100.0)), 1)
        infer_ms = float(resp.get("infer_ms", 0.0) or 0.0)
        model_char = str(resp.get("model_character", "") or "")
        ux_event = resp.get("ux_guard_event")
        hp_pred = resp.get("hp_pred")
        floors_pred = resp.get("floors_pred")

        actions_raw = resp.get("actions") or []
        options: list[RecommendationOption] = []
        for idx, item in enumerate(actions_raw[:4], start=1):
            row = int(item.get("row", 0))
            if not (0 <= row < len(labels)):
                continue
            lbl = labels[row]
            prob = float(item.get("prob", 0.0)) * 100.0
            d_logit = float(item.get("delta_logit", 0.0))
            banned = bool(item.get("banned", False))

            if idx == 1:
                tag = "毒杀" if ux_event == "poison_lethal" else "AI首选"
            elif banned:
                tag = "禁选"
            elif prob >= 20.0:
                tag = "强备选"
            elif prob >= 5.0:
                tag = "备选"
            else:
                tag = "偏弱"

            if idx == 1 and ux_event == "poison_lethal":
                reason = "SpireNet UXGuard 判定：敌方行动前安全毒杀必胜，直接结束回合"
            elif idx == 1:
                reason = f"SpireNet 神经网络首推（策略置信度 {prob:.1f}%）"
            else:
                reason = f"策略置信度 {prob:.1f}% · 相对最优优势差 {d_logit:+.2f}"

            # Map delta_logit cleanly into displayable relative delta & winrate estimate
            est_wr = round(max(0.5, min(99.5, pwin_pct + d_logit * 2.5)), 1)
            est_delta = round(prob if idx == 1 else max(-30.0, d_logit * 2.5), 1)
            options.append(
                RecommendationOption(
                    rank=idx,
                    title=lbl.title,
                    subtitle=lbl.subtitle,
                    winrate_pct=est_wr,
                    delta_pct=est_delta,
                    reason=reason,
                    tag=tag,
                    highlight_coords=[lbl.coords] if lbl.coords else [],
                    metric_top=f"{prob:.1f}%",
                    metric_bottom=("最佳" if idx == 1 else f"Δ{d_logit:+.1f}"),
                )
            )

        # Deterministic exact board-lethal guard:
        # In PPO training, playing extra harmless block/draw cards before lethal has identical reward,
        # so promote an exact 0-potion, 0-HP-loss kill sequence to #1 for immediate, clean human execution.
        if state.screen_type == ScreenType.COMBAT and ux_event != "poison_lethal":
            lethal = find_guaranteed_board_lethal(state)
            if lethal is not None:
                seq_title, n_cards, total_ehp = lethal
                lethal_opt = RecommendationOption(
                    rank=1,
                    title=seq_title,
                    subtitle=f"精确斩杀全部敌人（目标总血甲 {total_ehp}，{n_cards}张牌 0 掉血 0 耗药）",
                    winrate_pct=pwin_pct,
                    delta_pct=100.0,
                    reason="精确斩杀校验通过：无需多余格挡/过牌，按顺序直接秒杀",
                    tag="斩杀",
                    metric_top="必杀",
                    metric_bottom="0掉血",
                )
                shifted: list[RecommendationOption] = [lethal_opt]
                for opt in options[:3]:
                    opt.rank = len(shifted) + 1
                    if opt.tag == "AI首选":
                        opt.tag = "AI参考"
                    if opt.metric_bottom == "最佳":
                        opt.metric_bottom = "AI单步"
                    shifted.append(opt)
                options = shifted

        # Build concise screen summary
        base_title = _SCREEN_TITLES.get(state.screen_type, "AI 决策")
        if state.screen_type == ScreenType.DECK_SELECT and state.deck_select:
            m = state.deck_select.mode.upper()
            if m == "ENCHANT":
                base_title = f"附魔选牌·{state.deck_select.enchantment_name or state.deck_select.enchantment_id}"
            elif m == "UPGRADE":
                base_title = "升级选牌"
            elif m == "TRANSFORM":
                base_title = "变化选牌"
            elif m == "REMOVE":
                base_title = "删牌选择"
            elif m == "ADD_CARD":
                base_title = "自选卡牌加入牌组"

        parts = []
        if state.screen_type == ScreenType.COMBAT and state.combat:
            parts.append(f"第{state.combat.turn}回合 能量{state.combat.energy}/{state.combat.max_energy}")
            if isinstance(hp_pred, (int, float)):
                hp_pct = max(0, min(100, int(round(hp_pred * 100.0))))
                parts.append(f"预计战后血量 {hp_pct}%")
        else:
            parts.append(f"第{state.act}幕 {state.floor}层 · 血量 {state.current_hp}/{state.max_hp} · 金币 {state.gold}G")
            if isinstance(floors_pred, (int, float)) and floors_pred > 0:
                parts.append(f"预计剩余 {floors_pred:.0f}层")
        if ux_event:
            parts.append(f"护栏:{ux_event}")

        return AnalysisResult(
            screen_type=state.screen_type,
            screen_title_zh=base_title,
            baseline_winrate_pct=pwin_pct,
            summary=" · ".join(parts),
            options=options,
            engine_tag=f"SpireNet AI · {infer_ms:.0f}ms",
        )

    def stop(self) -> None:
        self._close_sock()
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None


_DEFAULT_CLIENT: SpireNetAdvisorClient | None = None
_DEFAULT_LOCK = threading.Lock()


def get_default_neural_client() -> SpireNetAdvisorClient:
    global _DEFAULT_CLIENT
    with _DEFAULT_LOCK:
        if _DEFAULT_CLIENT is None:
            _DEFAULT_CLIENT = SpireNetAdvisorClient(auto_start=True)
        return _DEFAULT_CLIENT
