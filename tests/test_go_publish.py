"""The texts for pull requests in Go have to be those of the Python service, sign by sign.

Python writes down what it makes of invented reviews with nasty texts, and ``internal/publish`` has to come to the same. Long
results are only kept as a hash. After a change: ``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_publish.py``.

@relation(REV-005, REV-006, REV-042, scope=file)
"""

from __future__ import annotations

import hashlib
import json
import random
from typing import Any

from test_go_github import INTERNAL, check

from clawdigger import openssf, publish
from clawdigger.platform import Conversation, Placed
from clawdigger.settings import Unknown
from clawdigger.texts import Texts

PIECES = (
    "", "ok", "`code`", "a & b < c > d", "@mole", "#12", "# head", "@ x", "##a", "[x](https://evil.example)", "![i](http://e.example/x.png)", "https://e.example",
    "HTTPS://E", "www.e.example", "mailto:a@b.example", "ftp:x", "xmpp.x", "<img src=x>", "</details>", "<!-- clawdigger:guide -->", "```", "```py\na = 1\n```",
    "```py x\n@a `b` </details>\n```", "\n```\nx ``` y\n```\n", "`", "``", "`a\nb`", "~~x~~", "\\[a]", "\\", "a|b", "ä ß 🦀", "\u2028", "\u00a0x", "\x1f", "\r\n", "\r", "\n\n- x\n",
    "&amp;", "'\"", "{}", "{0}", "@äb", "#_x", "@²", "@\u0301x", "httpſ:x", "ends with `", "`a` `b`", "\ufffd", "  two   spaces  ", "$1", "%s",
)
RULES = ("", "SEC-01", "COR-01", "CC-RED-01", "CC-BLU-02 YAGNI", "  CC-ORA-04", "CC-RED", "ERR-05", "S101", "scope-places", "`x`|")
LANGUAGES = [("English", {}), ("German", {}), ("French", {"new": "nouveau", "{} open": "ouverts : {0}", "line {}": "ligne {}", "high": "`élevé`"})]


class Dice(random.Random):
    def text(self, most: int = 4) -> str:
        return self.choice(("", " ", "x")).join(self.choices(PIECES, k=self.randint(1, most)))

    def finding(self, job: int) -> dict[str, Any]:
        defect, title = self.random() < 0.7, self.text()
        return {"kind": "defect" if defect else "clean_code", "rule": self.choice(RULES), "severity": self.choice(("critical", "high", "medium", "low")) if defect else "none",
                "path": self.choice(("b.py", "ä b/c#.py", "a`b.c", "x|y")), "line": self.choice((0, 1, 7, 1200)), "title": title, "text": self.choice((title, self.text(8))),
                "analyser": self.choice(("", "", "ruff", "zizmor", "RustSec")), "search": self.choice((0, 1, 2)), "key": [], "security": self.random() < 0.2,
                "origin": self.choice((None, None, {"job": self.randint(1, job), "number": self.randint(0, 3), "path": "b.py", "line": 1}, {"job": 1, "path": "b.py", "line": 7}))}


def kept(text: str) -> str:
    return text if len(text) <= 300 else f"{len(text)} {hashlib.sha256(text.encode()).hexdigest()}"


def test_safe_texts_are_up_to_date() -> None:
    dice, found = Dice(3), []
    texts = [(text, 1) for text in (*PIECES, *(dice.text(9) for _ in range(150)))]
    for source, times in [*texts, ("x", 4000), ("x", 4001), ("ä `", 2000), ("`", 4100), ("a ", 400)]:
        text = source * times
        found.append({"text": source, "times": times, "safe": kept(publish.safe(text)), "line": kept(publish._line(text)), "cell": kept(publish._cell(text)),
                               "code": kept(publish._code(text)), "html": kept(publish._html(text))})
    check(INTERNAL / "publish" / "testdata" / "safe.json", found, short=True)


def review(dice: Dice, job: int, large: bool) -> dict[str, Any]:
    findings = [dice.finding(job) for _ in range(dice.randint(0, 6) if not large else 9)]
    if large:
        for one in findings:
            one["text"] = one["text"] + "word " * 200
    return {
        "head": "0123456789abcdef0123", "base": "b" * 20, "since": dice.choice(("", "fedcba9876543210")), "model": "claude-opus-5-6", "cost": dice.choice((0.0, 0.125, 1234.565, 3.005)),
        "reviewed_lines": dice.choice((0, 999, 1000, 1234567)), "verdict": "open", "findings": findings,
        "usage": {"input": dice.randint(0, 10**7), "output": 1000, "cache_write": 5, "cache_read": 99999, "calls": 3, "cache_write_hour": 1, "saved": 0.5},
        "fixed": [{"finding": dice.finding(job), "reason": dice.text()} for _ in range(dice.randint(0, 2))],
        "reports": [{"tool": dice.choice(("ruff", "RustSec", "a|b")), "files": 3, "state": dice.choice(("ran", "not installed", dice.text())), "messages": [["b.py", 1, "x", "y"]] * dice.randint(0, 2)}
                    for _ in range(dice.randint(0, 3))],
        "requirements": dice.choice(([], ["REV-1 `x`", "  \r" + "z" * 400])) + (["line"] * 160 if large else []),
        "criteria": [asdict_criterion(dice, name) for name in openssf.NAMES] if dice.random() < 0.5 else [],
        "parts": {"done": dice.randint(1, 2), "total": 2}, "left_out": [f"{dice.text(2)}{number}" for number in range(dice.choice((0, 2, 12)))]}


def asdict_criterion(dice: Dice, name: str) -> dict[str, Any]:
    return {"name": name, "state": dice.choice(tuple(openssf.STATES)), "note": dice.choice(("", *openssf.NOTES)), "files": [dice.text(2) for _ in range(dice.choice((0, 1, 11)))]}


def test_reviews_are_up_to_date() -> None:
    dice, found = Dice(5), []
    for number in range(30):
        language, known = LANGUAGES[number % 3]
        t, job, written, times = Texts(language, known), 9, dice.choice((0, 4, 8)), 12 if number % 15 == 14 else 1
        data = review(dice, job, times > 1)
        given = {"language": language, "known": known, "job": job, "written": written, "times": times, "review": data}
        data = data | {"findings": data["findings"] * times}
        described = dice.choice((None, {"summary": dice.text(6), "cut": dice.random() < 0.5, "model": dice.choice(("claude-haiku-5-5", data["model"])), "dollars": 0.01, "parts": [
            {"title": dice.text(), "text": dice.text(6), "files": [dice.text(2) for _ in range(dice.choice((0, 2, 11)))]} for _ in range(dice.randint(0, 3))],
            "usage": {"input": 7, "output": 8, "cache_write": 9, "cache_read": 10, "calls": 1}}))
        earlier = [["c" * 40, {"finding": dice.finding(4), "reason": dice.text()}] for _ in range(dice.randint(0, 2))]
        placed = [Placed(100 + place, "digger[bot]", f"{dice.choice(('', publish.FIXED_MARK + chr(10)))}{publish._finding_mark(one, job, place)}\n"
                         + dice.choice(("", "[line 7](https://github.com/a/b/blob/x/b.py#L7), far\n\n<details>")) + f"<b>{publish._html(one['title'])}</b>", one["path"], dice.choice((0, one["line"])))
                  for place, one in enumerate([*data["findings"][:6], *(item["finding"] for item in data["fixed"]), *(item["finding"] for _, item in earlier)]) if dice.random() < 0.6]
        talks = {one.id: Conversation("t", dice.random() < 0.5, dice.choice(("", "mole`")), False) for one in placed if dice.random() < 0.7}
        visible = {"b.py": [1, 7], "a`b.c": [], "x|y": [0]}
        overruled, unknown = dice.choice(("", ".clawdigger/config.yml")), [Unknown(place, dice.choice(("rules: `x`", "approve.never", "review.approve", "approval"))) for place in range(dice.choice((0, 2, 13)))]
        shown = publish.entries(data, job, [(commit, item) for commit, item in earlier], placed, talks, written)
        sets, pull, home = {path: set(lines) for path, lines in visible.items()}, "https://github.com/a/b/pull/5", "https://github.com/a/b"
        writing = publish.new_remarks(data, job, sets, shown, written, t)
        found.append(given | {
            "described": described, "earlier": earlier, "placed": [vars(one) for one in placed], "talks": {str(key): vars(talk) for key, talk in talks.items()}, "visible": visible,
            "overruled": overruled, "unknown": [list(one) for one in unknown],
            "guide": kept(publish.guide(data, described, t, shown, overruled, unknown)), "overview": kept(publish.overview(data, shown, pull, t, writing)),
            "remarks": [[one.path, one.line, kept(one.text)] for one in writing], "files": [[one.path, one.line, kept(one.text)] for one in publish.file_remarks(data, job, sets, shown, written, home, t)],
            "texts": [kept(publish.remark(one, t, closed)) for one in shown[:12] for closed in (False, True)], "states": [[one.state, one.remark.id if one.remark else 0, one.by] for one in shown[:12]],
            "result": [publish.result([one for one in shown if one.pending]), sum(one.pending for one in shown)], "replaced": publish.replaced(pull, t),
            "title": publish.whole_title(data, t), "issue": [kept(publish.whole_issue(data, "M", links, home, t)) for links in ([], ["https://a"], ["https://a", "https://b"])],
            "advisory": [kept(one) for one in publish.whole_advisory(data, "M", home, t)] if any(map(publish.confidential, data["findings"])) else ["", ""],
            "confidential": [publish.confidential(one) for one in data["findings"][:9]]})
    check(INTERNAL / "publish" / "testdata" / "reviews.json", found, short=True)


def test_checks_are_up_to_date() -> None:
    dice, found, now = Dice(6), [], 1_000_000.0
    steps = ["Static analysers", "Search line by line", "Counter-check"]
    for number in range(150):
        language, known = LANGUAGES[number % 3]
        progress = dice.choice((None, {"steps": steps, "done": dice.randint(0, 2), "found": [dice.text() for _ in range(dice.randint(0, 3))], "dropped": [dice.text() for _ in range(dice.randint(0, 1))], "decided": dice.random() < 0.5}))
        state = dice.choice(("waiting", "waiting", "waiting", "running", "batch", "skipped", "refused", "superseded", "failed", "done", "done", "done"))
        post = dice.choice((None, "waiting", "failed", "off", "superseded", "done")) if state == "done" else None
        row = {"state": state, "post": post, "verdict": dice.choice((None, "", "Changes recommended", "Only small remarks", "No open findings")) if post not in (None, "off") else None, "pending": dice.randint(0, 9),
               "reason": dice.choice(("", "", "merge conflict with the target branch", "limit: 1 $ @mole", "SnapshotError: <x>")), "attempts": dice.choice((0, 0, 2)),
               "ready_at": now + dice.choice((-90_000, -61, 0, 1, 60, 61, 601, 3000, 5400, 5401, 90_000)), "progress": json.dumps(progress) if progress else None}
        command = dice.choice(("", "@digger review deep"))
        shown = publish.check(row, Texts(language, known), now, command)
        found.append({"language": language, "known": known, "row": row | {"ready_at": row["ready_at"] - now}, "command": command, "check": vars(shown) if shown else None})
    check(INTERNAL / "publish" / "testdata" / "checks.json", found, short=True)
