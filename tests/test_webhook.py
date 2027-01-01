"""Webhooks: when the service looks at GitHub. What the receiver accepts is tested in internal/webhook."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml
from test_review import finding
from test_service import NONE, World, decision

from clawdigger.platform import PlatformError, Pull
from clawdigger.service import WEBHOOKS_TRUSTED
from clawdigger.wake import Wake

DEPLOY = Path(__file__).parent.parent / "deploy"


class Woken(World):
    """Counts how often GitHub is asked."""

    def __init__(self, folder: Path) -> None:
        (folder / "wake").mkdir()
        super().__init__(folder, f"wake: {folder / 'wake'}\n")
        self.mailbox = Wake(folder / "wake")
        self.looks = 0
        ask = self.github.open_pulls

        def open_pulls(repository: str) -> list[Pull]:
            self.looks += 1
            return ask(repository)

        self.github.open_pulls = open_pulls  # type: ignore[method-assign]

    def minutes(self, count: int) -> int:
        """Gives the number of looks in this time."""
        before = self.looks
        for _ in range(count):
            self.now += 60
            self.service.poll()
        return self.looks - before


@pytest.fixture
def woken(tmp_path: Path) -> Woken:
    return Woken(tmp_path)


def test_webhook_starts_a_look_at_once(woken: Woken) -> None:
    """@relation(REV-002, scope=function)"""
    woken.push(1, {"b.py": "a = 1\n"})
    woken.service.wake()
    assert woken.states() == []
    woken.mailbox.name("a/b")
    woken.service.wake()
    assert woken.states() == [(1, "waiting")]
    woken.mailbox.name("a/b")  # the same once more
    woken.service.wake()
    woken.service.wake()
    assert (woken.states(), woken.looks) == ([(1, "waiting")], 2)


def test_notes_for_other_repositories_go_away(woken: Woken) -> None:
    """The receiver writes every name in lower case, and does not know which repositories are active."""
    mailbox = Wake(woken.settings.wake)
    mailbox.name("Other/Repo")
    mailbox.name("A/B")
    mailbox.drop_others(["a/B"])
    assert [note.name for note in woken.settings.wake.iterdir()] == ["a%2Fb"]
    assert mailbox.take("a/B")


def test_service_looks_less_often_only_while_webhooks_arrive(woken: Woken) -> None:
    """@relation(REV-123, scope=function)"""
    assert woken.minutes(20) == 20
    woken.mailbox.name("a/b")
    woken.service.wake()
    assert woken.minutes(1) == 1  # once more, in case the lists of GitHub were too old
    assert woken.minutes(20) == 2
    woken.now += WEBHOOKS_TRUSTED
    assert woken.minutes(20) == 20



def test_what_no_webhook_tells_keeps_the_usual_pace(woken: Woken) -> None:
    """@relation(REV-123, scope=function)"""
    woken.mailbox.name("a/b")
    woken.service.wake()
    woken.minutes(1)
    control = woken.settings.control
    control.mkdir()
    (control / "pause-a%2Fb").touch()
    assert woken.minutes(10) == 10  # the end of a pause
    (control / "pause-a%2Fb").unlink()
    woken.minutes(1)
    assert woken.minutes(9) == 0

    woken.push(1, {"b.py": "a = 1\n"})
    woken.mailbox.name("a/b")
    woken.service.wake()
    woken.now += 600
    job = woken.store.next_job(woken.now)
    assert job is not None
    woken.store.begin(job, "claude-sonnet-5-6", 1.0, None)
    woken.push(1, {"b.py": "a = 2\n"})
    woken.minutes(1)
    assert woken.minutes(5) == 5  # the push during a review


def test_failed_look_is_repeated_soon(woken: Woken) -> None:
    """@relation(REV-123, scope=function)"""
    woken.mailbox.name("a/b")
    woken.service.wake()
    woken.minutes(1)
    ask = woken.github.open_pulls

    def fails(_repository: str) -> list[Pull]:
        raise PlatformError("down", 502)

    woken.github.open_pulls = fails  # type: ignore[method-assign]
    woken.mailbox.name("a/b")
    woken.service.wake()
    woken.github.open_pulls = ask  # type: ignore[method-assign]
    assert woken.minutes(1) == 1


def test_failure_between_two_looks(woken: Woken, monkeypatch: pytest.MonkeyPatch) -> None:
    """Between them only the checks follow. A failure there also brings back the usual pace for one look.

    @relation(REV-123, scope=function)
    """
    woken.mailbox.name("a/b")
    woken.service.wake()
    woken.minutes(1)
    assert woken.minutes(2) == 0

    def fails(_repository: str) -> None:
        raise PlatformError("down", 502)

    with monkeypatch.context() as patch:
        patch.setattr(woken.service, "_show_checks", fails)
        patch.setattr(woken.service._repositories, "publishes", lambda _repository: True)
        assert woken.minutes(1) == 0
    assert woken.minutes(1) == 1


def test_unexpected_failure_after_a_webhook(woken: Woken, monkeypatch: pytest.MonkeyPatch) -> None:
    """@relation(REV-123, scope=function)"""
    woken.mailbox.name("a/b")
    woken.service.wake()
    woken.minutes(1)

    def locked(*_args: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    woken.mailbox.name("a/b")
    with monkeypatch.context() as patch:
        patch.setattr(woken.service, "_poll", locked)
        with pytest.raises(sqlite3.OperationalError):
            woken.service.wake()
    assert woken.minutes(1) == 1


def test_review_after_a_webhook(woken: Woken) -> None:
    """@relation(REV-002, REV-022, scope=function)"""
    woken.push(1, {"b.py": "a = 1\n"})
    woken.mailbox.name("a/b")
    woken.service.wake()
    woken.answers = [{"findings": [finding()]}, NONE, NONE, {"decisions": [decision(1, "keep")]}]
    woken.now += 360
    while woken.service.work():
        pass
    woken.mailbox.name("a/b")  # a late copy
    woken.service.wake()
    assert woken.states() == [(1, "done")]


def test_note_that_stays_does_not_start_looks(woken: Woken, monkeypatch: pytest.MonkeyPatch,
                                              caplog: pytest.LogCaptureFixture) -> None:
    """@relation(REV-123, scope=function)"""
    def refuse(*_args: object, **_more: object) -> None:
        raise PermissionError("read-only")

    woken.mailbox.name("a/b")
    monkeypatch.setattr(Path, "unlink", refuse)
    woken.service.wake()
    woken.service.wake()
    assert woken.looks == 0
    assert caplog.text.count("webhooks have no effect") == 1


def test_compose_gives_the_receiver_only_its_secret() -> None:
    """@relation(REV-019, REV-123, scope=function)"""
    compose = yaml.safe_load((DEPLOY / "compose.yml").read_text(encoding="utf-8"))
    receiver = compose["services"]["webhook"]
    assert receiver["profiles"] == ["webhook"]
    assert receiver["ports"][0].startswith("${CLAWDIGGER_WEBHOOK_ADDRESS:-127.0.0.1}:")
    assert receiver["networks"] == ["webhook"]
    others = [other for name, other in compose["services"].items() if name != "webhook"]
    assert not any("webhook" in other.get("networks", []) for other in others)
    mounts = [mount["source"] if isinstance(mount, dict) else mount for mount in receiver["volumes"]]
    assert mounts == ["wake:/wake", "./secrets/webhook-secret"]
    assert "wake:/wake" in compose["services"]["service"]["volumes"]


def test_template_for_the_proxy_fits_to_the_receiver() -> None:
    """@relation(REV-123, scope=function)"""
    text = (DEPLOY / "nginx-proxy-manager.conf").read_text(encoding="utf-8")
    assert "location = /webhook {" in text
    assert "client_max_body_size 5m;" in text
    assert "\nlocation / {" in text  # only at the beginning of a line Nginx Proxy Manager drops its own
