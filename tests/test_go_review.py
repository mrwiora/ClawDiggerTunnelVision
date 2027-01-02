"""Reviews in Go have to be those of Python: the same questions to the model, and the same made of its answers.

Here the Python engine does whole jobs, and an invented coordinator answers everything that it asks. What both sides have said
is written down, and ``internal/job`` has to come to the same. Long texts are only kept as a hash. After a change:
``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_review.py``.

@relation(REV-004, REV-052, REV-903, scope=file)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
import recipe
import test_go_kicad
import test_go_requirements as documents
from recipe import Recipe, commit, shown, text
from test_go_github import INTERNAL, check

from clawdigger import analysers, engine, guide
from clawdigger import review as reviews
from clawdigger.provider import EFFORTS, PRICES, ProviderError, plain_block
from clawdigger.settings import (
    GENERATED,
    PACKS,
    PRINCIPLES,
    OwnRules,
    ReviewSettings,
    ScopeLimits,
    StatusNames,
)
from clawdigger.snapshot import SnapshotError

RULES = Path(reviews.__file__).parent / "rules"
PROMPTS = {
    "system": reviews._SYSTEM, "common": reviews._COMMON, "packs": reviews._PACKS, "own-rules": reviews._OWN_RULES, "search": reviews._SEARCH,
    "only-search": reviews._ONLY_SEARCH, "and-clean": reviews._AND_CLEAN, "no-clean": reviews._NO_CLEAN, "again": reviews._AGAIN, "new-part": reviews._NEW_PART,
    "whole": reviews._WHOLE, "standing": reviews._STANDING, "requirements": reviews._REQUIREMENTS, "sequence": reviews._SEQUENCE, "clean": reviews._CLEAN,
    "verify": reviews._VERIFY, "guide-system": guide._SYSTEM, "guide": guide._TASK,
    "schema.json": json.dumps(reviews.SCHEMA, indent=1), "guide-schema.json": json.dumps(guide._SCHEMA, indent=1),
}
#: Texts up to this length are kept as they are. Without a limit, a difference is easy to find, see ``write_all``.
LONG = 300


def test_rules_and_prompts_are_the_same() -> None:
    """Both languages have a copy of their own. @relation(REV-004, scope=function)"""
    files = {path.relative_to(RULES): path.read_bytes() for path in RULES.rglob("*.md")}
    copies = INTERNAL / "review" / "rules"
    for name, prompt in PROMPTS.items():
        path = INTERNAL / "review" / "prompts" / (name if "." in name else f"{name}.txt")
        if os.environ.get("CLAWDIGGER_WRITE_CASES"):
            path.parent.mkdir(exist_ok=True)
            path.write_text(prompt, encoding="utf-8")
        assert path.read_text(encoding="utf-8") == prompt
    assert {path.relative_to(copies): path.read_bytes() for path in copies.rglob("*.md")} == files


def test_texts_are_up_to_date() -> None:
    dice, pieces = Dice(3), ("## Summary by Sourcery", "# Summary by Sourcery: x", "### Summary by Sourcerys", "###### Summary by Sourcery ", "####### x", "###### y", "## x", "# x", "#x", " # x", "#", "# ", "text", "", "\u2028# x", "\r", "\x1c")
    texts = ["\n".join(dice.choices(pieces, k=dice.randint(1, 9))) + dice.choice(("", "\n")) for _ in range(250)]
    paths = ["a.py", "a/b.C", ".yml", "..yml", "a/.b.yml", "LICENSE", "a.", "a.b/c", "", "a..md", "a.\u212aicad_sch", "x.İ", "a b.Tx T"]
    check(INTERNAL / "review" / "testdata" / "texts.json", {"descriptions": [[one, reviews.clean_description(one)] for one in texts], "endings": [[path, PurePosixPath(path).suffix.lower()] for path in paths if path != "a."]})


# What was said --------------------------------------------------------------

def plain(value: Any) -> Any:
    """Names of files as Go shows them, and numbers as it writes them."""
    if isinstance(value, dict):
        return {shown(name): plain(one) for name, one in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(one) for one in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return shown(value) if isinstance(value, str) else value


def kept(value: Any) -> str:
    whole = json.dumps(plain(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return whole if LONG == 0 or len(whole) <= LONG else f"{len(whole)} {hashlib.sha256(whole.encode()).hexdigest()}"


TITLES = ["A hole", "ä <b> & `x`", "Twice:12", "line\nbreak \"q\" \\ \t", "\u2028 {0} {marker}", "\x01\x7f🦀"]
REMARKS = ["CC-RED-01", "CC-RED-02 KISS", " CC-ORA-02", "CC-BLU-02", "CC-X", ""]
LOCK = '[[package]]\nname = "time"\nversion = "0.1.43"\n'


class Dice(documents.Dice):
    def settings(self) -> ReviewSettings:
        own = [OwnRules(".clawdigger/rules/all.md", (), "- **API-01** Ä {language}?"), OwnRules(".clawdigger/rules/b.md", ("src/**", "*.sdoc"), "- **B-01** ?")]
        return ReviewSettings(
            language=self.choice(("English", "German", "French")), model=self.choice(tuple(PRICES)), effort=self.choice(EFFORTS), clean_code=self.maybe(0.7),
            principles=tuple(PRINCIPLES) if self.maybe(0.5) else tuple(self.sample(list(PRINCIPLES), self.randint(1, 20))),
            ignore=self.choice((GENERATED, (*GENERATED, "src/**"))), rules=tuple(self.sample(list(PACKS), self.choice((0, 1, 3, len(PACKS))))) if self.maybe(0.7) else ("openssf",),
            own_rules=tuple(self.sample(own, self.choice((0, 0, 1, 2)))), need_parent=self.choice((None, None, (), ("A-*",))), check_status=self.maybe(0.4), check_scope=self.maybe(0.4),
            status_names=self.choice((StatusNames(), StatusNames(("draft", "groß"), ("AGREED",), (), ("x",)))), scope_limits=self.choice((ScopeLimits(), ScopeLimits(1, 2, 6, 3, 50))))

    def finding(self, paths: list[str]) -> dict[str, Any]:
        """Most of them can be published."""
        clean = self.maybe(0.3)
        return {"kind": "clean_code" if clean else "defect", "rule": self.choice(REMARKS if clean else ["SEC-01", "COR-01", "", "x"]),
                "severity": self.choice(("critical", "high", "medium", "medium", "low", "none" if clean or self.maybe(0.2) else "low")),
                "path": self.choice(paths) if self.maybe(0.9) else self.choice(("gone.py", "link", "../a.py", "/etc/passwd", "")), "line": self.choice((1, 1, 1, 2, 2, 3, 0, 999)),
                "title": self.choice(TITLES), "text": self.choice((*TITLES, "Text. " * 9)), "analyser": self.choice(("", "", "", "ruff")), "security": self.maybe(0.2)}

    def decision(self, number: int, paths: list[str]) -> dict[str, Any]:
        new = {name: value for name, value in self.finding(paths).items() if name not in ("kind", "rule", "analyser")}
        if self.maybe(0.1):
            del new["security"]  # as before an update
        return {"number": number, "decision": self.choice(("keep", "keep", "keep", "correct", "drop")), "reason": self.choice(TITLES)} | new

    def state(self, number: int, paths: list[str]) -> dict[str, Any]:
        return {"number": number, "state": self.choice(("open", "fixed")), "reason": self.choice(TITLES), "path": self.choice((*paths, "gone.py")), "line": self.choice((1, 2, 999))}

    def call(self, number: int, paths: list[str]) -> dict[str, Any]:
        path, limit = self.choice([*paths, "many.txt", "link", "gone.py", "../a.py", "/etc/passwd", "bin.dat", "", "a\0b"]), self.choice((None, 0, 1, 2, 430, -3, 10**7))
        name, given = self.choice((
            ("list_files", {"directory": self.choice(("", "src", "/src/", "gone", ".."))}), ("read_file", {"path": path, "first_line": limit, "last_line": self.choice((None, None, 0, 1, 5, 445))}),
            ("read_file", {"path": path, "first_line": None, "last_line": None}), ("search", {"pattern": self.choice(("work_[0-9]", "x", "(", "-e", "^line 4", "a\0", "no such text", "")), "path": path}),
            ("search", {"pattern": "relation", "path": ""}), ("read_file", {"path": path}), ("search", {}), ("run", {"command": "id"}), ("list_files", {"directory": "", "more": 1})))
        return {"type": "tool_use", "id": f"toolu_{number}", "name": name, "input": given}


TROUBLE = ("max_tokens", "refusal", "broken", "silent", "schema_enforcement_failed", "error", "pause_turn")


class Coordinator(engine.Channel):
    """Answers the engine, and writes everything down. ``trouble`` is how often the model does not do what it should, and
    ``kinds`` what it does in its place."""

    def __init__(self, job: dict[str, Any], repository: Path, dice: Dice, paths: list[str], trouble: float, kinds: tuple[str, ...]) -> None:
        self._repository, self._job, self._dice, self._paths, self._trouble, self._kinds, self._calls = repository, job, dice, paths, trouble, kinds, 0
        self.said: list[Any] = []
        self.answers: list[Any] = []

    def job(self) -> dict[str, Any]:
        return self._job

    def tell(self, **message: Any) -> None:
        self.said.append(["progress", kept(message["progress"])])

    def ask(self, what: str, **more: Any) -> Any:
        if what == "check":
            names = more["job"]["files"]
            self.said.append(["check", more["job"]["number"], kept(sorted([shown(name), data] for name, data in names.items()))])
        elif what == "message":
            # git can name the place of the repository, which Go keeps for itself.
            request = json.loads(json.dumps(more["request"], default=plain_block).replace(str(self._repository.resolve()), "the repository"))
            self.said.append(["guide" if more.get("guide") else "message", kept(request)])
        else:
            self.said.append([what, kept(more)])
        answer = getattr(self, f"_{what}")(more)
        # Names of files have one character for every byte, as in a recipe.
        self.answers.append({"rows": [[text(row[0]), *row[1:]] for row in answer["rows"]]} if "rows" in answer else answer)
        if "error" in answer and what != "check":
            raise engine.RefusedError(answer["error"])
        return answer if what == "check" else answer["answer"]

    def _plan(self, _asked: Any) -> dict[str, Any]:
        return {"answer": {"texts": {"Fixed in version {0}.": "Corrigé en {0}.", "The license is gone. Without one, nobody may use the code.": "Plus de licence."}}}

    def _list(self, _asked: Any) -> dict[str, Any]:
        return self._dice.choice(({"answer": ""}, {"answer": ""}, {"answer": "2026-12-31"}, {"error": "no list: down"}))

    def _check(self, asked: Any) -> dict[str, Any]:
        dice, analyser = self._dice, analysers.ANALYSERS[asked["job"]["number"]]
        names = list(asked["job"]["files"])
        if dice.maybe(0.2):
            return dice.choice(({"missing": True}, {"error": "exit code 7: ä"}))
        rows = []
        for _ in range(dice.choice((0, 1, 2, 30 if analyser.list_name else 3))):
            name, line = dice.choice(names), dice.randint(1, 9)
            if analyser.list_name:
                version = f"0.{dice.randint(0, 9)}"
                about = {"package": dice.choice(("time", "b")), "version": version, "title": dice.choice(TITLES), "fixed": dice.choice(([], ["1.0"], ["1.0", "2"])),
                         "systems": dice.choice(([], ["windows"])), "aliases": dice.choice(([], ["CVE-1", "CVE-2"])), "unsound": dice.maybe(0.3)}
                rows.append([name, line, *(("", "{}") if dice.maybe(0.05) else (f"R-{dice.randint(1, 20)}", json.dumps(about)))])
            else:
                rows.append([name, line, dice.choice(("X1", "syntax")), dice.choice((*TITLES, "a place (lines 1-9)"))])
        return {"rows": rows}

    def _message(self, asked: Any) -> dict[str, Any]:
        dice, request = self._dice, asked["request"]
        usage = {"input_tokens": dice.randint(0, 9999), "output_tokens": dice.randint(1, 9999), "cache_creation_input_tokens": dice.choice((None, 0, dice.randint(1, 90_000))),
                 "cache_read_input_tokens": dice.choice((None, dice.randint(0, 99_999)))} | dice.choice(({}, {"cache_creation": {"ephemeral_5m_input_tokens": 1, "ephemeral_1h_input_tokens": dice.randint(0, 99)}}))
        content: list[Any] = [{"type": "thinking", "thinking": "Hm\u2028", "signature": "eA=="}] if dice.maybe(0.3) else []
        stop = "end_turn"
        if dice.maybe(self._trouble):
            stop = dice.choice(self._kinds)
        if stop == "error":
            return {"error": "overloaded: ä"}
        can_call = bool(request["tools"]) and request["tool_choice"]["type"] == "auto"
        if can_call and (stop == "tool_use" or stop == "end_turn" and dice.maybe(0.35)):
            stop = "tool_use"
            content += [{"type": "text", "text": "I look."}] if dice.maybe(0.5) else []
            for _ in range(dice.randint(1, 4)):
                self._calls += 1
                content.append(dice.call(self._calls, self._paths))
        elif stop != "silent":
            answer = json.dumps(self._described() if asked.get("guide") else self._reviewed(request), ensure_ascii=dice.maybe(0.5))
            content += [{"type": "text", "text": "first"}] if dice.maybe(0.2) else []
            content.append({"type": "text", "text": answer[:-3] if stop == "broken" else answer})
        stop = {"broken": "end_turn", "silent": "end_turn", "tool_use": "tool_use" if can_call else "end_turn"}.get(stop, stop)
        return {"answer": {"message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": content, "stop_reason": stop, "usage": usage}, "batched": dice.maybe(0.3)}}

    def _described(self) -> dict[str, Any]:
        dice = self._dice
        return {"summary": dice.choice(TITLES), "parts": [{"title": dice.choice(TITLES), "text": "T", "files": dice.sample([shown(path) for path in self._paths] + ["gone.py"], 2)}
                                                          for _ in range(dice.choice((0, 1, 3, 9)))]}

    def _reviewed(self, request: dict[str, Any]) -> dict[str, Any]:
        """Every number gets an answer, apart from a few."""
        dice, (material, task) = self._dice, (block["text"] for block in request["messages"][0]["content"])
        candidates = len(re.findall(r'^  "number": ', task, re.MULTILINE)) if "counter-check" in task else 0
        standing = len(re.findall(r'^  "number": ', material, re.MULTILINE)) if "are they fixed" in task else 0
        searches = "the search" in task or "first search" in task or "second search" in task
        return {"findings": [dice.finding(self._paths) for _ in range(dice.choice((0, 1, 2, 4, 9)))] if searches and "Your task is the counter-check" not in task else [],
                "decisions": [dice.decision(number, self._paths) for number in range(1, candidates + 2) if dice.maybe(0.9)],
                "earlier": [dice.state(number, self._paths) for number in range(1, standing + 1) if dice.maybe(0.9)]}


# Repositories ---------------------------------------------------------------

def project(dice: Dice) -> Recipe:
    """A target branch (0, 1) and a pull request (2, 3, and 4 after a merge), with files of all kinds."""
    made = documents.world(dice)
    workflow = "on: push\njobs: {a: {runs-on: ubuntu-latest, steps: [{run: semgrep scan}]}}\n"
    more: dict[str, tuple[Any, ...]] = {
        "x.lock": ("1\n", "2\n"), "data.csv": ("a,b\n", "a,c\n"), "Cargo.lock": (LOCK, LOCK.replace("43", "44"), LOCK + "\n"), "LICENSE": ("MIT\n", None), "SECURITY.md": ("Mail us.\n", None),
        ".github/workflows/a.yml": (workflow, "on: push\n"), "src/main.ino": ("void setup() {}\n", "void setup() { x(); }\n"), "src/top.vhd": ("entity a is end;\n", "entity b is end;\n"),
        "tool": (b"\x7fELF" + b"\0" * 20, None), "bin.dat": (b"\x00\x01" * 9, b"\x00\x02" * 9), "logo.svg": ("<svg/>\n", "<svg></svg>\n"), "web/a.js": ("debugger;\n", "debugger\n;\n"),
    }
    for place, one in enumerate(made):
        for path, states in more.items():
            if dice.maybe(0.5 if place == 0 else 0.2):
                one["files"] += commit({path: dice.choice(states)})["files"]
    made[0]["files"] += commit({"many.txt": "".join(f"line {n}\n" for n in range(1, 450)), "link": "/etc/passwd"}, modes={"link": "120000"})["files"]
    if dice.maybe(0.3):  # a schematic
        make = test_go_kicad.Dice(dice.randint(0, 10**6))
        path, old, new = make.files()
        made[0]["files"] += commit({path: None if old is None else test_go_kicad.text_of(old)})["files"]
        made[2]["files"] += commit({path: test_go_kicad.text_of(new)})["files"]
    return without_twice(made)


def without_twice(made: Recipe) -> Recipe:
    """A file stands once in a commit, and only one that is there can be deleted."""
    there: list[set[str]] = []
    for one in made:
        now = set(there[one["parents"][0]]) if one["parents"] else set()
        files = {file["path"]: file for file in one["files"]}
        one["files"] = [file for file in files.values() if file["data"] is not None or file["path"] in now]
        there.append((now | set(files)) - {path for path, file in files.items() if file["data"] is None})
    return made


BROAD: Recipe = [
    commit({"a.kicad_sch": test_go_kicad.small(test_go_kicad.R1, test_go_kicad.R2, test_go_kicad.GROUND), "a.py": "import os\n\n\ndef old_name(x):\n    return x\n", "b.py": "old_name(1)\n", "link": "/etc/passwd", "many.txt": "".join(f"line {n}\n" for n in range(1, 450))}, modes={"link": "120000"}),
    commit({"b.py": "old_name(2)\n"}, 0),
    commit({"a.py": "import os\n\n\ndef new_name(x):\n    return x + 1\n", "data.csv": "1\n"}, 0),
    commit({"data.csv": "2\n"}, 2),
    commit({"large.py": ("value = 1\n", 1100)}, 2),
    commit({"large.py": ("value = 1\n", 1900), "c.py": ("c = 1\n", 200), "d.py": ("d = 1\n", 50), "huge.txt": ("x", 400_001),
            "a.kicad_sch": test_go_kicad.small(test_go_kicad.R1.replace("10k", "1M"), test_go_kicad.R2), "b.kicad_pcb": "(kicad_pcb\n(wire", "c.kicad_sch": test_go_kicad.small(test_go_kicad.R1)}, 4),
    commit({"Cargo.lock": LOCK, "b.lock": "1\n"}, 1),
    commit({"long.txt": ("word ", 60_000)}, 1),
    commit({"b.py": "old_name(3)\n"}, 6),
]


def job(names: list[str], settings: ReviewSettings, dice: Dice, base: int | None, head: int, since: int | None = None, **more: Any) -> dict[str, Any]:
    return {"base": "" if base is None else names[base], "head": names[head], "since": "" if since is None else names[since], "settings": json.loads(json.dumps(asdict(settings))), "earlier": [], "unread": [],
            "look_again": True, "description": dice.choice(("T\n\nB", "Adds b.\n\n## Summary by Sourcery\n\nhint\n### x\n\n# Next ä\n", "### Summary by Sourcery: x\n## Summary by Sourcerys\n", "")), "marker": "m" * 16,
            "guide": dice.choice(("", "claude-haiku-5-5")), "only_guide": False, "cache_hour": dice.maybe(0.3), "whole": ""} | more


class Player:
    """Lets the engine do jobs on one repository."""

    def __init__(self, folder: Path, made: Recipe, dice: Dice, monkeypatch: pytest.MonkeyPatch) -> None:
        self.names, self.dice, self.played = recipe.build(folder, made), dice, []
        self.folder, self.recipe, self.settings = folder, made, []
        there = {recipe_path(file["path"]) for one in made for file in one["files"]}
        self.paths = sorted(path for path in there if path.isascii() or path.isprintable())
        monkeypatch.setattr(engine, "_unpack", lambda _channel, _size, target: target.symlink_to(folder))

    def play(self, given: dict[str, Any], folder: Path, trouble: float = 0.0, kinds: tuple[str, ...] = TROUBLE) -> Any:
        """Gives the last message of the engine."""
        channel = Coordinator(json.loads(json.dumps(given | {"pack": 0})), self.folder, self.dice, self.paths, trouble, kinds)
        target = folder / f"work{len(self.played)}"
        try:
            last = {"result": json.loads(json.dumps(engine.work(channel, target)))}
        except (engine.ComparisonError, ProviderError, SnapshotError) as error:
            last = {"failed": re.sub(r"(ProviderError: no readable answer:).*", r"\1", f"{type(error).__name__}: {error}")}
        finally:
            target.unlink(missing_ok=True)
        if given["settings"] not in self.settings:
            self.settings.append(given["settings"])
        # What the coordinator in Go would send. The settings stand only once in the file.
        given = plain(given | {"settings": self.settings.index(given["settings"])})
        self.played.append({"job": {name: value for name, value in given.items() if value is not False and value not in ("", [])}, "answers": channel.answers, "said": channel.said, "last": kept(last)})
        return last


def recipe_path(name: str) -> str:
    return name.encode("latin-1").decode("utf-8", "surrogateescape")


def as_earlier(found: dict[str, Any], dice: Dice, number: int) -> list[dict[str, Any]]:
    """The open findings as the coordinator gives them to the next review, and some of an earlier version."""
    earlier = [one | {"origin": one["origin"] or {"job": number, "number": place, "path": one["path"], "line": one["line"]}} for place, one in enumerate(found["review"]["findings"])]
    for one in earlier:
        if dice.maybe(0.1):
            del one["key"]
    gone = {"kind": "defect", "rule": "license", "severity": "low", "line": 0, "title": "Gone", "text": "Gone", "search": 0, "origin": {"job": 1, "path": "LICENSE", "line": 0}, "path": "LICENSE"}
    return earlier + [gone | {"analyser": name} for name in ("OpenSSF", "RustSec", "StrictDoc") if dice.maybe(0.1)]


def random_jobs(player: Player, folder: Path) -> None:
    """The way of a pull request: the first review, one after every push, and the whole repository at the end."""
    dice = player.dice
    settings, last, before = dice.settings(), None, None
    for number, (base, head) in enumerate(((0, 2), (0, 3), (1, 4), (1, 4))):
        more: dict[str, Any] = {}
        if last:
            more = {"earlier": as_earlier(last, dice, number), "since": before, "unread": ["x.lock"] if dice.maybe(0.5) else [], "look_again": dice.maybe(0.7)}
        found = player.play(job(player.names, settings, dice, base, head, **more), folder, trouble=0.05)
        if "review" in found.get("result", ()):
            last, before = found["result"], head
        if dice.maybe(0.2):
            settings = dice.settings()
    if dice.maybe(0.3):
        player.play(job(player.names, settings, dice, 0, 3, guide="claude-haiku-5-5", only_guide=True), folder, trouble=0.1)
    if dice.maybe(0.5):
        whole(player, settings, folder, 4)


def whole(player: Player, settings: ReviewSettings, folder: Path, head: int) -> None:
    dice, done = player.dice, []
    parts = player.play(job(player.names, settings, dice, None, head, whole="split"), folder)["result"]
    for part in parts["parts"]:
        found = player.play(job(player.names, settings, dice, None, head, whole="part", files=part["files"]), folder)
        if "result" in found:
            done.append(found["result"]["review"])
    if done:
        about = {"parts": {"done": len(done), "total": len(parts["parts"])}, "left_out": parts["left_out"], "ended": "ä"}
        player.play(job(player.names, settings, dice, None, head, whole="combine", done=done, about=about), folder)


def broad(player: Player, folder: Path) -> None:
    """What has to be there in any case."""
    names, dice = player.names, player.dice
    everything, plain_settings = ReviewSettings(rules=tuple(PACKS), language="German"), ReviewSettings(clean_code=False, rules=())
    first = player.play(job(names, ReviewSettings(), dice, 0, 2), folder)["result"]
    player.play(job(names, ReviewSettings(model="claude-opus-5-6", effort="high"), dice, 0, 2), folder)  # deep
    earlier = as_earlier(first, dice, 1)
    for head, again in ((2, False), (2, True), (3, True), (4, True), (5, True)):  # nothing new, only data, one large file, more of it
        player.play(job(names, ReviewSettings(principles=("KISS", "DRY")), dice, 0, head, 2, earlier=earlier, look_again=again), folder)
    player.play(job(names, plain_settings, dice, 0, 3, 2), folder)
    player.play(job(names, everything, dice, 0, 5, cache_hour=True), folder)
    for count in range(6):  # packages only, also after a push
        player.play(job(names, plain_settings, dice, 1, 6, **({"since": 1, "earlier": as_earlier(first, dice, 1)} if count % 2 else {})), folder)
    player.play(job(names, plain_settings, dice, 1, 8, 6), folder)
    player.play(job(names, plain_settings, dice, 1, 7, guide="claude-haiku-5-5"), folder)  # the guide gets only a part
    for kind in TROUBLE:
        for chance in (0.3, 1):
            player.play(job(names, plain_settings, dice, 0, 2, guide="claude-haiku-5-5"), folder, chance, (kind,))
    for chance in (0.5, 1):  # the model never gets enough, until it has to answer
        player.play(job(names, plain_settings, dice, 0, 2), folder, chance, ("tool_use",))
    player.play(job(["f" * 40] * 9, plain_settings, dice, 0, 2), folder)  # no such commit
    player.play(job(names, ReviewSettings(ignore=("**",)), dice, 3, 2, only_guide=True, guide="claude-haiku-5-5"), folder)
    whole(player, everything, folder, 5)
    whole(player, plain_settings, folder, 6)
    player.play(job(names, plain_settings, dice, None, 6, whole="part", files=["gone.py"]), folder)


def record(folder: Path, seeds: range, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    for seed in seeds:
        dice = Dice(seed)
        player = Player(folder / f"r{seed}", BROAD if seed == 0 else project(dice), dice, monkeypatch)
        work = folder / f"w{seed}"
        work.mkdir()
        (broad if seed == 0 else random_jobs)(player, work)
        yield {"seed": seed, "recipe": player.recipe, "names": player.names, "settings": player.settings, "played": player.played}


def test_reviews_are_up_to_date(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = list(record(tmp_path, range(13), monkeypatch))
    said = json.dumps(found)
    for needed in ('"list"', '"guide"', "stopped with refusal", "stopped with max_tokens", "ProviderError: overloaded", "no readable answer", '"missing"', "SnapshotError", "ComparisonError", '"skip'):
        assert needed in said, needed
    check(INTERNAL / "job" / "testdata" / "reviews.json", found, short=True)


def write_all(target: Path, folder: Path, first: int, last: int) -> None:
    """Many more reviews with everything in full, to compare once by hand: CLAWDIGGER_REVIEWS=target go test ./internal/job."""
    global LONG
    LONG = 0
    with pytest.MonkeyPatch.context() as monkeypatch, target.open("w", encoding="utf-8") as out:
        out.write("[\n" + ",\n".join(json.dumps(one) for one in record(folder, range(first, last), monkeypatch)) + "\n]\n")


if __name__ == "__main__":
    write_all(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
