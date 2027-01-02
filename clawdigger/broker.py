"""Asks the broker, the only program that has the key of the GitHub App and the key for Claude.

It answers on a Unix socket, see ``internal/broker``. This process reads content of strangers, so it must never
have a key itself: without the broker nothing goes on, and there is no other way.

@relation(REV-019, scope=file)
"""

from __future__ import annotations

import http.client
import json
import socket
from pathlib import Path
from typing import Any

import anthropic
import httpx2

from clawdigger.platform import PlatformError

TIMEOUT = 180  # seconds, GitHub is asked many times for the repositories of a large installation
MAX_ANSWER = 20_000_000


class _Connection(http.client.HTTPConnection):
    def __init__(self, path: Path) -> None:
        super().__init__("broker", timeout=TIMEOUT)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self._path))


class Broker:
    """Gives the access tokens for ``GitHub``, and a client for Claude."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def token(self, repository: str, purpose: str) -> str:
        return self._text(self._ask("POST", "/v1/token", {"repository": repository, "purpose": purpose}), "token")

    def own_name(self) -> str:
        return self._text(self._ask("GET", "/v1/app"), "name")

    def installed(self) -> dict[str, str]:
        found = self._ask("GET", "/v1/repositories").get("repositories")
        if not isinstance(found, dict):
            raise PlatformError("the broker gave no usable answer")
        return {str(name): str(branch) for name, branch in found.items()}

    def claude(self) -> anthropic.Anthropic:
        # The broker replaces the key. Without "trust_env", no variable can lead past it.
        return anthropic.Anthropic(api_key="broker", base_url="http://broker", max_retries=5, http_client=(
            anthropic.DefaultHttpxClient(transport=_ToBroker(self._path), trust_env=False)))

    def _ask(self, method: str, path: str, question: dict[str, str] | None = None) -> dict[str, Any]:
        connection = _Connection(self._path)
        try:
            connection.request(method, path, json.dumps(question) if question else None, {"Content-Type": "application/json"})
            answer = connection.getresponse()
            status, data = answer.status, json.loads(answer.read(MAX_ANSWER))
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise PlatformError(f"the broker does not answer: {error}") from error
        finally:
            connection.close()
        if not isinstance(data, dict):
            raise PlatformError("the broker gave no usable answer")
        if status != 200:
            of_github = data.get("status")
            raise PlatformError(str(data.get("error")), of_github if isinstance(of_github, int) else 0)
        return data

    @staticmethod
    def _text(answer: dict[str, Any], name: str) -> str:
        if not isinstance(found := answer.get(name), str) or not found:
            raise PlatformError("the broker gave no usable answer")
        return found


class _ToBroker(httpx2.BaseTransport):
    """Every request goes to the broker, also to addresses in answers, such as that of the results of a batch."""

    def __init__(self, path: Path) -> None:
        self._inner = httpx2.HTTPTransport(uds=str(path))

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        request.url = request.url.copy_with(scheme="http", host="broker", port=None, path=f"/claude{request.url.path}")
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()
