"""Stands for the broker in tests of ``GitHub``: every token comes from the invented server of the test."""

from __future__ import annotations

import json
from typing import Any

from clawdigger.github import Send, api_of
from clawdigger.platform import PlatformError

#: The same rights as in internal/broker/broker.go.
RIGHTS = {
    "read": {"contents": "read", "metadata": "read", "pull_requests": "read"},
    "comment": {"metadata": "read", "pull_requests": "write"},
    "close": {"contents": "write", "metadata": "read", "pull_requests": "write"},
    "issue": {"issues": "write", "metadata": "read"},
    "react": {"issues": "write", "metadata": "read", "pull_requests": "write"},
    "check": {"checks": "write", "metadata": "read"},
    "read-checks": {"checks": "read", "metadata": "read"},
    "read-statuses": {"metadata": "read", "statuses": "read"},
}


class AppTokens:
    def __init__(self, send: Send, url: str = "https://github.com") -> None:
        self._send, self._api = send, api_of(url)

    def token(self, repository: str, purpose: str) -> str:
        rights = RIGHTS[purpose] if purpose != "advise" else self._advising(repository)
        body = json.dumps({"permissions": rights}).encode()
        return self._send("POST", f"{self._api}/app/installations/5/access_tokens", {"Authorization": "app"}, body)["token"]

    def _advising(self, repository: str) -> dict[str, str]:
        granted = self._send("GET", f"{self._api}/repos/{repository}/installation", {"Authorization": "app"}, None)["permissions"]
        if granted.get("repository_advisories") != "write":
            raise PlatformError('no permission "Repository security advisories: Read and write"', 403)
        return {"metadata": "read", "repository_advisories": "write"}

    def own_name(self) -> str:
        return f"{self._send('GET', f'{self._api}/app', {'Authorization': 'app'}, None)['slug']}[bot]"

    def installed(self) -> dict[str, Any]:
        raise NotImplementedError
