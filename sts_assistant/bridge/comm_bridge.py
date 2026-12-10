"""Standalone CommunicationMod stdin/stdout bridge script.

Configure CommunicationMod's config.properties:
    command=python "C:/.../sts-assistant/sts_assistant/bridge/comm_bridge.py"
    runAtGameStart=true
"""
from __future__ import annotations

import socket
import sys

HOST = "127.0.0.1"
PORT = 17420


def main() -> None:
    # Handshake required by CommunicationMod on startup
    sys.stdout.write("ready\n")
    sys.stdout.flush()

    sock: socket.socket | None = None
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        if sock is None:
            try:
                sock = socket.create_connection((HOST, PORT), timeout=1.0)
            except OSError:
                sock = None
        if sock is not None:
            try:
                sock.sendall((line + "\n").encode("utf-8"))
            except OSError:
                try:
                    sock.close()
                except OSError:
                    pass
                sock = None


if __name__ == "__main__":
    main()
