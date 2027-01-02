"""Stands for clawdigger-sandbox in tests: answers jobs on a Unix socket, without cleaning up."""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

from clawdigger import checkers


def serve_checkers(path: Path, lists: Path | None = None) -> None:
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(path))
    listener.listen()

    def work() -> None:
        while True:
            connection, _ = listener.accept()
            with connection:
                connection.sendall(json.dumps(checkers._answer(checkers._receive(connection), lists)).encode())

    threading.Thread(target=work, daemon=True).start()
