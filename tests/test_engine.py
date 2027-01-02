"""The review in a container of its own. Here an invented coordinator drives the real program; ``tests/engine.sh`` does
the same in the container.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from test_go_settings import REPOSITORIES, SMALL
from test_review import (  # noqa: F401 (repo is a fixture)
    change,
    commit,
    decision,
    finding,
    git,
    repo,
)

from clawdigger import analysers
from clawdigger.engine import plan
from clawdigger.review import tools
from clawdigger.settings import (
    ReviewSettings,
    SettingsError,
    for_repository,
    installation,
    stored_settings,
)
from clawdigger.snapshot import Snapshot

NONE: dict[str, Any] = {"findings": [], "decisions": [], "earlier": []}


def pack(repo: Path, *commits: str) -> bytes:  # noqa: F811
    """Only these commits with their files, and of their history nothing but the commits."""
    names = [name for name in commits if name]
    parts = [git(repo, "rev-list", *names), git(repo, "rev-list", "--objects", "--no-object-names", "--no-walk", *names)]
    return subprocess.run(["git", "-C", str(repo), "pack-objects", "-q", "--stdout"], input="\n".join(parts).encode(),
                          capture_output=True, check=True).stdout


def said(data: Any, stop: str = "end_turn") -> dict[str, Any]:
    content = [{"type": "text", "text": json.dumps(data)}] if stop == "end_turn" else data
    return {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": content, "stop_reason": stop,
            "usage": {"input_tokens": 1000, "output_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}}


class Coordinator:
    """Answers the engine. ``messages`` are the answers of the model, ``None`` ends the connection."""

    def __init__(self, messages: list[Any], rows: dict[str, list[Any]] | None = None) -> None:
        self.messages, self.rows = messages, rows or {}
        self.asked: list[dict[str, Any]] = []
        self.steps: list[int] = []

    def answer(self, line: dict[str, Any]) -> dict[str, Any] | None:
        if line["ask"] == "plan":
            return {"answer": {"texts": {}}}
        if line["ask"] == "message":
            message = self.messages.pop(0)
            return message if message is None or "error" in message else {"answer": {"message": message, "batched": False}}
        if line["ask"] == "check":
            name = analysers.ANALYSERS[line["job"]["number"]].name
            return {"answer": {"rows": self.rows[name]} if name in self.rows else {"missing": True}}
        return {"error": "no list: down"}

    def run(self, job: dict[str, Any], data: bytes) -> dict[str, Any]:
        """Gives the last line of the engine."""
        with _connect() as (source, target, ended):
            target.write(json.dumps(job | {"pack": len(data)}).encode() + b"\n" + data)
            target.flush()
            for text in source:
                line = json.loads(text)
                if "tell" in line:
                    self.steps.append(line["progress"]["done"])
                elif "ask" in line:
                    self.asked.append(line)
                    if (answer := self.answer(line)) is None:
                        break
                    target.write(json.dumps(answer).encode() + b"\n")
                    target.flush()
                else:
                    assert source.read() == b""  # nothing comes after the last line
                    return line
            ended()
            return {"ended": True}


@contextmanager
def _connect() -> Iterator[tuple[Any, Any, Any]]:
    """To the program, or with ``CLAWDIGGER_ENGINE`` to the socket of its container."""
    if path := os.environ.get("CLAWDIGGER_ENGINE"):
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(60)
            connection.connect(path)
            yield connection.makefile("rb"), connection.makefile("wb"), lambda: connection.shutdown(socket.SHUT_RDWR)
        return
    with subprocess.Popen([sys.executable, "-I", "-m", "clawdigger.engine"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def ended() -> None:
            assert process.stdin
            process.stdin.close()
            assert process.wait(20) == 1
        yield process.stdout, process.stdin, ended


def job(base: str, head: str, settings: ReviewSettings | None = None, **more: Any) -> dict[str, Any]:
    return {"base": base, "head": head, "since": "", "settings": json.loads(json.dumps(asdict(settings or ReviewSettings(clean_code=False)))),
            "earlier": [], "unread": [], "look_again": True, "description": "D", "marker": "m" * 16, "guide": "", "only_guide": False, "cache_hour": False, "whole": ""} | more


def test_review_through_the_connection(repo: Path) -> None:  # noqa: F811
    """@relation(REV-903, scope=function)"""
    shown = change(repo, {"b.py": "a = 1\nimport os\n"})
    call = {"type": "tool_use", "id": "t1", "name": next(one.name for one in tools(shown) if "path" in one.schema["required"]), "input": {"path": "a.py", "first_line": 1, "last_line": 9}}
    world = Coordinator([said([call], "tool_use"), said({**NONE, "findings": [finding(title="ä <b>")]}), said(NONE),
                         said({**NONE, "decisions": [decision(1, "keep")]})],
                        {"ruff": [["b.py", 2, "F401", "`os` imported but unused"]]})
    done = world.run(job(shown.base, shown.head), pack(repo, shown.base, shown.head))["result"]
    assert [(f["title"], f["severity"]) for f in done["review"]["findings"]] == [("ä <b>", "high")]
    assert (done["review"]["verdict"], done["lines"], done["findings"]) == ("open", 2, 1)
    assert done["review"]["usage"]["calls"] == 4
    assert "ä <b>" in done["text"]
    first, second = [one["request"] for one in world.asked if one["ask"] == "message"][:2]
    assert "F401" in first["messages"][0]["content"][0]["text"]
    assert "import os" in second["messages"][2]["content"][0]["content"]  # the tool has read the file here
    assert second["messages"][1]["content"] == [call]  # as it came
    (look,) = (one for one in world.asked if one["ask"] == "plan")
    assert (look["lines"], look["unread"], look["skip"], look["same"], look["free"]) == (2, [], "", False, False)
    assert world.steps == [0, 1, 2, 3, 4]


def test_connection_ends(repo: Path) -> None:  # noqa: F811
    """For example because a hard limit is reached. @relation(REV-902, scope=function)"""
    shown = change(repo, {"b.py": "a = 1\n"})
    data = pack(repo, shown.base, shown.head)
    assert Coordinator([None]).run(job(shown.base, shown.head), data) == {"ended": True}
    failed = Coordinator([{"error": "overloaded"}]).run(job(shown.base, shown.head), data)
    assert failed == {"failed": "ProviderError: overloaded"}
    assert "SnapshotError" in Coordinator([]).run(job(shown.base, shown.head), data[:-30] + b"x" * 30)["failed"]
    assert "SnapshotError" in Coordinator([]).run(job(shown.base, "f" * 40), data)["failed"]


def test_push_after_the_target_branch_was_merged(repo: Path) -> None:  # noqa: F811
    """The state in between is put together from commits without the rest of their history."""
    main = git(repo, "branch", "--show-current")
    git(repo, "checkout", "-qb", "work")
    since = commit(repo, {"b.py": "a = 1\n"})
    git(repo, "checkout", "-q", main)
    commit(repo, {"old.py": "never = 'sent'\n"})
    base = commit(repo, {"old.py": "", "main.py": "m = 1\n"})
    git(repo, "checkout", "-q", "work")
    git(repo, "merge", "-q", main)
    head = commit(repo, {"b.py": "a = 1\nc = 3\n"})
    joint = git(repo, "merge-base", since, base)
    data = pack(repo, base, head, since, joint)
    world = Coordinator([said(NONE), said(NONE)])
    done = world.run(job(base, head, since=since), data)["result"]
    assert (done["lines"], done["review"]["since"]) == (1, since)
    text = json.dumps(world.asked)
    assert "c = 3" in text and "never = 'sent'" not in text


@pytest.mark.parametrize(("files", "skip"), [
    ({"x.lock": "1\n"}, "only generated or ignored files and data"),
    ({"x.csv": "1\n"}, "only generated or ignored files and data"),
])
def test_nothing_to_review_costs_nothing(repo: Path, files: dict[str, str], skip: str) -> None:  # noqa: F811
    shown = change(repo, files)
    world = Coordinator([])
    assert world.run(job(shown.base, shown.head), pack(repo, shown.base, shown.head)) == {"result": {"skip": skip}}
    assert [one["ask"] for one in world.asked] == ["plan"]
    assert world.asked[0]["unread"] == (["x.lock"] if "x.lock" in files else [])


def test_names_that_are_no_text(repo: Path) -> None:  # noqa: F811
    """A file that was left out stays left out, whatever its name is."""
    base = git(repo, "rev-parse", "HEAD")
    name = b"\xff.lock".decode("utf-8", "surrogateescape")
    (repo / name).write_text("1\n")
    since = commit(repo, {"b.py": "a = 1\n"})
    world = Coordinator([said(NONE)] * 2)
    world.run(job(base, since), pack(repo, base, since))
    assert world.asked[0]["unread"] == ["\\xff.lock"]
    head = commit(repo, {"b.py": "a = 2\n"})
    world = Coordinator([said(NONE)] * 2)
    settings = ReviewSettings(clean_code=False, ignore=())  # now it would be read, but only what is new is
    world.run(job(base, head, settings, since=since, unread=["\\xff.lock"]), pack(repo, base, head, since))
    assert world.asked[0]["unread"] == ["\\xff.lock"]


def test_settings_survive_the_connection() -> None:
    """@relation(REV-030, scope=function)"""
    base, count = installation(SMALL), 0
    for text in REPOSITORIES:
        try:
            settings = for_repository(base, text)
        except SettingsError:
            continue
        assert stored_settings(json.loads(json.dumps(asdict(settings)))) == settings
        count += 1
    assert count > 40


def test_plan_of_the_same_commit(repo: Path) -> None:  # noqa: F811
    shown = change(repo, {"b.py": "a = 1\n"})
    again = Snapshot.open(repo, shown.base, shown.head, (), shown.head)
    look = plan(again, ReviewSettings(), [], False, [])
    assert (look.same, look.skip[:38]) == (True, "nothing new since the last review, exc")


def test_new_data_is_not_the_same_commit(repo: Path) -> None:  # noqa: F811
    """Only packages are compared, but the earlier review does not count for the commit as it is."""
    first = change(repo, {"Cargo.lock": "version = 4\n", "b.csv": "1\n"})
    head = commit(repo, {"Cargo.lock": "version = 4\n\n", "b.csv": "2\n"})
    settings = ReviewSettings()
    look = plan(Snapshot.open(repo, first.base, head, settings.ignore, first.head), settings, [], False, [])
    assert (look.free, look.skip, look.same) == (True, "", False)


HAIKU = "claude-haiku-5-5"
DESCRIBED = {"summary": "It adds.", "parts": [{"title": "New", "text": "Look.", "files": ["b.py", "gone.py"]}]}


def test_guide_comes_with_the_review(repo: Path) -> None:  # noqa: F811
    """@relation(REV-006, REV-903, scope=function)"""
    shown = change(repo, {"b.py": "a = 1\n"})
    world = Coordinator([said(NONE), said(NONE), said(DESCRIBED)])
    done = world.run(job(shown.base, shown.head, guide=HAIKU), pack(repo, shown.base, shown.head))["result"]
    asked = [one for one in world.asked if one["ask"] == "message"]
    assert [one.get("guide", False) for one in asked] == [False, False, True]
    assert (asked[2]["request"]["model"], asked[2]["request"]["tools"]) == (HAIKU, [])
    assert "+a = 1" in asked[2]["request"]["messages"][0]["content"][0]["text"]
    assert (done["guide"]["summary"], done["guide"]["parts"][0]["files"], done["guide"]["model"]) == ("It adds.", ["b.py"], HAIKU)
    assert done["review"]["usage"]["calls"] == 2  # the guide counts for itself


@pytest.mark.parametrize("answer", [{"error": "a limit"}, said(NONE), said([1]), said(DESCRIBED, "max_tokens")])
def test_review_is_complete_without_a_guide(repo: Path, answer: dict[str, Any]) -> None:  # noqa: F811
    shown = change(repo, {"b.py": "a = 1\n"})
    done = Coordinator([said(NONE), said(NONE), answer]).run(job(shown.base, shown.head, guide=HAIKU), pack(repo, shown.base, shown.head))["result"]
    assert done["guide"] is None and done["review"]["verdict"] == "clear"


def test_only_a_guide(repo: Path) -> None:  # noqa: F811
    shown = change(repo, {"b.py": "a = 1\n"})
    world = Coordinator([said(DESCRIBED)])
    done = world.run(job(shown.base, shown.head, guide=HAIKU, only_guide=True), pack(repo, shown.base, shown.head))["result"]
    assert list(done) == ["guide"] and done["guide"]["summary"] == "It adds."
    assert [one["ask"] for one in world.asked] == ["message"]


def test_steps_of_a_whole_repository(repo: Path) -> None:  # noqa: F811
    """@relation(REV-052, REV-120, scope=function)"""
    settings = ReviewSettings(clean_code=False)
    (repo / b"\xff.py".decode("utf-8", "surrogateescape")).write_text("x = 1\n")
    head = commit(repo, {"b.py": "a = 1\n" * 1990, "c.py": "import os\n" * 20, "x.lock": "1\n", "old.svg": "<svg/>\n",
                         "large.txt": "x" * 500_000 + "\n"})
    data = pack(repo, head)
    world = Coordinator([])
    split = world.run(job("", head, settings, whole="split"), data)["result"]
    assert world.asked == [] and split["left_out"] == ["large.txt"]
    files = [name for part in split["parts"] for name in part["files"]]
    assert "\\xff.py" in files and "b.py" in files and not {"x.lock", "old.svg", "large.txt"} & set(files)
    assert len(split["parts"]) == 2 and sum(part["lines"] for part in split["parts"]) > 2000

    results = []
    for part, answers in zip(split["parts"], ([said({**NONE, "findings": [finding(path="b.py")]}), said(NONE), said({**NONE, "decisions": [decision(1, "keep")]})],
                                              [said(NONE), said(NONE)]), strict=True):
        world = Coordinator(list(answers))
        done = world.run(job("", head, settings, whole="part", files=part["files"]), data)["result"]
        assert done["lines"] == part["lines"] and [one["ask"] for one in world.asked].count("plan") == 1
        assert done["review"]["base"] == "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        results.append(done["review"])

    world = Coordinator([])
    about = {"parts": {"done": 2, "total": 3}, "left_out": ["large.txt"], "ended": "stopped"}
    whole = world.run(job("", head, settings, whole="combine", done=results, about=about), data)["result"]
    assert (whole["findings"], whole["lines"]) == (1, sum(part["lines"] for part in split["parts"]))
    assert {name: whole["review"][name] for name in about} == about
    assert whole["review"]["usage"]["calls"] == 5 and all(one["ask"] != "message" for one in world.asked)
    assert "SnapshotError" in world.run(job("", head, settings, whole="part", files=["gone.py"]), data)["failed"]


def test_no_guide_for_files_that_nobody_reads(repo: Path) -> None:  # noqa: F811
    shown = change(repo, {"x.lock": "1\n"})
    world = Coordinator([])
    done = world.run(job(shown.base, shown.head, guide=HAIKU, only_guide=True), pack(repo, shown.base, shown.head))["result"]
    assert done == {"guide": None} and world.asked == []
