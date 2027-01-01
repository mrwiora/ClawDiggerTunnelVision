"""Hard and soft limits. Every answer of the invented model costs 0.20 $, and the estimate of a small review is 0.70 $.

@relation(REV-902, scope=file)
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_review import decision, finding
from test_service import CONFIG, NONE, World
from test_whole import Whole

from clawdigger import limits
from clawdigger.limits import Decision, Window, decide, next_request
from clawdigger.provider import AnthropicProvider, BatchProvider, Conversation, Usage
from clawdigger.service import KeepingProvider, LimitReached
from clawdigger.settings import Limits, SettingsError, installation

HOUR = 3600
FOUND = [{"findings": [finding()]}, NONE, NONE, {"decisions": [decision(1, "keep")]}]


def limited(folder: Path, hard: str, five_hours: float = 0.75) -> World:
    return World(folder, f"limits: {{five_hours: {five_hours}, hard: [{hard}]}}\n")


def spent(world: World) -> float:
    return round(sum(dollars for _at, dollars in world.store.spent()), 2)


def notes(world: World) -> str:
    return "\n".join(row["text"] for row in world.store._db.execute("SELECT text FROM notes ORDER BY id"))


def test_settings() -> None:
    text = CONFIG.format(data="/d")
    assert installation(text).limits == Limits()
    assert installation(text).limits.hard == ()
    found = installation(f"{text}limits: {{five_hours: 2.5, week: 9, month: 30, hard: [month, week, month]}}\n").limits
    assert (found.five_hours, found.week, found.month, found.hard) == (2.5, 9, 30, ("month", "week"))
    assert [window.hard for window in limits.windows(found, [], 1_800_000_000)] == [False, True, True]
    for wrong in ("[day]", "month", "true", "[month"):
        with pytest.raises(SettingsError):
            installation(f"{text}limits: {{hard: {wrong}}}\n")
    for unknown in ("hart: [month]", "hard: [day]", "hard: [month, mnth]", "moth: 5"):
        with pytest.raises(SettingsError, match="line 7: unknown entry for the limits: limits"):
            installation(f"{text}colour: red\nlimits: {{{unknown}}}\n")
    assert [entry.name for entry in installation(f"{text}colour: red\n").unknown] == ["colour"]


def test_force_only_exceeds_soft_limits() -> None:
    soft, hard = Window("week", 10, 9, 500), Window("month", 20, 19, 900, hard=True)
    assert decide([soft], 2, force=True).start
    assert decide([soft, hard], 2, force=True) == limits.Decision(False, 900, "1.00 $ are left (month), the estimate is 2.00 $", True)
    assert not decide([soft], 2).hard
    refused = decide([hard], 21, force=True)
    assert (refused.start, refused.ready_at, refused.hard) == (False, None, True)
    assert decide([soft, hard], 0.5, force=True).start


def test_next_request() -> None:
    soft, hard = Window("week", 10, 10, 500), Window("month", 20, 19, 900, hard=True)
    assert next_request([soft, hard], 1.0).start
    assert next_request([soft, hard], 1.01).ready_at == 900
    assert next_request([hard], 21).ready_at is None  # never


def test_running_review_stops_and_goes_on(tmp_path: Path) -> None:
    world = limited(tmp_path, "five_hours")
    world.push(1, {"b.py": "a = 1\n"})
    world.answers = list(FOUND)
    world.round()
    job = world.store.jobs()[0]
    assert (job.state, spent(world), len(world.answers)) == ("waiting", 0.6, 1)
    assert "hard limit of 0.75 $ (5 hours)" in job.reason
    world.round(minutes=60)  # nothing happens before the window ends
    assert (spent(world), len(world.answers)) == (0.6, 1)
    world.round(minutes=5 * 60)
    assert (world.states(), spent(world), world.answers) == ([(1, "done")], 0.8, [])
    assert world.store.review(1)["dollars"] == pytest.approx(0.8)  # type: ignore[index]


def test_soft_limit_lets_it_finish(tmp_path: Path) -> None:
    world = limited(tmp_path, "week")
    world.push(1, {"b.py": "a = 1\n"})
    world.answers = list(FOUND)
    world.round()
    assert (world.states(), spent(world)) == ([(1, "done")], 0.8)


@pytest.mark.parametrize(("hard", "state", "dollars"), [("five_hours", "waiting", 0.6), ("", "done", 1.2)])
def test_force(tmp_path: Path, hard: str, state: str, dollars: float) -> None:
    world = limited(tmp_path, hard, five_hours=1)
    world.push(1, {"b.py": "a = 1\n"})
    world.answers = [NONE] * 6
    world.round()
    assert world.states() == [(1, "done")]
    world.push(2, {"c.py": "a = 1\n"})
    world.service.request("a/b", 2, force=True)
    world.round(minutes=0)
    assert (world.states()[-1], spent(world)) == ((2, state), dollars)


def test_note_names_no_command_that_does_not_help(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for hard, helps in (("five_hours", False), ("", True)):
        (tmp_path / (hard or "soft")).mkdir()
        world = limited(tmp_path / (hard or "soft"), hard, five_hours=0.5)
        monkeypatch.setattr(world.service._repositories, "publishes", lambda _repository: True)
        monkeypatch.setattr(world.github, "own_name", lambda: "digger[bot]", raising=False)
        world.push(1, {"b.py": "a = 1\n"})
        world.service._poll("a/b", world.github.open_pulls("a/b"))
        world.now += 360
        world.service.work()
        assert world.states() == [(1, "refused")]
        assert "above the whole limit" in notes(world)
        assert ("review force" in notes(world)) is helps


def test_limit_that_is_too_low_is_not_spent_for_ever(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A search needs more than a whole window, so its answer never comes."""
    world = limited(tmp_path, "five_hours")
    world.push(1, {"b.py": "a = 1\n"})
    asked: list[int] = []

    def provider(model: str, _effort: str, on_usage: Any, *_more: Any) -> Any:
        found: Any = type("Provider", (), {})()
        found.model = model

        def ask(*_args: Any) -> None:
            while True:
                found.before_request(0.2)
                asked.append(1)
                on_usage(Usage(input=100_000, calls=1))

        found.ask = ask
        return found

    monkeypatch.setattr(world.service, "_provider", provider)
    for _ in range(8):
        world.round(minutes=5 * 60 + 1)
    assert (world.states(), len(asked)) == ([(1, "refused")], 3)  # one window is enough to know
    assert "too low for this review" in world.store.jobs()[0].reason


def test_others_that_use_up_the_limit_do_not_end_a_review(tmp_path: Path) -> None:
    world = limited(tmp_path, "five_hours", five_hours=1)
    world.push(1, {"b.py": "a = 1\n"})
    world.push(2, {"c.py": "a = 1\n"})
    world.answers = [NONE] * 9
    world.service.poll()
    world.service.request("a/b", 2, force=True)
    other = world.store.jobs()[1]
    for _ in range(6):  # in every window, something else is faster
        world.store.spend(other, "claude-sonnet-5-6", Usage(input=450_000, calls=1), world.now)
        world.round(minutes=1)
        world.now += 5 * HOUR
    assert "refused" not in dict(world.states()).values()
    world.round(minutes=5 * 60 + 1)
    world.round(minutes=5 * 60 + 1)
    assert dict(world.states()) == {1: "done", 2: "done"}


def test_review_is_complete_without_a_guide(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = limited(tmp_path, "five_hours")
    world.push(1, {"b.py": "a = 1\n"})
    world.answers = [NONE] * 3
    world.round()
    job = world.store.jobs()[0]
    assert (job.state, spent(world)) == ("done", 0.6)
    folder = world.service._fetch(job)
    data = {"base": job.target, "usage": {"calls": 3}, "model": job.model}
    world.store.add_post(job.id, world.now)
    assert world.service._guide(job, "x", folder, data, world.settings.review) is None
    assert spent(world) == 0.6


@pytest.mark.parametrize("keeps", [True, False])
def test_turns_that_are_kept_are_not_lost(tmp_path: Path, keeps: bool) -> None:
    world = limited(tmp_path, "five_hours")
    world.push(1, {"b.py": "a = 1\n"})
    world.service.poll()
    job = world.store.jobs()[0]
    inner: Any = BatchProvider.__new__(BatchProvider) if keeps else SimpleNamespace()
    inner.model = "claude-sonnet-5-6"

    def ask(*_args: Any) -> None:
        world.store.spend(job, inner.model, Usage(input=100_000, calls=1), world.now)
        raise LimitReached(Decision(False, world.now, "full", True), 0.3)

    inner.ask = ask
    with pytest.raises(LimitReached) as error:
        KeepingProvider(inner, world.store, job).ask("", "", "", [], {})
    assert error.value.lost == pytest.approx(0 if keeps else 0.2)


class Batches:
    """An invented API whose only batch has expired."""

    def __init__(self) -> None:
        self.messages = SimpleNamespace(batches=SimpleNamespace(
            retrieve=lambda _id: SimpleNamespace(processing_status="ended"),
            results=lambda _id: [SimpleNamespace(result=SimpleNamespace(type="expired"))]))


def test_batches_cost_half_and_are_checked_again_if_they_go_out_directly() -> None:
    kept: list[str | None] = []
    memory: Any = SimpleNamespace(load=lambda: None, save=kept.append, cancelled=lambda _batch: None)
    talk = Conversation({"messages": "x" * 300_000})
    direct = AnthropicProvider("claude-sonnet-5-6", client=object())._at_most(talk)
    hurried = BatchProvider("claude-sonnet-5-6", "medium", memory, True, client=object())._at_most(talk)
    provider = BatchProvider("claude-sonnet-5-6", "medium", memory, False, client=Batches())
    assert (round(direct, 2), round(hurried, 2)) == (0.57, 0.72)  # a cache for an hour costs more to write
    assert provider._at_most(talk) == pytest.approx(hurried / 2)
    talk.batch = "msgbatch_1"
    assert provider._at_most(talk) == 0
    asked: list[float] = []

    def stop(dollars: float) -> None:
        asked.append(dollars)
        raise InterruptedError

    provider.before_request = stop
    with pytest.raises(InterruptedError):
        provider._send(talk)
    assert asked == [hurried]
    assert talk.batch == "" and len(kept) == 1  # the next attempt does not look for the batch again


def test_part_of_a_repository_that_never_fits_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Whole(tmp_path, "limits: {five_hours: 90, hard: [five_hours]}\n")
    world.order("standard")
    world.order(f"start {world.job().id} batch")

    def never(job: Any, dollars: float) -> None:
        raise LimitReached(Decision(False, None, "no room", True), dollars)

    monkeypatch.setattr(world.service, "_check_hard_limits", never)
    monkeypatch.setattr(world.service, "_has_next_step", lambda *_args: True)
    rounds = 0
    while world.service.work():
        rounds += 1
        assert rounds < 50
    assert world.store.open_whole("a/b") is None
