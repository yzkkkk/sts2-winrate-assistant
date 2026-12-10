"""Local TCP JSON server receiving live state from CommunicationMod bridge."""
from __future__ import annotations

import json
import socket
import threading
from collections.abc import Callable

from sts_assistant.bridge.comm_parser import parse_comm_payload
from sts_assistant.models import GameState

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 17420


class StateReceiverServer:
    """Background newline-delimited JSON TCP server."""

    def __init__(
        self,
        on_state: Callable[[GameState | None, str], None],
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
    ) -> None:
        self.on_state = on_state
        self.host = host
        self.port = port
        self._stop_event = threading.Event()
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass

    def _serve(self) -> None:
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind((self.host, self.port))
            srv.listen(4)
            srv.settimeout(0.5)
            self._sock = srv
        except OSError:
            return

        while not self._stop_event.is_set():
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._handle_client, args=(conn,), daemon=True)
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        buf = b""
        with conn:
            while not self._stop_event.is_set():
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    text = line.decode("utf-8", errors="ignore").strip()
                    if not text:
                        continue
                    try:
                        payload = json.loads(text)
                        state = parse_comm_payload(payload)
                        self.on_state(state, "CommunicationMod 实时同步")
                    except Exception:
                        continue
