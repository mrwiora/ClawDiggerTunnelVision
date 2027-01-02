"""The view of a commit in Go has to be that of Python. After a change: ``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_snapshot.py``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import recipe
from recipe import commit, shown
from test_go_github import INTERNAL, check

from clawdigger.snapshot import Snapshot, SnapshotError, split_lines

NO_TEXT = b"\xff\xfe.py".decode("utf-8", "surrogateescape")
MANY = "".join(f"line {n}\n" for n in range(1, 450))
#: The target branch is 0, 1, 5. The pull request is 2, 3, 6 (a merge of the target branch), 7.
RECIPE = [
    commit({"a.py": "a = 1\nb = 2\nc = 3\n", "old.py": "never = 1\n" * 9, "sub/x.lock": "1\n", "many.txt": MANY, "both.txt": "1\n2\n3\n",
            "link": "/etc/passwd", "run.sh": "#!/bin/sh\n"}, modes={"link": "120000", "run.sh": "100755"}),
    commit({"only-target.py": "t = 1\n"}, 0),
    commit({"a.py": "a = 1\nb = 20\nc = 3\nd = a\n", "new.py": b"x = '\xe2\x82'\r\ny = '\xf0\x9f\xa6\x80'\xe2\x80\xa8z\n\xff", NO_TEXT: "n = 1\n",
            "bin.dat": b"\x00\x01" * 50, "sub/x.lock": "2\n"}, 0),
    commit({"old.py": None, "moved.py": "never = 1\n" * 8 + "now = 1\n", "both.txt": "1\nours\n3\n", "ä ö.txt": "no newline", "empty.py": "",
            "a\nb.py": "strange = 1\n"}, 2),
    commit({"other.txt": "no relation\n"}),
    commit({"both.txt": "1\ntheirs\n3\n", "only-target.py": "t = 2\n"}, 1),
    commit({"both.txt": "1\nsolved\n3\n", "only-target.py": "t = 2\n"}, 3, 5),
    commit({"a.py": "a = 1\nb = 21\n", "many.txt": MANY.replace("line 7\n", "line seven\n"), "new.py": None}, 6),
]
VIEWS: list[dict[str, Any]] = [
    {"base": 0, "head": 2}, {"base": 0, "head": 3}, {"base": 1, "head": 7}, {"base": 5, "head": 7, "since": 3}, {"base": 5, "head": 7, "since": 6},
    {"base": 0, "head": 3, "since": 2, "ignore": ["**/*.lock", "*.txt"]}, {"base": 0, "head": 3, "ignore": ["**/*.py"]}, {"base": 5, "head": 7, "since": 4},
    {"base": 0, "head": 7, "only": ["a.py", "many.txt"]}, {"head": 7}, {"head": 3, "ignore": ["**/*.py"]}, {"head": 3, "only": ["a.py", "bin.dat", "ä ö.txt"]},
    {"base": 3, "head": 3},
]


def view(folder: Path, names: list[str], which: dict[str, Any]) -> Snapshot:
    ignore, only = tuple(which.get("ignore", ())), tuple(which.get("only", ()))
    if "base" not in which:
        return Snapshot.whole(folder, names[which["head"]], ignore, only)
    opened = Snapshot.open(folder, names[which["base"]], names[which["head"]], ignore, names[which["since"]] if "since" in which else "")
    return Snapshot(opened.repo, opened.base, opened.head, ignore, opened.since, only)


def said(question: Any) -> Any:
    try:
        return question()
    except SnapshotError:
        return "error"


def told(one: Snapshot) -> dict[str, Any]:
    def names(paths: Any) -> list[str]:
        return [shown(path) for path in paths]

    return {
        "tree": [[shown(path), entry.mode, entry.size] for path, entry in one.tree.items()], "touched": names(one.touched_files), "changed": names(one.changed_files),
        "counts": [[shown(path), count] for path, count in one.line_counts().items()], "all": names(one.all_files), "moved": names(one.moved_files),
        "unread": names(one.unread_files(["sub/x.lock", "a.py"])), "renamed": {shown(new): shown(old) for new, old in one.renamed_files.items()},
        "lines": {shown(path): sorted(lines) for path, lines in one.changed_lines.items()}, "removed": one.removed_lines, "diff": one.diff(), "diff0": one.diff(0),
        "touches": [one.touches(patterns) for patterns in (("**/*.py",), ("*.txt", "nothing"), ("sub/**",), ("nothing",))],
        "read": [said(lambda path=path, start=start, end=end: one.read(path, start, end)) for path, start, end in (
            ("a.py", 1, None), ("many.txt", 1, None), ("many.txt", 440, 9999), ("many.txt", -4, 2), ("many.txt", 9000, None), ("bin.dat", 1, None), ("new.py", 1, None),
            ("gone.py", 1, None), ("link", 1, None), ("empty.py", 1, None), ("a.py", 2, 0))],
        "search": [said(lambda pattern=pattern, path=path: one.search(pattern, path)) for pattern, path in (
            ("^line [0-9]+$", ""), ("a = [0-9]", ""), ("a = [0-9]", "a.py"), ("nothing at all", ""), ("(", ""), ("z", "new.py"), ("-x", ""))],
        "word": [[shown(path), line, text] for path, line, text in one.word("a")], "list": [shown(one.list(folder)) for folder in ("", "sub", "/sub/", "su")],
        "base": [None if (data := one.base_content(path)) is None else recipe.text(data) for path in ("a.py", "old.py", "link", "gone.py", "new.py")],
        "start": [None if (data := one.start_content(path)) is None else recipe.text(data) for path in ("a.py", "both.txt", "new.py")],
        "contents": {shown(path): recipe.text(data) for path, data in one.contents(list(one.tree)).items()},
        "beginning": recipe.text(one.beginning("run.sh", 5)),
    }


def test_views_are_up_to_date(tmp_path: Path) -> None:
    names = recipe.build(tmp_path / "r", RECIPE)
    found = []
    for which in VIEWS:
        one = view(tmp_path / "r", names, which)
        entry = {"view": which, "told": told(one)}
        if "base" in which:
            back = one.reversed()
            entry["back"] = {"touched": [shown(path) for path in back.touched_files], "diff": back.diff()}
        found.append(entry)
    texts = [b"", b"\n", b"a\r\nb", b"\xe2\x82\n\xe2\x82\xac", b"\xf0\x9f\xa6", b"\xed\xa0\x80", b"\xf4\x90\x80\x80", b"\xc0\xaf\xc2", b"a\x00\n\n", b"\xf0\x80\x80\x80x"]
    check(INTERNAL / "snapshot" / "testdata" / "views.json", {
        "recipe": RECIPE, "names": names, "views": found, "lines": [[recipe.text(data), split_lines(data)] for data in texts]})
