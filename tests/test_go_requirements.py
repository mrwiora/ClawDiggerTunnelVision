"""The fixed checks of requirements, scopes, usages and criteria in Go have to find what the Python ones find.

Python writes down what it says about small repositories, some made by hand and many at random, and the Go packages have to
come to the same. Long results are only kept as a hash. After a change:
``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_requirements.py``.

@relation(REV-039, REV-140, REV-134, scope=file)
"""

from __future__ import annotations

import hashlib
import random
import sys
from collections.abc import Callable, Iterable
from dataclasses import astuple
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import pytest
import recipe
from recipe import Recipe, commit, shown
from test_go_github import INTERNAL, check
from test_go_snapshot import view

from clawdigger import openssf, requirements, scopes, texts, usages
from clawdigger.settings import ScopeLimits, StatusNames
from clawdigger.snapshot import Snapshot, SnapshotError
from clawdigger.texts import Texts

NO_TEXT = b"n\xff".decode("utf-8", "surrogateescape")


def kept(lines: Iterable[str]) -> str:
    """A list as one text, or its hash."""
    text = shown("\n".join(lines))
    return text if len(text) <= 400 else f"{len(text.encode())} {hashlib.sha256(text.encode()).hexdigest()}"


class Dice(random.Random):
    def some(self, pool: Iterable[Any], most: int) -> list[Any]:
        return self.choices(list(pool), k=self.randint(0, most))

    def maybe(self, chance: float) -> bool:
        return self.random() < chance


UIDS = ["A-1", "A-2", "A-3", "B-1", "B-2", "SYS-10", "x.y:1", "Ä-٣", "NAME", "m1", "`t`-4"]
TITLES = ["", "Title", "A `b`", "Ünï\u2028x", "t" * 130, "Same", "Same"]
STATES = ["", "Proposed", "DRAFT", "agreed", "Implemented", "verified", "On hold", "Groß", "GROSS", "`x`" * 20]
NOISE = ["no field", "- TYPE: Parent", "  VALUE: A-1", "  ROLE: x", " - x", "[NOTE]", "[/SECTION]", "[[SECTION]]", "[x]", "[A]]]", "[FREETEXT]", "[/FREETEXT]",
         "TEXT: >>>", "<<<", " <<<", "<<< ", "FIELD:x", "FIELD:", "FIELD: ", "A B-C: d", "a: b", "\tx", "\u00a0", "\x1c", "RELATIONS:", "REFS:", "- x", "UID:  A-1 \t", "[REQUIREMENT] "]


def document(dice: Dice) -> str:
    lines = ["[DOCUMENT]", "TITLE: T", ""]
    for _ in range(dice.randint(0, 5)):
        lines.append(dice.choice(("[REQUIREMENT]", "[REQUIREMENT]", "[REQUIREMENT]", "[[NEED]]", "[SECTION]", "[TEXT]")))
        fields = [f"{name}: {value}" for name, value in (("UID", dice.choice(UIDS)), ("MID", dice.choice(("m1", "m2", "A-1"))), ("TITLE", dice.choice(TITLES)),
                                                          ("STATUS", dice.choice(STATES))) if dice.maybe(0.8 if name != "MID" else 0.2)]
        if dice.maybe(0.3):
            fields += ["STATEMENT: >>>", dice.choice(NOISE), "<<<"]
        lines += fields
        if dice.maybe(0.7):
            lines.append(dice.choice(("RELATIONS:", "RELATIONS:", "REFS:")))
            for _ in range(dice.randint(1, 3)):
                lines += [f"- TYPE: {dice.choice(('Parent', 'Parent', 'Parent', 'Child', 'File'))}", f"  VALUE: {dice.choice((*UIDS, 'GONE-1'))}"]
        lines += dice.some(NOISE, 2) if dice.maybe(0.15) else []
        lines += [""] * dice.randint(0, 2)
    return dice.choice(("\n", "\n", "\n", "\r\n")).join(lines) + dice.choice(("", "\n"))


def marker(dice: Dice) -> str:
    uids = ", ".join(dice.choices((*UIDS, "GONE-1", "GONE-2"), k=dice.choice((1, 1, 2, 3, 5))))
    scope = dice.choice(("function", "function", "class", "file", "line", "range_start", "range_end", "range_start", "range_end"))
    return dice.choice((f"@relation({uids}, scope={scope})",) * 9 + (
        f"@relation({uids})", "@relation(scope=line)", f"@relation(a(b), scope=file) @relation({uids},scope = {scope} )", f"x@relation({uids}, scope=)", "@relation()"))


def program(dice: Dice) -> str:
    """Python with functions inside of each other, and now and then an error."""
    lines: list[str] = [f'"""{marker(dice)}"""'] if dice.maybe(0.4) else []

    def body(depth: int) -> None:
        for _ in range(dice.randint(1, 4)):
            pad, kind = "    " * depth, dice.random()
            if kind < 0.35 and depth < 4:
                lines.extend(f"{pad}# {marker(dice)}" for _ in range(dice.choice((0, 0, 1, 2))))
                lines.extend([f"{pad}@wrapped(1)"] if dice.maybe(0.2) else [])
                lines.append(pad + dice.choice(("def work_{}(a, b=1):", "async def work_{}():", "class Kind{}:")).format(dice.randint(1, 9)))
                if dice.maybe(0.5):
                    lines.extend([f'{pad}    """Text.', "", f"{pad}    {marker(dice)}", f'{pad}    """'])
                body(depth + 1)
            elif kind < 0.6:
                lines.append(f"{pad}# {marker(dice)}")
            elif kind < 0.7:
                lines.extend(f"{pad}value_{n} = {n}" for n in range(dice.choice((3, 12, 45))))
            else:
                lines.append(pad + dice.choice((f"x = work_{dice.randint(1, 9)}(1)", "pass", f"if a: work_{dice.randint(1, 9)}()", "text = f'{x!r:>{y}}'", f"y = [Kind{dice.randint(1, 9)} for a in b]", "")))
        lines.append("    " * depth + "pass")

    body(0)
    if dice.maybe(0.1):
        lines.insert(dice.randint(0, len(lines)), dice.choice(("def (", "  x", "'''", "no python")))
    return "\n".join(lines) + "\n"


def other_code(dice: Dice) -> str:
    return "\n".join(dice.choice((f"// {marker(dice)}", f"// {marker(dice)}", f"void work_{dice.randint(1, 9)}(int a) {{", f"  int b = work_{dice.randint(1, 9)}(2);", "}", "const LIMIT = value_1;", "{", "", f"struct Kind{dice.randint(1, 9)} {{",
                                  f"    return work_2(Kind{dice.randint(1, 9)});", "static inline Map<K, V>& Type::find(int a) {", "MAX_SIZE = 3"))
                     for _ in range(dice.randint(1, 14))) + "\n"


CONFIGS = ['x = Config(include_doc_paths=["/docs/", "*.sdoc", "**/sub/*"], exclude_doc_paths=["a.sdoc"])\n', "raise SystemExit('never run')\n", "x = (\n",
           "f(exclude_doc_paths=['docs/**', r'x\\y', 1])\n", "f(include_doc_paths=[name])\n"]
TOMLS = ['[project]\ninclude_doc_paths = ["b*.sdoc", "a.sdoc",]\n', "[project]\nexclude_doc_paths = ['**/a.sdoc'] # x\ntitle = 'T'\n", "[project\n", "[project]\n"]


def content(dice: Dice, path: str) -> str:
    if path.endswith(".sdoc"):
        return document(dice)
    if path.endswith("strictdoc_config.py"):
        return dice.choice(CONFIGS)
    if path.endswith(".toml"):
        return dice.choice(TOMLS)
    if path.endswith(".py"):
        return program(dice)
    return other_code(dice) if path.endswith(".c") else f"**UID:** GONE-1 UID A-9 UID:: {marker(dice)}\n"


PATHS = ["a.sdoc", "b.sdoc", "docs/c.sdoc", "two/a.sdoc", "two/sub/d.sdoc", "a.py", "src/b.py", "two/c.py", "tests/test_a.py", "src/d.c", "two/e.c", "src/x_test.c",
         "README.md", "two/strictdoc.toml", "strictdoc_config.py", f"src/{NO_TEXT}.py", f"{NO_TEXT}.sdoc"]


def world(dice: Dice) -> Recipe:
    """A target branch (0, 1) and a pull request (2, 3, and 4 after a merge)."""
    def changed(now: dict[str, str]) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for path in dice.sample(list(now), k=min(len(now), dice.randint(1, 4))):
            text, kind = now[path], dice.random()
            lines = text.split("\n")
            if kind < 0.15:
                found[path] = None
            elif kind < 0.3:
                found[path], found[path.replace(".", "_new.", 1) if "/" not in path else f"moved/{path.rsplit('/', 1)[1]}"] = None, text
            elif kind < 0.7:
                at = dice.randint(0, len(lines) - 1)
                lines[at:at + dice.choice((0, 1, 2))] = dice.choice((content(dice, path).split("\n")[:4], ["x = 1"], []))
                found[path] = "\n".join(lines)
            else:
                found[path] = content(dice, path)
        new = dice.choice(PATHS)
        return found if new in now else found | {new: content(dice, new)}

    now = {path: content(dice, path) for path in PATHS if dice.maybe(0.7)} | {"a.sdoc": document(dice)}
    made = [commit(now)]
    for parents in ((0,), (0,), (2,), (3, 1)):
        files = changed(now) if parents != (0,) or len(made) == 2 else {"b.sdoc": document(dice)}
        made.append(commit(files, *parents))
        if len(made) > 2:
            now = {path: text for path, text in (now | files).items() if text is not None}
    return made


def doc(*nodes: str) -> str:
    return "[DOCUMENT]\nTITLE: Document\n\n" + "".join(nodes)


def node(uid: str, *parents: str, more: str = "") -> str:
    return (f"[REQUIREMENT]\nUID: {uid}\n{more}TITLE: Title of {uid}\nSTATEMENT: >>>\nIt must work.\n<<<\n"
            + ("RELATIONS:\n" + "".join(f"- TYPE: Parent\n  VALUE: {parent}\n" for parent in parents) if parents else "") + "\n")


def by_hand() -> tuple[Recipe, list[dict[str, Any]]]:
    """Single changes of a small project, each as a pull request of its own."""
    many = [f"S-{n}" for n in range(1, 43)]
    user, system, code = doc(node("UR-1"), node("UR-2")), doc(node("SYS-1", "UR-1"), node("SYS-2", "UR-2")), "# @relation(SYS-1, scope=function)\ndef f():\n    return 1\n"
    status = doc(node("P-1", more="STATUS: Proposed\n"), node("P-2", more="MID: m1\nSTATUS: Agreed\n"), *(node(uid, more="STATUS: Draft\n") for uid in ("P-3", "P-4")))
    changes: list[dict[str, str | bytes | None]] = [
        {"new.sdoc": doc(node("UR-3")) + "no field\n"}, {"new.sdoc": doc(node("UR-3")).replace("<<<", "")}, {"new.sdoc": doc(node("UR-1"), node("UR-1"))},
        {"system.sdoc": system + node("SYS-3", "UR-9")}, {"user.sdoc": doc(node("UR-1"))}, {"user.sdoc": doc(node("UR-1", "SYS-1"), node("UR-2", "UR-2", "UR-1"))},
        {"system.sdoc": system + node("SYS-3")}, {"system.sdoc": doc(node("SYS-1"), node("SYS-2", "UR-2"))}, {"code.py": None}, {"system.sdoc": ""}, {"system.sdoc": None},
        {"code.py": code + "# @relation(SYS-7, scope=line)\n# @relation(name, scope=function)\n"}, {"other.md": "**UID:** SYS-9\n", "b.py": code.replace("1", "9")},
        {"system.sdoc": None, "moved.sdoc": system}, {"system.sdoc": system.replace("It must", "It should")}, {"code.py": code.replace("1\n", "2\n")},
        {"b.py": code.replace("SYS-1", "P-1, m1, P-3")}, {"status.sdoc": status.replace("UID: P-1", "UID: Q-1").replace("UID: P-2", "UID: Q-2"), "b.py": "# @relation(Q-1, P-2, scope=file)\n"},
        {"many.sdoc": doc(*(node(uid, *many[n + 1:n + 12], more="STATUS: Draft\n") for n, uid in enumerate(many))), "many.py": "".join(f"# @relation({uid}, {many[0]}, scope=line)\n" for uid in many)},
        {"ring.sdoc": doc(*(node(f"R-{n}", f"R-{(n + 1) % 5}", f"R-{n * 2 % 5}") for n in range(5)))}, {"big.sdoc": "x" * 2_001, "link.sdoc": "user.sdoc", "nul.sdoc": b"[A]\0\nUID: \0\n\xff\n"},
        {"x.html": "@relation(SYS-1, scope=file)\n", "long.c": "x" * 1990 + "@relation(SYS-7, scope=file)\n" + "@relation(" + "S" * 501 + ", scope=file) @relation(SYS-8, scope=ä)\n"},
        {"scopes.py": "def f():\n" + "".join(f"    # @relation({uid}, scope=range_start)\n    a = 1\n    # @relation({uid}, scope=range_end)\n" for uid in many[:40])},
        {"note.txt": "only text\n"}]
    made = [commit({"strictdoc_config.py": CONFIGS[1], "user.sdoc": user, "system.sdoc": system, "code.py": code, "status.sdoc": status}),
            *(commit(files, 0) for files in changes), commit({"two/strictdoc.toml": "a", "two/a.sdoc": user}, 0, modes={"two/strictdoc.toml": "120000"})]
    return made, [{"base": 0, "head": head} for head in range(1, len(made))] + [{"head": head} for head in (0, 16, 19, len(made) - 1)]


Case = tuple[dict[str, Any], dict[str, Any]]


def repositories(number: int, seed: int = 1) -> list[tuple[Recipe, list[Case]]]:
    """Recipes with views of them, each with the settings for the checks."""
    dice, found = Dice(seed), []
    for made, views in [by_hand(), *((world(dice), [
            {"base": 0, "head": 2}, {"base": 0, "head": 3, "since": 2}, {"base": 1, "head": 4, "since": 3}, {"base": 1, "head": 4},
            dice.choice(({"head": 3}, {"head": 4, "only": ["a.py", "a.sdoc"]}, {"base": 0, "head": 3, "only": ["a.py"]}, {"base": 0, "head": 3, "ignore": ["src/**", "b*"]}))]) for _ in range(number))]:
        found.append((made, [(which, {
            "need_parent": dice.choice((None, None, [], ["A-*"], ["[!A]*", "?-1"])), "names": dice.choice((None, [["Proposed", "Draft"], ["Agreed", "Approved", "Accepted"], ["Implemented"], ["Verified"]],
                                                                                                      [["draft", "groß"], ["AGREED"], [], ["x"]])),
            "every": dice.maybe(0.5), "limits": dice.choice(([3, 5, 40, 5, 80], [1, 2, 6, 3, 50])), "language": dice.choice(("English", "German"))}) for which in views]))
    return found


def problems(found: Iterable[requirements.Problem], t: Texts) -> str:
    return kept("\t".join([one.rule, one.path, str(one.line), "|".join(one.key), one.text(t)]) for one in found)


def told(one: Snapshot, settings: dict[str, Any]) -> dict[str, Any]:
    t, names = Texts(settings["language"]), settings["names"]
    try:
        result = requirements.check(one, None if settings["need_parent"] is None else tuple(settings["need_parent"]),
                                    None if names is None else StatusNames(*map(tuple, names)), settings["every"])
    except SnapshotError:
        return {"error": True}
    found = {"problems": problems(result.problems, t), "tree": kept(result.tree), "status": kept(result.status), "trees": result.trees is not None}
    if result.trees:
        worse, lines = scopes.check(one, *result.trees, ScopeLimits(*settings["limits"]))
        found |= {"scopes": problems(worse, t), "sizes": kept(lines)}
    return found | {"usages": kept(usages.text(usages.find(one)))}


def write_repositories(folder: Path, number: int, seed: int = 1) -> None:
    found = []
    for place, (made, cases) in enumerate(repositories(number, seed)):
        names = recipe.build(folder / f"r{seed}-{place}", made)
        found.append({"recipe": made, "cases": [{"view": which, "settings": settings, "told": told(view(folder / f"r{seed}-{place}", names, which), settings)} for which, settings in cases]})
    check(INTERNAL / "requirements" / "testdata" / "repositories.json", found, short=True)


def test_repositories_are_up_to_date(tmp_path: Path) -> None:
    """Requirements, scopes and usages of the same repositories."""
    write_repositories(tmp_path, 6)


def nodes_of(data: bytes) -> list[str]:
    nodes, wrong = requirements.read("a", data)
    return [repr_of(one) for one in nodes] + [f"wrong {one.line}" for one in wrong]


def repr_of(one: requirements.Node) -> str:
    return "|".join([str(one.line), str(one.last_line), one.kind, one.uid, one.mid, one.title, one.status, *(f"{r.kind}>{r.target}>{r.line}" for r in one.relations)])


def masks_of(path: str, text: str, paths: list[str]) -> str:
    include, exclude = requirements._masks(path, text)
    return " ".join("".join("01"[any(mask.fullmatch(one) is not None for mask in masks)] for one in paths) + f"/{len(masks)}" for masks in (include, exclude))


PLACES = ["a.sdoc", "docs/a.sdoc", "docs/deep/b.sdoc", "x/docs/a.sdoc", "x\ny/a.sdoc", "a", "docs", "ab.sdoc", "ä/ö.sdoc", "a*b"]
MASKS = ["/docs/", "*.sdoc", "docs/**", "**", "**/a.sdoc", "/", "", "*", "docs", "/a*b", "a.sdoc", "d*s/*", "***", "**a**", "x/", "ä/*", "/docs/deep", "deep/", "a?sdoc", "//docs", ".*", "[ab]"]
TOML = ["a = 1", "a.b = 2", "[project]", "[[project]]", "[a]", "[a.b]", "[[a.b]]", 'include_doc_paths = ["a.sdoc", 1, true]', "include_doc_paths = ['docs/', [1,], {a = 1, b.c = 2}]",
        'exclude_doc_paths = ["\\u0061*", """\nx""", \'\'\'y\'\'\']', "project.include_doc_paths = []", "project = 1", "d = 2020-02-30", "d = 2020-02-29T10:00:00Z", "d = 10:00:00.5",
        "f = 1_0.5e-3", "f = 01", "h = 0xfF", "i = -inf", "s = 'a", 's = "\\x"', "# c", "# \x01", "a = [1, # x\n 2]", "a = [1,,2]", "b = {a = 1,}", '"q.r".\'s\' = 1', "x = \"\"\"a\"\"\"\"\"", "", "b.c = 1",
        "project.exclude_doc_paths = ['a']", "s = \"\"\"a \\\n  b\"\"\"", "a = [\n1]", "[project]\r", "bare", "= 1", "a = tru"]
GLOBS = ["A-*", "*", "", "?-1", "[AB]-[0-9]", "[!A]-1", "[]a]", "[!]]*", "[a", "[z-a]x", "[a-c-e]", "[-a]", "[a-]", "[!]", "a**b", "[a-c]*1", "*-*-*", "[!b-a]", "[b-a-z]", "[^a]", "[[]", "[\\]", "[a\\-c]", "Ä*", "[--0]",
         "[!a-c]", "[b-A!-z]"]
NAMES = ["A-1", "A-", "B-9", "a", "ab", "aXb", "-", "^", "]", "[", "\\", "x", "c", "d", "e", "b-1", "C-1", "Ä-1", "a-b-c", "", "!", "z", "[a", "."]


@pytest.mark.skipif(sys.version_info >= (3, 15), reason="tomllib also reads TOML 1.1 there, and Go only 1.0")
def test_parts_are_up_to_date() -> None:
    dice, found = Dice(2), []
    documents = [document(dice) for _ in range(30)] + ["\n".join(dice.choices((*NOISE, "UID: A-1", "[REQUIREMENT]", "[REQUIREMENT]", "- TYPE: Parent", "  VALUE: B-1", ""), k=12)) for _ in range(90)]
    for text in ["", "\n", "[A]", "UID: 1\n[A", "[A]\n\n \n\u00a0\n", *documents]:
        found.append({"kind": "document", "text": recipe.text(text), "said": kept(nodes_of(text.encode()))})
    for text in MASKS:
        found.append({"kind": "mask", "path": "strictdoc_config.py", "text": f"f(include_doc_paths=[{text!r}])", "said": masks_of("c.py", f"f(include_doc_paths=[{text!r}])", PLACES)})
    for text in CONFIGS:
        found.append({"kind": "mask", "path": "strictdoc_config.py", "text": text, "said": masks_of("c.py", text, PLACES)})
    for text in [*TOMLS, *("\n".join(dice.some(TOML, 4) + ["[project]", "include_doc_paths = ['a.sdoc']"] + dice.some(TOML, 2)) for _ in range(150))]:
        try:
            found.append({"kind": "mask", "path": "strictdoc.toml", "text": text, "said": masks_of("a.toml", text, PLACES)})
        except AttributeError:  # "project" is no table, see the comment in the Go test
            found.append({"kind": "mask", "path": "strictdoc.toml", "text": text, "said": masks_of("a.toml", "", PLACES)})
    for text in GLOBS:
        found.append({"kind": "glob", "text": text, "said": "".join("01"[fnmatchcase(name, text)] for name in NAMES)})
    found += [{"kind": "places", "said": PLACES}, {"kind": "names", "said": NAMES}]
    check(INTERNAL / "requirements" / "testdata" / "parts.json", found, short=True)


PROGRAMS = ["def f(): pass", "class A:\n  def f(self):\n    pass\n\n  # x\n  @a\n  @b(\n   1)\n  async def g(self):\n    def h(): return 1\n    return (1,\n      2)\n\n", "x = lambda: 1\n",
            "if a:\n  def f(): pass\nelif b:\n  def g(): pass\nelse:\n  class C: pass\n", "try:\n  def a(): pass\nexcept b:\n  def b(): pass\nelse:\n  def c(): pass\nfinally:\n  def d(): pass\n",
            "match x:\n  case [1, *_] | {'a': b, **c} if d:\n    def f(): pass\n  case A(b=1) as e: pass\n", "def f[T: int = 3, *U, **V](a, /, b: int = 1, *c: *d, e, **g) -> h:\n  '''x\n  y'''",
            "def f():\n  return\n  # end\n\n", "def f(:", "f'{a!r:{b}}' f\"{'x'}\"", "f'{a!x}'", "0777", "a = 1_0j", "print 'x'", "\tx", "if a:\n\tb\n        c", "'\\x1'", "b'ä'", "a = b = yield",
            "a + 1 = 2", "(a := 1)", "a := 1", "f(a=1, b)", "f(*a, **b, c=1)", "def f(a=1, b): pass", "with (a as b, c): pass", "with a as 1: pass", "x = [*a, *b]", "x = (*a)", "del f()", "from . import (a, b as c,)",
            "type X[T] = int", "type = match = case = 1", "async def f():\n  async with a: pass\n  await b", "\ufeffdef f(): pass", "def ä(): pass", "def a·b(): pass", "def a€(): pass", "a\rdef f(): pass\r\ndef g(): pass",
            "(" * 201, "def f(): pass\\\n", "", "x = '''", "a\x00", "1if 2else 3", "1_", "@a\n@b\nclass C(A, metaclass=B): x: int = 1;\n", "-" * 5000 + "1", "-" * 7000 + "1", "global a, b; nonlocal c", "a = *b, c",
            "for a, *b in c, d: pass\nelse:\n  def f(): pass", "while 1:\n  class A:\n    class B:\n      def f(): pass"]
LINES = ["def name_1(", "  let local_1 = 2", "const value_1 = 2", "export default async function name_2()", "pub(crate) fn name_3<T>", "func (r *Type) name_4()", "create or replace view name_5",
         "CREATE TABLE IF NOT EXISTS name_6", "CREATE TABLE İF NOT EXıSTS name_7", "#define NAME_8 1", "# define NAME_9", "macro_rules! name_10", "static inline int name_11(int a) {", "int name_12(int a);", "return name_13(a",
         "returned name_14(a", "Map<K, List<Set<V>>>& Type::name_15(int a) {", "MAX_SIZE = 1", "MAX_SIZE == 1", "MAX_SIZE: int = 1", "MAX=1", "class\u00a0name_16", "def abc(", "def äname(", "def name_ä(", "unsafe extern name_17",
         "0<" + ">\t0<" * 70, "x" * 295 + " name_18(", "struct mut name_19", "type (a) name_20", "if (name_21(", "else", "print", "  int name_22(", "var\u2003name_23", "ÄÖ name_24(", "MAX_A:b:c=1", "MAX_B:=1", "a b c d e f name_25 (a, b"]


def test_code_is_up_to_date() -> None:
    found: list[dict[str, Any]] = []
    for text in PROGRAMS:
        measured = scopes.measure("a.py", text.encode())
        found.append({"kind": "program", "text": recipe.text(text), "said": [list(astuple(unit)) for unit in sorted(measured.units, key=lambda unit: unit.first)], "count": measured.functions})
    for data in (b"# coding: latin-1\ndef \xe4(): pass", b"# coding: cp1252\ndef \x8a(): pass", b"#!x\n# -*- coding: iso-8859-15 -*-\ndef \xa8(): pass", b"a\n# coding: latin-1\ndef \xe4(): pass", b"# coding: ascii\n\xe4",
                 b"\xef\xbb\xbf# coding: latin-1\na", b"# coding: unknown\na", b"def \xff(): pass"):
        measured = scopes.measure("a.py", data)
        found.append({"kind": "program", "text": recipe.text(data), "said": [list(astuple(unit)) for unit in measured.units], "count": measured.functions})
    check(INTERNAL / "scopes" / "testdata" / "programs.json", found, short=True)
    check(INTERNAL / "usages" / "testdata" / "lines.json", [[line, usages._defined(line)] for line in LINES], short=True)


def workflow(step: str, on: str = "push", more: str = "") -> str:
    return f"on: {on}\njobs:\n  a:\n    {more}steps:\n      - {step}\n"


STEPS = ["uses: github/codeql-action/analyze@v3", "uses: github/codeql-action/upload-sarif@v3", "run: semgrep scan", "run: xsemgrep", "run: äsemgrep", "run: |\n          # semgrep scan\n          true",
         "{uses: gıthub/codeql-actıon/inıt@v1, if: false}", "{uses: GITHUB/codeql-action/inIt@v1, if: '${{ false }}'}", "uses: o/r/.github/workflows/codeql-x.yml@v1", "run: sonarsource", "run: BANDİT -r .",
         "run: gh release create v1", "run: cosign sign-blob x", "run: gpg --armor --detach-sign x", "run: gpg2 -ab x", "run: gpg22 -ab", "run: 'gpg" + " " * 199 + "x -b'", "run: 'gpg" + " " * 200 + "x -b'", "run: gpg gpg -xB",
         "run: gpgg -b", "run: gpg --signed", "run: gpg --clear-sign", "run: mygpg --sign", "run: minisign -S", "run: minisign  -sm x", "run: minisign -G", "run: npm publish --provenance", "run: npm publish --provenance=false",
         'run: x --attestations="0"', "run: x --attestations  0x", "run: x --provenancex", "run: --provenance=false --attestations", "uses: pypa/gh-action-pypi-publish@v1",
         "{uses: pypa/gh-action-pypi-publish@v1, with: {attestations: false}}", "{uses: pypa/gh-action-pypi-publish@v1, with: {attestations: 'FALSE'}}", "uses: gradle/actions/setup-gradle@v4", "uses: Gradle/actions/setup-gradle@v4",
         "run: cargo publish", "run: twine upload x", "run: |\n          signs:\n          docker_signs:", "run: designs:", "{run: [a], uses: {a: b}}", "&a {run: &r semgrep}\n      - *a\n      - run: *r", "*unknown", "x\n---\nb: 1",
         "&a x\n      - &a y", "{if: ' FALSE ', run: semgrep}", "name: actions/attest", "uses: actions/attest@v1", "uses: actions/attestx@v1", "!!binary x", "? [a]\n      : b", "run: >-\n          semgrep\n          scan", "'a\n  b'", "\t- x", "{uses: pypa/gh-action-pypi-publish?v1, with: {? attestations : false}}", "{run: [x??], uses: 'a?b', if: x?}", "run: gpg2 -İab x"]
STRANGE = ["", "a: [", "- x\n", "on:\n  ? [a]\n  : b\njobs: {? [x] : y, b: 1, c: {steps: 3}}\n", "jobs: &a {b: *a}\n", "[" * 999 + "]" * 999, "on: " + "[" * 1001 + "]" * 1001, "on: []\n", "on: {}\n", "on: workflow_dispatch\n",
           "on: [workflow_dispatch, push]\n", "on: {workflow_dispatch: {}}\n", "runs: {using: composite, steps: [{run: bandit}]}\n", "jobs: [{steps: {a: {run: bandit}}}]\n", "jobs:\n  a: &j {run: fortify, steps: [*j]}\n  b: *j\n",
           "jobs: {a: {steps: &s [{run: x}], run: *s}}\n", "on: push\non: workflow_dispatch\n", "%YAML 1.1\n---\non: push\n", "--- \non: push\n...\n", "\ufeffon: push\n", "on: pu\x07sh\n", "<<: {on: workflow_dispatch}\n"]
LICENSES = ["LICENSE", "LICENSE-MIT", "licence.txt", "COPYING", "LICENSES/MIT.txt", "LICENSE/x", "Apache-2.0-LICENSE.md", "license.py", "sub/LICENSE", "third-party-licenses.txt", "README.md", "LİCENSE", "license_header.txt", "my.copyright", "license.", ".license",
            "SECURITY.md", ".github/security.rst", "SECURİTY", "ſecurity.md", "docs/security.MD", "x/security.md", "security.mdx", ".well-known/security.txt", "CONTRIBUTING", "docs/contributıng.adoc", ".github/CONTRIBUTING.markdown",
            ".github/dependabot.yaml", "renovate.json", ".gitlab/renovate.json5", ".renovaterc", ".renovaterc.json5", ".config/.scala-steward.conf", "scala-steward.conf", ".gitlab/scala-steward.conf", ".github/workflows/a.yml", ".github/workflows/b/c.yml",
            ".github/actions/action.yaml", ".github/actions/a/b/action.yml", ".goreleaser.yml", "goreleaser.yaml", "sub/Jenkinsfile", ".pre-commit-config.yaml", ".clusterfuzzlite/x", "a.tar.GZ", "b.SO", ".so", "x/.hidden", "c."]
FUZZERS = {"a_test.go": "func FuzzX(f *testing.F) {\n", "b_test.go": "// func FuzzX(f *testing.F) {\n", "c.cc": 'extern "C" int LLVMFuzzerTestOneInput(const\n', "d.cc": "  // LLVMFuzzerTestOneInput(\n", "e.rs": "#![no_main]\nuse libfuzzer_sys::fuzz;\n",
           "f.rs": "#[macro_use] extern crate libfuzzer_sys;\n", "g.py": "import atheris\n", "h.py": "import atheris_x, atheris\n", "i.java": "import com.jazzer.api;\n", "j.ts": "import fc from 'fast-check'\n", "k.js": "x = require( \"fast-check\")\n",
           "vendor/l.py": "import atheris\n", "m.txt": "import atheris\n", "sub/n.py": "from atheris import x\n"}
ELF = b"\x7fELF" + b"\0" * 20
PROGRAMS_IN: dict[str, str | bytes | None] = {
    "tool": ELF, "x.exe": b"MZ" + b"\0" * 58 + b"\x40\0\0\0PE\0\0", "short.exe": b"MZ" + b"\0" * 8 + b"PE\0\0" + b"\0" * 46 + b"\x0a", "y.jar": b"PK\3\4\0\0", "parts.lib": b"text\n", "MZ": b"MZ is text", "a.png": b"\x89PNG\0", "run.sh": ELF,
    "z.PYC": b"\0\1", "empty.o": b"", "link.so": "tool", "gradle-wrapper.jar": b"PK\0", "late.so": b"a" * 8000 + b"\0", f"{NO_TEXT}": b"\xca\xfe\xba\xbe"}


def checks() -> tuple[Recipe, list[dict[str, Any]]]:
    good = {"SECURITY.md": "Write to us.\n", "LICENSE": "MIT\n", "CONTRIBUTING.md": "Hello\n", "renovate.json": "{}\n", ".github/workflows/codeql.yml": workflow(STEPS[0]),
            ".github/workflows/release.yml": workflow("run: gh release create v1\n      - run: cosign sign-blob x"), "fuzz/f.py": "import atheris\n", "old.so": ELF}
    flow = ".github/workflows/release.yml"
    made = [commit(good), *(commit({name: None}, 0) for name in good), commit({name: None for name in good}, 0), commit(FUZZERS | {"README": ""}), commit(PROGRAMS_IN, 0, modes={"run.sh": "100755", "link.so": "120000"}),
            commit({"SECURITY.md": None, ".github/SECURITY.md": "Write to us.\n", "old.so": None, "new.so": ELF}, 0), commit({flow: workflow("run: gh release create v1")}, 0),
            commit({flow: workflow("uses: gradle/actions/wrapper-validation@v3"), "gradle-wrapper.jar": b"PK\0"}, 0), commit({"LICENSE": None, "b.so": ELF}, 1), commit({f"many/{n}.so": ELF for n in range(12)} | {"LICENSE": ""}, 0),
            commit({".gitlab-ci.yml": "x: semgrep\n# bandit\n", ".github/workflows/codeql.yml": "on: push"}, 0)]
    last = len(made) - 1
    views = [{"base": 0, "head": head} for head in range(1, last + 1)] + [{"base": 0, "head": last - 2, "since": 1}, {"base": 0, "head": 11, "ignore": ["*.exe", "t*"]}, {"base": 0, "head": 11, "only": ["tool"]}]
    return made, views + [{"head": head} for head in (0, 9, 10, 11, 14, 16, last)] + [{"head": 11, "only": ["tool"]}, {"head": 11, "ignore": ["tool"]}]


def criteria_of(one: Snapshot) -> str:
    if one.is_whole:
        return kept(f"{row.name} {row.state} {row.note} {'|'.join(row.files)}" for row in openssf.criteria(one))
    return kept(f"{found.rule} {found.path} {found.severity} {found.text}" for found in openssf.worsened(one))


def test_criteria_are_up_to_date(tmp_path: Path) -> None:
    made, views = checks()
    names = recipe.build(tmp_path / "r", made)
    found: list[dict[str, Any]] = [{"kind": "repository", "recipe": made, "views": [{"view": which, "said": criteria_of(view(tmp_path / "r", names, which))} for which in views]}]
    for text in [*map(workflow, STEPS), *STRANGE, workflow(STEPS[0], more="if: false\n    "), workflow(STEPS[0], more="uses: a\n    run: b\n    ")]:
        said, alone = openssf.commands(text.encode())
        found.append({"kind": "workflow", "text": recipe.text(text), "said": kept([said]), "alone": alone, "fits": fitting(said)})
    fits: dict[str, Callable[[str], object]] = {"policy": openssf._POLICY.fullmatch, "license": openssf._is_license, "contributing": openssf._CONTRIBUTING.fullmatch, "updates": openssf._UPDATES.__contains__,
                                                "workflow": openssf._WORKFLOW.fullmatch, "other": openssf._OTHER_CI.fullmatch}
    found += [{"kind": "path", "text": path, "said": " ".join(name for name, test in fits.items() if test(path))} for path in LICENSES]
    check(INTERNAL / "openssf" / "testdata" / "criteria.json", found, short=True)


def fitting(text: str) -> str:
    return " ".join(name for name, pattern in (("sast", openssf._SAST), ("signing", openssf._SIGNING), ("releases", openssf._RELEASE), ("wrapper", openssf._WRAPPER)) if pattern.search(text))


def test_every_text_is_known() -> None:
    assert set(requirements.TEXTS.values()) | {openssf.PROGRAM, *openssf.NAMES.values(), *openssf.NOTES.values(), *openssf.STATES.values(), *(text for text, _ in openssf.LOST.values())} <= set(texts._GERMAN)
