"""Persistent Windows.Media.Ocr client communicating with win_ocr_worker.ps1."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path


def _resolve_worker_script() -> Path:
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidate = meipass / "sts_assistant" / "vision" / "win_ocr_worker.ps1"
        if candidate.exists():
            return candidate
    return Path(__file__).resolve().parent / "win_ocr_worker.ps1"


WORKER_SCRIPT = _resolve_worker_script()


@dataclass(frozen=True)
class OcrLine:
    text: str
    x: float  # normalized 0..1
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w * 0.5

    @property
    def cy(self) -> float:
        return self.y + self.h * 0.5


class WinOcrClient:
    """Thread-safe persistent client for Windows native Chinese+English OCR."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._tmp_path = Path(tempfile.gettempdir()) / "sts2_assistant_frame.bmp"

    def _ensure_proc(self) -> subprocess.Popen[str]:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(WORKER_SCRIPT),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return self._proc

    def recognize_bmp_bytes(self, bmp_bytes: bytes) -> list[OcrLine]:
        with self._lock:
            self._tmp_path.write_bytes(bmp_bytes)
            proc = self._ensure_proc()
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(str(self._tmp_path) + "\n")
            proc.stdin.flush()
            resp = proc.stdout.readline()
            if not resp:
                return []
            try:
                data = json.loads(resp)
            except json.JSONDecodeError:
                return []
            if not data.get("ok"):
                return []
            lines: list[OcrLine] = []
            for item in data.get("lines", []):
                txt = str(item.get("text", "")).strip()
                if txt:
                    lines.append(
                        OcrLine(
                            text=txt,
                            x=float(item.get("x", 0.0)),
                            y=float(item.get("y", 0.0)),
                            w=float(item.get("w", 0.0)),
                            h=float(item.get("h", 0.0)),
                        )
                    )
            return lines

    def close(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                try:
                    if self._proc.stdin:
                        self._proc.stdin.write("__EXIT__\n")
                        self._proc.stdin.flush()
                    self._proc.wait(timeout=1.5)
                except Exception:
                    self._proc.kill()
            self._proc = None
            try:
                self._tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
