"""The GitHub client and the commands in Go have to do what the Python service does.

This writes down which requests Python sends to an invented GitHub, with which token and content, and what it makes of the
answers. ``internal/github`` and ``internal/command`` have to do the same. After a change:
``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_github.py``.

@relation(REV-009, REV-019, scope=file)
"""

from __future__ import annotations

import json
import os
import random
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from clawdigger import commands
from clawdigger.github import GitHub
from clawdigger.platform import Check, PlatformError, Remark

INTERNAL = Path(__file__).parent.parent / "internal"
R, URL = "Mole/dig.it", "https://git.example.com"
LATER = {"created_at": "2027-01-01T00:00:00Z", "updated_at": "2027-01-02T00:00:00Z"}


def pull(**more: Any) -> dict[str, Any]:
    return {"number": 3, "head": {"sha": "h1", "repo": {"id": 1}}, "base": {"sha": "b1", "ref": "main", "repo": {"id": 1}}, "title": "T <b>",
            "body": "B\r\n", "state": "open", "draft": False, "user": {"login": "mole", "id": 7}} | more


def post(number: int = 1, **more: Any) -> dict[str, Any]:
    return {"id": number, "user": {"login": "mole", "id": 7}, "body": "text", "path": "ä b.py", "original_line": 5, "commit_id": "c1",
            "html_url": f"{URL}/{R}/pull/3#issuecomment-{number}"} | LATER | more


def thread(number: int, **more: Any) -> dict[str, Any]:
    return {"id": f"T{number}", "isResolved": False, "resolvedBy": None,
            "comments": {"totalCount": 1, "nodes": [{"url": f"{URL}/{R}/pull/3#discussion_r{number}"}]}} | more


def threads(*nodes: dict[str, Any], after: str | None = None) -> dict[str, Any]:
    return {"data": {"repository": {"pullRequest": {"reviewThreads": {"pageInfo": {"hasNextPage": after is not None, "endCursor": after},
                                                                      "nodes": list(nodes)}}}}}


def suite(number: int, app: Any, count: int, status: str = "completed", end: str | None = "success") -> dict[str, Any]:
    return {"id": number, "app": app, "latest_check_runs_count": count, "status": status, "conclusion": end}


def run(number: int, name: str, end: str | None, app: Any) -> dict[str, Any]:
    return {"id": number, "name": name, "app": app, "status": "completed" if end else "in_progress", "conclusion": end}


def status(code: int, message: str = "no") -> dict[str, Any]:
    return {"status": code, "body": {"message": message}}


def many(count: int, item: dict[str, Any], key: str = "") -> dict[str, Any]:
    """A long list, written down short."""
    return {"count": count, "item": item, "key": key}


ACTIONS, OWN, OTHER = {"id": 1, "slug": "github-actions"}, {"id": 42, "slug": "digger"}, {"id": 9, "slug": "codecov"}
REVIEW = Remark("b.py", 2, "x")
SEEN = (R, 9)
CHECK = (R, "h1", 5)

#: Function, arguments, answers of GitHub in their order, and purposes for which the app has no right.
CASES: list[tuple[str, tuple[Any, ...], list[Any], tuple[str, ...]]] = [
    ("access", (R,), [], ()), ("access", (R,), [], ("read",)), ("own_name", (), [], ()), ("installed", (), [], ()),
    ("open_pulls", (R,), [[pull(), pull(number=4, draft=True, body=None, user=None, head={"sha": "h", "repo": None})]], ()),
    ("open_pulls", (R,), [many(100, pull()), [pull(number=9)]], ()), ("open_pulls", (R,), [[]], ()), ("open_pulls", (R,), [status(500)], ()),
    ("open_pulls", (R,), [[{"number": 1}]], ()), ("open_pulls", (R,), [{"message": "x"}], ()),
    ("pull", (R, 3), [pull(mergeable=True)], ()), ("pull", (R, 3), [pull(mergeable=False, state="closed")], ()),
    ("pull", (R, 3), [pull(mergeable=None, head={"sha": "h", "repo": {"id": 2}})], ()), ("pull", (R, 3), [status(404, "Not Found")], ()),
    ("pull", (R, 3), [pull()], ("read",)), ("pull", (R, 3), [{}], ()),
    ("file", (R, ".clawdigger/config.yml"), [{"type": "file", "content": "bGFuZ3VhZ2U6\nIMOkCg==\n"}], ()), ("file", (R, "a b/ü.md"), [status(404)], ()),
    ("file", (R, "x"), [[]], ()), ("file", (R, "x"), [{"type": "symlink"}], ()), ("file", (R, "x"), [{"type": "file", "content": "/w=="}], ()),
    ("file", (R, "x"), [status(403)], ()), ("file", (R, "x"), [{"type": "file", "content": ""}], ()),
    ("newest_commit", (R, "feature/a#1"), [{"object": {"sha": "s"}}], ()), ("newest_commit", (R, "x"), [[]], ()), ("default_commit", (R,), [{"sha": "s"}], ()),
    ("merge_base", (R, "rel ease/1+2", "h1"), [{"merge_base_commit": {"sha": "m"}}], ()), ("merge_base", (R, "a", "b"), [{}], ()),
    *(("group", (R, "renovate[bot]", 7), [answer], ()) for answer in (
        {"role_name": "admin", "permission": "admin", "user": {"id": 7}}, {"role_name": "maintain", "permission": "write", "user": {"id": 7}},
        {"role_name": "own", "permission": "admin", "user": {"id": 7}}, {"role_name": "write", "permission": "write", "user": {"id": 7}},
        {"role_name": "triage", "permission": "read", "user": {"id": 7}}, {"role_name": "own", "permission": "write", "user": {"id": 7}},
        {"role_name": "read", "permission": "read", "user": {"id": 7}}, {"role_name": "admin", "permission": "admin", "user": {"id": 8}},
        {"role_name": "admin", "permission": "admin", "user": None}, {"role_name": "admin", "permission": "admin"}, status(404), status(500))),
    ("comments", (R, 3), [[post(), post(2, user=None, body=None)]], ()), ("comments", (R, 3), [[{"body": "x"}]], ()),
    ("spoken", (R, "2027-01-01T00:00:00Z"), [[post(), post(2, html_url=f"{URL}/{R}/issues/4#issuecomment-2", user=None)]], ()),
    ("spoken", (R, "x+y&z=/"), [[]], ()), ("reviews", (R, 3), [[post(state="APPROVED"), post(2)]], ()),
    ("remarks", (R, 3), [[post(), post(2, original_line=None)]], ()), ("remarks", (R, 3), [many(100, post()), status(502)], ()),
    ("conversations", (R, 3), [threads(thread(11), thread(12, isResolved=True, resolvedBy={"login": "x"}), after="c1"),
                               threads(thread(13) | {"comments": {"totalCount": 3, "nodes": [{"url": "x#discussion_r5097545801"}]}},
                                       thread(14) | {"comments": {"totalCount": 0, "nodes": []}})], ()),
    ("conversations", (R, 3), [{"data": None, "errors": [{"type": "X"}]}], ()), ("conversations", (R, 3), [threads(thread(1) | {
        "comments": {"totalCount": 1, "nodes": [{"url": "nothing"}]}})], ()), ("conversations", (R, 3), [status(401)], ()),
    ("close_conversation", (R, "T1"), [{"data": {}}], ()), ("close_conversation", (R, "T1"), [{"errors": [{"type": "FORBIDDEN", "message": "no"}]}], ()),
    ("close_conversation", (R, "T1"), [{"errors": [{"type": "RATE_LIMITED", "message": "slow"}]}], ()), ("close_conversation", (R, "T1"), [], ("close",)),
    ("visible_lines", (R, "b1", "h1"), [{"files": [
        {"filename": "b.py", "patch": "@@ -1,2 +1,3 @@ def f\n a\n-b\n+c\n+d\n\\ No newline at end of file\n@@ -9 +10 @@\n-x\n+y"}, {"filename": "x.png"}]}], ()),
    ("visible_lines", (R, "b1", "h1"), [{"files": None}], ()), ("visible_lines", (R, "b1", "h1"), [status(404)], ()),
    ("write_comment", (R, 3, "ü <b>\n\u2028", None), [{}], ()), ("write_comment", (R, 3, "again", 8), [{}], ()), ("write_comment", (R, 3, "x", None), [], ("comment",)),
    ("write_comment", (R, 3, "x", None), [status(403, "Resource not accessible")], ()),
    ("rewrite_remark", (R, 5097545801, "x"), [{}], ()), ("rewrite_review", (R, 3, 8, "x"), [{}], ()), ("write_file_remark", (R, 3, "h1", Remark("b.py", 0, "y")), [{}], ()),
    ("write_review", (R, 3, "h1", "text", [REVIEW, Remark("c", 9, "z")]), [{}], ()), ("write_review", (R, 3, None, "text", []), [{}], ()),
    ("write_review", (R, 3, "h1", "text", []), [status(422, "gone")], ()),
    ("approvals", (R, 3), [[post(state="COMMENTED"), post(2, state="APPROVED"), post(3, state="DISMISSED", commit_id=None)]], ()),
    ("approvals", (R, 3), [many(100, post(state="COMMENTED"))] * 20, ()),
    ("approve", (R, 3, "h1", "t"), [{}], ()), ("dismiss", (R, 3, 8, "why"), [{}], ()),
    ("changed_files", (R, 3), [[{"filename": "a"}, {"filename": "b", "previous_filename": "c"}]], ()),
    ("changed_files", (R, 3), [many(100, {"filename": "x"})] * 20, ()), ("changed_files", (R, 3), [many(100, {"filename": "x"})] * 19 + [[]], ()),
    ("ci", (R, "h1"), [{"check_suites": [suite(1, ACTIONS, 2), suite(2, OWN, 1, "queued", None), suite(3, OTHER, 0, "queued", None),
                                         suite(4, ACTIONS, 0, "queued", None), suite(5, OTHER, 1, "in_progress", None), suite(6, ACTIONS, 0, end="action_required")]},
                       {"check_runs": [run(1, "Tests", "success", ACTIONS), run(2, "Tests", "cancelled", ACTIONS), run(3, "ClawDigger", None, OWN),
                                       run(4, "Build", None, ACTIONS), run(5, "Skip", "skipped", OTHER), run(6, "N", "neutral", None)]},
                       {"statuses": [{"context": "a", "state": "success"}, {"context": "b", "state": "error"}, {"context": "c", "state": "pending"}]}], ()),
    ("ci", (R, "h1"), [{"check_suites": []}, {"check_runs": []}, {"statuses": []}], ("read-statuses",)), ("ci", (R, "h1"), [], ("read-checks",)),
    ("ci", (R, "h1"), [{"check_suites": []}, {"check_runs": []}, status(403)], ("read-statuses",)),
    ("ci", (R, "h1"), [{"check_suites": []}, many(100, run(1, "x", "success", ACTIONS), "check_runs"), {"check_runs": []}, {"statuses": []}], ()),
    ("ci", (R, "h1"), [{"total_count": 0}], ()),
    ("mark_seen", SEEN, [{}], ()), ("mark_seen", SEEN, [status(403), {}], ()), ("mark_seen", SEEN, [status(403)], ("react",)), ("mark_seen", SEEN, [status(404)], ()),
    ("mark_seen", SEEN, [], ("comment",)),
    ("show_check", (*CHECK, None, "https://x", Check("queued", "", "T", "S")), [{"id": 8}], ()),
    ("show_check", (*CHECK, 8, "https://x", Check("completed", "success", "T", "S")), [{}], ()), ("show_check", (*CHECK, 0, "u", Check("queued", "", "T", "S")), [{}], ()),
    ("show_check", (*CHECK, None, "u", Check("queued", "", "T", "S")), [], ("check",)),
    ("write_issue", (R, "T", "<!-- m --> x", "<!-- m -->", 0), [[{"number": 5, "user": {"login": "x"}, "body": "<!-- m -->"}, {"number": 6, "user": None, "body": None}],
                                                               {"number": 8}], ()),
    ("write_issue", (R, "T", "<!-- m --> x", "<!-- m -->", 0), [[{"number": 7, "user": {"login": "digger[bot]"}, "body": "<!-- m --> y"}], {}], ()),
    ("write_issue", (R, "T", "x", "m", 7), [{}], ()), ("write_issue", (R, "T", "x", "m", 7), [], ("issue",)),
    ("write_advisory", (R, "T", "<!-- m --> x", "<!-- m -->", "high"), [[{"description": "other", "html_url": "o"}], {"html_url": "new"}], ()),
    ("write_advisory", (R, "T", "<!-- m --> x", "<!-- m -->", "high"), [[{"description": None}, {"description": "<!-- m --> y", "html_url": "old"}]], ()),
    ("write_advisory", (R, "T", "x", "m", "high"), [], ("advise",)),
    ("propose_file", (R, ".clawdigger.yml", "täxt", "clawdigger/settings", "title", "body"),
     [[], {"default_branch": "dev/1"}, status(404), {"object": {"sha": "s"}}, {}, status(404), {}, {"html_url": "p"}], ()),
    ("propose_file", (R, ".clawdigger.yml", "t", "clawdigger/settings", "title", "body"), [[], {"default_branch": "dev"}, {}, {}, {"html_url": "p"}], ()),
    ("write_advisory", (R, "T", "x", "m", "high"), [[], {}], ()), ("propose_file", (R, "x", "t", "b", "title", "body"), [[], {"default_branch": "dev"}, {}, {}, {}], ()),
    ("propose_file", (R, "x", "t", "b", "title", "body"), [[{"html_url": "closed"}]], ()), ("propose_file", (R, "x", "t", "b", "title", "body"), [], ("close",)),
    ("propose_file", (R, "x", "t", "b", "title", "body"), [[], {"default_branch": "dev"}, status(500)], ()),
]


def expand(answer: Any) -> Any:
    if isinstance(answer, dict) and answer.keys() == {"count", "item", "key"}:
        items = [answer["item"]] * answer["count"]
        return {answer["key"]: items} if answer["key"] else items
    return answer


class Invented:
    """GitHub and the broker. Keeps every request."""

    def __init__(self, answers: list[Any], denied: tuple[str, ...]) -> None:
        self.answers, self.denied, self.requests = list(answers), denied, []

    def token(self, _repository: str, purpose: str) -> str:
        if purpose in self.denied:
            raise PlatformError("denied", 403 if purpose == "advise" else 422)
        return f"for-{purpose}"

    def own_name(self) -> str:
        return "digger[bot]"

    def installed(self) -> dict[str, str]:
        return {R: "main"}

    def __call__(self, method: str, address: str, headers: dict[str, str], body: bytes | None) -> Any:
        self.requests.append({"method": method, "address": address, "token": headers["Authorization"].removeprefix("Bearer "),
                              "body": json.loads(body) if body else None})
        answer = expand(self.answers.pop(0))
        if isinstance(answer, dict) and answer.keys() == {"status", "body"}:
            code = answer["status"]
            raise PlatformError(f"{method} {urlsplit(address).path}: {code} {answer['body']['message']}", code)
        return answer


def _plain(value: Any) -> Any:
    if is_dataclass(value):
        return asdict(value)  # type: ignore[arg-type]
    if isinstance(value, dict):
        return {str(key): _plain(inner) for key, inner in value.items()}
    if isinstance(value, set):
        return sorted(value)
    return [_plain(inner) for inner in value] if isinstance(value, (list, tuple)) else value


def calls() -> list[dict[str, Any]]:
    found = []
    for name, arguments, answers, denied in CASES:
        github = Invented(answers, denied)
        try:
            result = {"result": _plain(getattr(GitHub(URL, 42, github, github), name)(*arguments))}
        except PlatformError as error:
            result = {"error": str(error), "status": error.status}
        except (KeyError, TypeError, ValueError, AttributeError):  # the service catches these, too
            result = {"error": "unusable", "status": 0}
        # Too many pages of the same kind would only make the file long.
        requests = github.requests if len(github.requests) < 10 else [*github.requests[:2], github.requests[-1]]
        found.append({"name": name, "arguments": _plain(arguments), "answers": answers, "denied": list(denied), "requests": requests,
                      "count": len(github.requests), **result})
    return found


TEXTS = [
    "@digger review", "@digger", "@Digger[bot]  REVIEW  deep!", "   @digger: review force.", "    @digger review", "> @digger review", "hello @digger review",
    "@digger-x review", "@digger_x", "@diggerx", "@diggerü", "@digger[bot]x review", "@digger[bot]-x", "@digger,,review", "@digger review deep force", "@digger review deep deep",
    "@digger review now", "@digger guide", "@digger guide deep", "@digger resolve .", "@digger delete", "@digger\treview\tdeep", "@digger review\u00a0deep", "a\r@digger guide",
    "```\n@digger review\n```\n@digger help", "```\n@digger review", "~~~\n```\n@digger review\n~~~\n@digger guide", "````\n```\n@digger review\n````\n@digger guide",
    "``` a`b\n@digger review", "```py\n```py\n@digger review\n```\n@digger guide", "@digger revıew", "", "\n\n@digger review\n@digger guide", "@digger review.!. ",
]


def texts() -> list[dict[str, Any]]:
    pick = random.Random(7)  # noqa: S311 (always the same texts)
    parts = ["@digger", "@digger[bot]", " ", "   ", "\n", "\r\n", "\r", "```", "~~~", "`", "review", "deep", "force", "guide", "help", "resolve", ">", ".", "!", ",", ":", "-", "x", "\t", "ä"]
    made = ["".join(pick.choices(parts, k=pick.randint(1, 14))) for _ in range(600)]
    return [{"text": text, "command": _plain(commands.parse(text, "digger"))} for text in (*TEXTS, *made)]


def check(path: Path, found: Any, short: bool = False) -> None:
    """``short``: one line for every case, which costs less in a review."""
    if short:
        text = "[\n" + ",\n".join(json.dumps(one, ensure_ascii=False, sort_keys=True, separators=(",", ":")) for one in found) + "\n]\n"
    else:
        text = json.dumps(found, indent=1, ensure_ascii=False, sort_keys=True) + "\n"
    if os.environ.get("CLAWDIGGER_WRITE_CASES"):
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text


def test_requests_are_up_to_date() -> None:
    found = calls()
    check(INTERNAL / "github" / "testdata" / "calls.json", found)
    functions = {name for name in vars(GitHub) if not name.startswith("_")} - {"token"}
    assert {case["name"] for case in found} == functions  # none is forgotten


def test_commands_are_up_to_date() -> None:
    found = texts()
    check(INTERNAL / "command" / "testdata" / "cases.json", found)
    assert sum(case["command"] is not None for case in found) > 100
