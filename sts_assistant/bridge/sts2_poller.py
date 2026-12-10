"""Background HTTP poller for Slay the Spire 2 STS2_MCP local REST API (port 15526)."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable

from sts_assistant.bridge.comm_parser import parse_comm_payload
from sts_assistant.models import GameState

STS2_MCP_BASE = "http://127.0.0.1:15526"


class STS2MCPPoller:
    """Polls STS2_MCP REST / MCP endpoints without requiring external packages."""

    def __init__(
        self,
        on_state: Callable[[GameState | None, str], None],
        base_url: str = STS2_MCP_BASE,
        poll_interval: float = 0.45,
    ) -> None:
        self.on_state = on_state
        self.base_url = base_url.rstrip("/")
        self.poll_interval = poll_interval
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_raw = ""
        self._active_endpoint: str | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _fetch_json(self, path: str, method: str = "GET", body: dict | None = None) -> tuple[str, dict] | None:
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=0.6) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return raw, parsed
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
            return None
        return None

    def _probe_state(self) -> tuple[str, dict] | None:
        candidates = (
            [self._active_endpoint]
            if self._active_endpoint
            else ["/state", "/api/state", "/game_state", "/run/state"]
        )
        for path in candidates:
            if not path:
                continue
            res = self._fetch_json(path)
            if res is not None:
                self._active_endpoint = path
                return res

        # Fallback: try MCP JSON-RPC tool call on /mcp if REST state endpoint isn't used
        mcp_body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "sts2_get_state", "arguments": {}},
        }
        res = self._fetch_json("/mcp", method="POST", body=mcp_body)
        if res is not None:
            raw, data = res
            result = data.get("result", {})
            content = result.get("content", []) if isinstance(result, dict) else []
            if content and isinstance(content[0], dict) and "text" in content[0]:
                try:
                    inner = json.loads(content[0]["text"])
                    if isinstance(inner, dict):
                        return content[0]["text"], inner
                except json.JSONDecodeError:
                    pass
            return raw, data
        return None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            res = self._probe_state()
            if res is not None:
                raw, payload = res
                if raw != self._last_raw:
                    self._last_raw = raw
                    state = parse_comm_payload(payload)
                    self.on_state(state, "STS2_MCP 实时同步")
            time.sleep(self.poll_interval)
