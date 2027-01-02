"""What the service asks the broker, here with an invented one. internal/broker tests the real one.

@relation(REV-019, scope=file)
"""

from __future__ import annotations

import json
import re
import socketserver
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest
import yaml
from app_tokens import RIGHTS

from clawdigger import cli, github, service
from clawdigger.broker import Broker
from clawdigger.platform import PlatformError

ROOT = Path(__file__).parent.parent
RESULTS = "https://api.anthropic.com/v1/messages/batches/msgbatch_1/results"
BATCH = {"id": "msgbatch_1", "type": "message_batch", "processing_status": "ended", "results_url": RESULTS,
         "request_counts": {"canceled": 0, "errored": 0, "expired": 1, "processing": 0, "succeeded": 0},
         "created_at": "2027-01-01T00:00:00Z", "expires_at": "2027-01-02T00:00:00Z", "ended_at": None,
         "archived_at": None, "cancel_initiated_at": None}


class Fake(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path: Path) -> None:
        self.answers: dict[str, tuple[int, bytes]] = {}
        self.calls: list[tuple[str, str, Any, str]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _do(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.calls.append((self.command, self.path, json.loads(body or b"null"), str(self.headers)))
                status, answer = fake.answers[self.path]
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            do_GET = do_POST = _do

            def address_string(self) -> str:
                return "socket"

            def log_message(self, *_args: object) -> None: ...

        super().__init__(str(path), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()


@pytest.fixture
def fake(tmp_path: Path) -> Iterator[Fake]:
    found = Fake(tmp_path / "broker.sock")
    yield found
    found.shutdown()
    found.server_close()


def test_tokens_and_names(fake: Fake, tmp_path: Path) -> None:
    broker = Broker(tmp_path / "broker.sock")
    fake.answers = {"/v1/token": (200, b'{"token": "ghs_x", "expires_at": "2027-01-01T00:00:00Z"}'),
                    "/v1/app": (200, b'{"name": "digger[bot]"}'),
                    "/v1/repositories": (200, b'{"repositories": {"a/b": "main"}}')}
    asker = github.GitHub("https://github.com", 7, broker)
    assert asker.access("a/b").token == "ghs_x"
    assert (asker.own_name(), asker.installed()) == ("digger[bot]", {"a/b": "main"})
    assert [call[:3] for call in fake.calls] == [
        ("POST", "/v1/token", {"repository": "a/b", "purpose": "read"}), ("GET", "/v1/app", None),
        ("GET", "/v1/repositories", None)]


@pytest.mark.parametrize(("status", "answer", "expected"), [
    (502, b'{"error": "POST /x: 422 no", "status": 422}', 422), (403, b'{"error": "not active", "status": 403}', 403),
    (502, b'{"error": "down", "status": "x"}', 0), (200, b"[]", 0), (200, b"{}", 0), (200, b'{"token": 1}', 0),
    (200, b'{"token": ""}', 0), (200, b"\xff", 0),
])
def test_errors_keep_the_status_of_github(fake: Fake, tmp_path: Path, status: int, answer: bytes, expected: int) -> None:
    fake.answers = {"/v1/token": (status, answer)}
    with pytest.raises(PlatformError) as error:
        Broker(tmp_path / "broker.sock").token("a/b", "read")
    assert error.value.status == expected


def test_nothing_goes_on_without_the_broker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A key in the environment does not help."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-real")
    broker = Broker(tmp_path / "missing.sock")
    with pytest.raises(PlatformError, match="broker does not answer") as error:
        broker.token("a/b", "read")
    assert error.value.status == 0  # the service tries again
    import anthropic

    with pytest.raises(anthropic.APIConnectionError):
        broker.claude().with_options(max_retries=0).messages.batches.retrieve("msgbatch_1")


def test_claude_is_only_reached_through_the_broker(fake: Fake, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Also the address of results, which Claude gives in an answer. @relation(REV-037, scope=function)"""
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-real")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://evil.example.com")
    line = json.dumps({"custom_id": "review", "result": {"type": "expired"}}).encode() + b"\n"
    prefix = "/claude/v1/messages/batches/msgbatch_1"
    fake.answers = {prefix: (200, json.dumps(BATCH).encode()), f"{prefix}/results": (200, line)}
    provider = service.new_provider(Broker(tmp_path / "broker.sock"))("claude-sonnet-5-6", "medium", lambda _usage: None)
    results = list(provider._client.messages.batches.results("msgbatch_1"))  # type: ignore[attr-defined]
    assert results[0].result.type == "expired"
    assert [call[1] for call in fake.calls] == [prefix, f"{prefix}/results"]
    assert all("Authorization: Bearer broker\n" in call[3] and "sk-real" not in call[3] for call in fake.calls)


def test_service_has_no_keys() -> None:
    services = yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))["services"]
    with_keys = {name for name, one in services.items() for mount in one["volumes"]
                 if "github-app" in str(mount) or "anthropic" in str(mount) or "./secrets:" in str(mount)}
    assert with_keys == {"broker"}
    assert "broker:/run/broker:ro" in services["service"]["volumes"]
    assert "control:/control:ro" in services["broker"]["volumes"]
    assert "ports" not in services["broker"]
    assert [name for name, one in services.items() if "broker" in one.get("networks", [])] == ["broker"]


def test_checkers_have_no_network_and_no_keys() -> None:
    """@relation(REV-108, scope=function)"""
    checkers = yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))["services"]["checkers"]
    assert checkers["network_mode"] == "none"
    assert "environment" not in checkers and "env_file" not in checkers
    assert checkers["volumes"] == ["socket:/run/clawdigger", "lists:/lists:ro"]
    assert checkers["entrypoint"][0] == "clawdigger-sandbox"


def test_purposes_are_those_of_the_broker() -> None:
    client = (ROOT / "internal" / "github" / "client.go").read_text(encoding="utf-8")
    purposes = dict(re.findall(r'^\t(\w+)\s+= "([a-z-]+)"', client[client.index("What a token is for"):client.index("// REST does not know")], re.MULTILINE))
    names = {value for name, value in vars(github).items() if name.isupper() and isinstance(value, str)
             and name.split("_")[0] in ("READING", "COMMENTING", "CLOSING", "WRITING", "REACTING", "CHECKING", "ADVISING")}
    assert names == set(purposes.values()) == {*RIGHTS, "advise"}
    broker = (ROOT / "internal" / "broker" / "broker.go").read_text(encoding="utf-8")
    table = broker[broker.index("var purposes"):broker.index("// What is still possible")]
    assert all(f"github.{name}:" in table for name, value in purposes.items() if value != "advise")


@pytest.mark.parametrize("missing", ["app_id", "private_key_file"])
def test_settings_still_name_the_app(tmp_path: Path, capsys: pytest.CaptureFixture[str], missing: str) -> None:
    given = {"app_id": "1", "private_key_file": "/k"}
    del given[missing]
    text = ", ".join(f"{name}: {value}" for name, value in given.items())
    (tmp_path / "x.yml").write_text(f"github: {{{text}}}\nrepositories: [a/b]\ncheckers: /s\n")
    assert cli.main(["serve", "--config", str(tmp_path / "x.yml")]) == 2
    assert f"missing: {missing}" in capsys.readouterr().err


def test_release_publishes_all_images() -> None:
    """@relation(DEL-004, scope=function)"""
    services = yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))["services"]
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8"))["jobs"]
    parts = {"" if part == "service" else f"-{part}" for part in jobs["push-image"]["strategy"]["matrix"]["part"]}
    prefix = "ghcr.io/the78mole/clawdiggertunnelvision"
    assert {one["image"].partition(":")[0].removeprefix(prefix) for one in services.values()} == parts
    assert jobs["publish-image"]["strategy"]["matrix"]["part"] == jobs["push-image"]["strategy"]["matrix"]["part"]
    assert {"test", "go", "image"} <= set(jobs["release"]["needs"])
