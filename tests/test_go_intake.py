"""Approvals and fixed texts in Go have to be those of the Python service.

After a change: ``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_intake.py``.

@relation(REV-011, REV-047, REV-129, scope=file)
"""

from __future__ import annotations

import random
from dataclasses import asdict
from typing import Any

from test_go_github import INTERNAL, check

from clawdigger import approval, texts
from clawdigger.platform import Conversation, Pull
from clawdigger.settings import NOT_APPROVED, ReviewSettings

OPEN, CLOSED = Conversation("T1", False, ""), Conversation("T2", True, "mole")


class Answers:
    """An invented platform, which keeps what it was asked."""

    def __init__(self, case: dict[str, Any]) -> None:
        self.case, self.asked = case, []

    def own_name(self) -> str:
        return "digger[bot]"

    def conversations(self, *_given: Any) -> dict[int, Conversation]:
        self.asked.append("conversations")
        return {number: OPEN if state == "open" else CLOSED for number, state in enumerate(self.case["talks"])}

    def merge_base(self, *_given: Any) -> str:
        self.asked.append("merge_base")
        return str(self.case["merge_base"])

    def changed_files(self, *_given: Any) -> list[str]:
        self.asked.append("changed_files")
        return list(self.case["files"])

    def ci(self, *_given: Any) -> dict[str, str]:
        self.asked.append("ci")
        return dict(self.case["checks"])


def decisions() -> list[dict[str, Any]]:
    pick = random.Random(11)  # noqa: S311 (always the same cases)

    def mostly(usual: Any, *others: Any) -> Any:
        return usual if pick.random() < 0.8 else pick.choice(others)

    found = []
    for _ in range(300):
        review = mostly({}, None)
        if review is not None:
            review = {"base": mostly("b1", ""), "state": mostly("done", "waiting", "failed"), "verdict": mostly("ok", ""),
                      "pending": mostly(0, 1), "unread": mostly([], ["go.sum", "x"]), "busy": mostly(False, True)}
        case = {"review": review, "talks": mostly(["closed"], [], ["closed", "open"]), "merge_base": mostly("b1", "b2"),
                "files": mostly(["a.py"], ["a.py", "db/Migrations/1.py"], [".GitHub/x"], []), "only_people": mostly(False, True),
                "fork": mostly(False, True), "draft": mostly(False, True), "author": mostly("mole", "digger[bot]"),
                "checks": mostly({"Tests": "passed", "Zip": "skipped"}, {}, {"Zip": "skipped"}, {"A": "passed", "B": "running"},
                                 {"A": "running", "B": "failed", "C": "passed"})}
        pull = Pull(3, "h1", "x", "main", "T", "", case["draft"], True, case["author"], 7, case["fork"])
        answers = Answers(case)
        settings = ReviewSettings(approve=True, only_people_approve=case["only_people"])
        decided = approval.decide(answers, "a/b", pull, review, settings)  # type: ignore[arg-type]
        found.append(case | {"decision": asdict(decided), "asked": answers.asked})
    return found


PATTERNS = (*NOT_APPROVED, "*.md", "docs/", "docs/*", "**", "a?c", "[ab]*", "[!a]b", "[^a]b", "[]a]x", "[z-a]", "[[:digit:]]", "a\\*b", "\\", "[", "[]", "[!]", "a[/]b",
            "**/x/**/y", "a**b", "x.y+z(1)|{2}$^", "[a-c]?[\\]]", "ÄÖ/*", "[&&x]", "*/", "a b/ c", "[a\\-z]", "**/", "/")
PATHS = ("", "a.md", "A.MD", "docs", "docs/a", "Docs/a/b.md", "x/docs/a", ".github/workflows/x.yml", ".clawdigger.yml", ".clawdigger/rules/a.md", "a/.clawdigger.yml",
         "db/migrations/1", "q.SQL", "a/b.tf", "abc", "a/c", "ab", "bb", "]x", "a*b", "\\", "[", "a/b", "x/y", "q/x/1/2/y", "x.y+z(1)|{2}$^", "xXyYz", "äö/1", "a\nb.md", "&x",
         "a b/ c", "b]", "a-", "1")


def patterns() -> list[dict[str, Any]]:
    pick = random.Random(5)  # noqa: S311
    signs = ["*", "**", "**/", "?", "[", "]", "!", "^", "-", "\\", "a", "b", "B", "/", ".", "x", "+", "(", "|", "ü", "\n"]
    made = ["".join(pick.choices(signs, k=pick.randint(1, 7))) for _ in range(150)]
    return [{"pattern": pattern, "covers": [number for number, path in enumerate(PATHS) if approval.matches(path, [pattern])]} for pattern in (*PATTERNS, *made)]


def test_decisions_are_up_to_date() -> None:
    found = decisions()
    check(INTERNAL / "approval" / "testdata" / "decisions.json", found, short=True)
    assert {case["decision"]["state"] for case in found} == {"yes", "no", "wait"}
    assert len({case["decision"]["reason"] for case in found}) == 15  # every reason, and none for an approval


def test_patterns_are_up_to_date() -> None:
    check(INTERNAL / "approval" / "testdata" / "patterns.json", [PATHS, *patterns()], short=True)


def test_texts_are_up_to_date() -> None:
    check(INTERNAL / "texts" / "german.json", texts._GERMAN)
