"""Runs the analysers in a container of their own, without keys and without network.

The analysers read files of strangers. If one of them has a security hole, the
attacker is in a container that knows nothing and reaches nothing, and only for
this one job. The service talks to it over a Unix socket: one request and one
answer per connection, both JSON, the content of the files in Base64.

@relation(REV-108, scope=file)
"""

from __future__ import annotations

import base64
import json
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from clawdigger import analysers
from clawdigger.analysers import Analyser, Check, NotInstalledError, OutputError, Row

MAX_MESSAGE = 200_000_000
#: An analyser that takes files one by one can use its time limit several times.
ANSWER_TIMEOUT = 4 * analysers.TIMEOUT


def _receive(connection: socket.socket) -> bytes:
    parts, size = [], 0
    while part := connection.recv(1 << 20):
        parts.append(part)
        size += len(part)
        if size > MAX_MESSAGE:
            raise OutputError("the message is too long")
    return b"".join(parts)


def _answer(request: bytes, lists: Path | None = None) -> dict[str, object]:
    try:
        given = json.loads(request)
        # The name is not unique: cppcheck stands there for C and for C++.
        analyser = analysers.ANALYSERS[given["number"]]
        files = {path: base64.b64decode(content) for path, content in given["files"].items()}
        return {"rows": analysers.check_here(analyser, files, lists)}
    except NotInstalledError:
        return {"missing": True}
    except Exception as error:  # noqa: BLE001 - the service learns about every failure
        return {"error": f"{error}" if isinstance(error, OutputError) else f"{type(error).__name__}: {error}"}


def main(lists: Path = analysers.LISTS) -> None:
    """Does one job. Started as ``python -I -m clawdigger.checkers`` for each by clawdigger-sandbox, which ends whatever
    an analyser leaves behind, see ``internal/sandbox``."""
    sys.stdout.write(json.dumps(_answer(sys.stdin.buffer.read(), lists)))


def through(exchange: Callable[[dict[str, Any]], dict[str, Any]]) -> Check:
    """A check that somebody else does. ``exchange`` brings the job there and the answer back."""
    def check(analyser: Analyser, files: dict[str, bytes]) -> list[Row]:
        answer = exchange({
            "number": analysers.ANALYSERS.index(analyser),
            "files": {name: base64.b64encode(content).decode() for name, content in files.items()},
        })
        if answer.get("missing"):
            raise NotInstalledError(analyser.name)
        if "error" in answer:
            raise OutputError(str(answer["error"])[:500])
        return [(str(file), int(line), str(rule), str(text)) for file, line, rule, text in answer["rows"]]
    return check


def remote(path: Path) -> Check:
    """A check that lets the container behind the socket do the work."""
    def exchange(job: dict[str, Any]) -> dict[str, Any]:
        try:
            with socket.socket(socket.AF_UNIX) as connection:
                connection.settimeout(ANSWER_TIMEOUT)
                connection.connect(str(path))
                connection.sendall(json.dumps(job).encode())
                connection.shutdown(socket.SHUT_WR)
                return json.loads(_receive(connection))
        except (OSError, ValueError) as error:
            raise OutputError(f"the container with the checkers does not answer: {error}") from error
    return through(exchange)


if __name__ == "__main__":
    main()
