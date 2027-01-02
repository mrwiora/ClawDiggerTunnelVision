"""The analysers in Go have to find what those in Python do. After a change: ``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_analysers.py``.

Python writes down what it says about many inputs, most of them broken at random but always in the same way, and
``internal/analysers`` and ``internal/vulnerabilities`` have to come to the same. ``outputs.json`` is not written here: it has
what the real programs printed in the image, with ``{source}`` in the place of their folder.
"""

from __future__ import annotations

import json
import random
import re
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
import recipe
import test_analysers
import test_emulation
import test_rustsec
from recipe import commit, shown, text
from test_go_github import INTERNAL, check
from test_go_publish import kept

from clawdigger import analysers, checkers, emulation, rustsec, syntax, vulnerabilities
from clawdigger.analysers import ANALYSERS, NotInstalledError, OutputError, Row
from clawdigger.lists import ListError
from clawdigger.settings import PACKS
from clawdigger.snapshot import Snapshot

FOLDER, KNOWN = INTERNAL / "analysers" / "testdata", INTERNAL / "vulnerabilities" / "testdata"
RAW = b"\xff\xfe".decode("utf-8", "surrogateescape")
WORKFLOW = ".github/workflows/a.yml"


RUNNERS = ["ubuntu-latest", "ubuntu-24.04", "[ubuntu-22.04]", "ubuntu-24.04-arm", "${{ matrix.os }}", "${{matrix.t.os}}", "my-own", "{group: x}", '" ubuntu-slim "', "ubuntu-\u0663.x"]
PLATFORMS = ["linux/arm64", "linux/amd64,linux/arm64", "${{ matrix.platform }}", "${{ env.P }}", "$P", "linux/arm64x", "riscv64", "all", "x86_64 aarch64", '"linux/${ARCH}"', "[linux/arm64, x]", "äarm64"]
CONDITIONS = ["matrix.platform != 'amd64'", "${{ matrix.os == 'UBUNTU-latest' }}", "runner.arch == 'ARM64'", "runner.os == 'Linux' && matrix.a == '1'", "always()", "false", "contains(matrix.x, 'a')"]
COMMANDS = ["docker run --platform linux/arm64 x", "docker buildx build \\\n  --platform=\"linux/arm64,linux/arm64x\" .", "cross test --target aarch64-unknown-linux-gnu", "cross build --target aarch64-a-linux",
            "cross +nightly run \\\n --target=aarch64-x-linux --target aarch64-linux", "cross test; x --target aarch64-a-linux", "cross bench \\; --target \"aarch64-a-linux", "# docker run --platform linux/arm64",
            "docker run tonistiigi/binfmt", "apt install qemu-user-static", "apt install qemu-users", "\"$B\" --platform linux/$ARCH", "${{ env.P }} ${X}", "cibuildwheel .",
            "linuxcross test --target aarch64-linuxcross test --target aarch64-linux", "docker run --platform linux/arm64 --platform linux/arm64", "cross\ttest\u00a0--target aarch64-linux"]
PARTS = ["1", "ubuntu-latest", "ubuntu-24.04-arm", "linux/arm64", "amd64", "{os: ubuntu-latest, p: 1}", "{os: {x: 1}}", "[a, b]", "~"]


class Dice(random.Random):
    """Always falls in the same way, and invents workflows."""

    def env(self, indent: int) -> str:
        names = self.sample(["P", "ARCH", "B", "X", "CIBW_ARCHS", "CIBW_ARCHS_LINUX"], self.randint(0, 3))
        return " " * indent + "env:\n" + "".join(f"{' ' * indent}  {name}: {self.choice(PLATFORMS)}\n" for name in names) if names else ""

    def step(self) -> str:
        actions = [f"uses: docker/setup-qemu-action@v3\nwith:\n  platforms: {self.choice(PLATFORMS)}", "uses: docker/setup-qemu-action@v3", "uses: pypa/cibuildwheel@v4",
                   f"uses: {self.choice(('docker/build-push-action@v7', 'Docker/Build-Push-Action/x@1', 'docker/build-push-actions@1'))}\nwith:\n  platforms: {self.choice(PLATFORMS)}",
                   f"uses: uraimo/run-on-arch-action@v3\nwith:\n  arch: {self.choice(PLATFORMS)}"]
        style = self.choice(("|", "|-", ">", ">-", "|2", ">2", ">+", "> # x"))
        script = "\n".join(f"  {line}" for command in self.choices(COMMANDS, k=self.randint(1, 3)) for line in command.split("\n"))
        body = [self.choice(actions) if self.random() < 0.5 else f"run: {style}\n{script}"]
        if self.random() < 0.3:
            body.append(f"if: {self.choice(CONDITIONS)}")
        self.shuffle(body)
        lines = "\n".join(body).split("\n")
        return f"      - {lines[0]}\n" + "".join(f"        {line}\n" for line in lines[1:]) + self.env(8)

    def entry(self) -> str:
        return "{" + ", ".join(f"{name}: {self.choice(PARTS)}" for name in self.sample(["os", "platform", "t", "a", "ä"], self.randint(0, 3))) + "}"

    def matrix(self) -> str:
        lines = [f"        {name}: [{', '.join(self.choices(PARTS, k=self.randint(0, 4)))}]\n" for name in self.sample(["os", "platform", "t", "a"], self.randint(0, 3))]
        lines += [f"        {name}: [{', '.join(self.entry() for _ in range(self.randint(0, 3)))}]\n" for name in ("include", "exclude") if self.random() < 0.5]
        return "    strategy:\n      matrix:\n" + "".join(lines) if lines else ""

    def workflow(self) -> str:
        jobs = (f"  j{number}:\n    runs-on: {self.choice(RUNNERS)}\n{self.matrix()}{self.env(4)}    steps:\n{''.join(self.step() for _ in range(self.randint(1, 4)))}"
                for number in range(self.randint(1, 2)))
        return f"on: push\n{self.env(0)}jobs:\n{''.join(jobs)}"


def broken(dice: random.Random, whole: str, pieces: list[str], most: int = 3) -> str:
    """A text with a few changes at random places."""
    for _ in range(dice.choice(range(1, most + 1))):
        at, how = dice.randint(0, len(whole)), dice.random()
        put, gone = (dice.choice(pieces), 0) if how < 0.45 else ("", dice.randint(1, 4)) if how < 0.85 else ("", len(whole))
        whole = whole[:at] + put + whole[at + gone:]
    return whole


# Outputs of the programs -----------------------------------------------------

VALUES = ["null", "true", "false", "0", "-0", "-1", "7", "2.9", "1e2", '""', '"3"', '" 4 "', '"x"', "[]", "{}", '"parse"', '"runner-label"', '"./a b//c.py"', '"/etc/./x"',
          '"{source}/d.py"', '"\\udcff.py"', '"\\u00e4\\ud83e\\udd80"', '"SC1"', "[1]", '{"a": 1}', "9" * 30]
VALUE = re.compile(r'(?<=:)\s*(?:"(?:[^"\\]|\\.)*"|-?\d+|null|true|false|\[\]|\{\})')
TEXTS = [
    (7, "", "a\x0bb.c\t3\tx\ty\n", 0), (7, "", "a.c\t\u0663\tx\ty\tz\r\nb.c\t4\tx\u00a0y\tt\nc.c\t5\tid\t\n", 0), (7, "", "a\t1\tb\t2\tc\td\n./x//y.c\t2\ti\tt\u2028u", 0), (7, "", "x", 1),
    (7, "", "  failed \n" + "ä" * 400, 3), (13, "", "./a:1: b:2: c\nzsh: x\n./:3: y\n./ä b/.zshrc:4: \n./x:0: z\x85./y:5: w", 1), (13, "", "./a:1: x", 127), (0, "", "", 0),
    (0, "{}", "", 0), (0, '""', "", 0), (0, "null", "", 0), (0, '{"a": 1}', "", 0), (0, '"ab"', "", 1), (0, "[", "", 1), (0, "[]]", "", 1), (0, "", "no such file\n", 2), (3, "null", "", 0),
    (3, "0", "", 0), (3, "7", "", 1), (1, "[]", "", 0), (1, '{"comments": {}}', "", 0), (12, "\n", "", 0), (12, "", "Traceback", 1), (6, '{"diagnostics": null}', "", 0),
    (3, json.dumps([{"message": f"shellcheck reported issue in this script: SC1:{level}:2:1: a\nb", "line": 5, "kind": "shellcheck", "filepath": "x", "snippet": snippet}
                    for level in ("error", "warning", "note") for snippet in ("run: |\n ^", "- run: |-  # x", "run: >", "prerun: |", "ärun: |", "run:|+2", "run: | x", "")]), "", 1),
    (2, json.dumps([{"ident": "i", "desc": "d", "locations": [{"symbolic": {"kind": kind, "key": {"Local": {"verbatim_path": "a"}}}, "concrete": {"location": {
        "start_point": {"row": first}, "end_point": {"row": last}}}} for kind, first, last in (("Primary", 1, 3), ("Related", 1, 3), ("Primary", 3, 1), (None, 1, 1))]}]), "", 0),
    (10, json.dumps([{"file": file, "range": {"start": {"line": first}, "end": {"line": last}}, "ruleId": rule, "message": "m"} for file, first, last, rule in (
        ("b", 1, 1, "x"), ("a", 10, 12, "x"), ("a", 2, 2, "y"), ("a", 2, 3, "x"), ("\ue000", 1, 1, "x"), ("\U0001f980", 1, 1, "x"))]), "", 0),
]


def said(number: int, out: str, problem: str, code: int, patch: pytest.MonkeyPatch) -> Any:
    """What Python makes of an output."""
    def run(_command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        put = [one.replace("{source}", "/home/s/source") for one in (out, problem)]
        # This is what "text=True" does with line breaks.
        return subprocess.CompletedProcess([], code, *(one.replace("\r\n", "\n").replace("\r", "\n") for one in put))

    patch.setattr("shutil.which", lambda name: name)
    patch.setattr("subprocess.run", run)
    patch.setattr("tempfile.TemporaryDirectory", lambda **_: nullcontext("/home/s"))  # a place that always has the same name
    patch.setattr(analysers, "_write", lambda *_: None)
    for name in ("mkdir", "write_text"):
        patch.setattr(Path, name, lambda *_args, **_more: None)
    try:
        found = analysers.check_here(ANALYSERS[number], {"a": b""})
        rows = [[text(str(file)), line, text(str(rule)), text(str(message))] for file, line, rule, message in found]
        # Go makes no text of other values.
        assert all(type(one) in (str, int, bool, type(None)) for row in found for one in row) and not any(str(row[2]).startswith(("SC[", "SC{")) for row in found)
    except OutputError as error:
        known = ("unreadable output", "exit code", "unexpected output: KeyError")
        return text(str(error)) if str(error).startswith(known) else "failed"
    except (AssertionError, AttributeError, ValueError, UnicodeEncodeError):
        return "failed"
    return rows if max([abs(row[1]) for row in rows], default=0) < 1 << 53 else "failed"


def test_outputs_are_up_to_date(monkeypatch: pytest.MonkeyPatch) -> None:
    dice, found = Dice(8), []
    real = [(one["number"], one["out"], one["problem"], one["code"]) for one in json.loads((FOLDER / "outputs.json").read_text(encoding="utf-8"))]

    def add(number: int, out: str, problem: str, code: int, edits: list[tuple[int, int, str]], base: int | None = None) -> None:
        for at, gone, put in edits:
            out = out[:at] + put + out[at + gone:]
        result = said(number, out, problem, code, monkeypatch)
        shared = {"base": base, "edits": edits} if base is not None else {"number": number, "out": out, "problem": problem, "code": code}
        result = result if isinstance(result, str) else [[file, line, rule, kept(message)] for file, line, rule, message in result]
        found.append(shared | {"result": "same" if edits and result == plain[-1] else result})
        if base is not None and not edits:
            plain.append(result)

    plain: list[Any] = []  # without changes
    for place, one in enumerate(real):
        add(*one, edits=[], base=place)
        values = list(VALUE.finditer(one[1]))
        for _ in range(22 if values else 0):
            if dice.random() < 0.85:
                spot = dice.choice(values)
                add(*one, edits=[(spot.start(), spot.end() - spot.start(), dice.choice(VALUES))], base=place)
            else:
                add(*one, edits=[(dice.randint(0, len(one[1])), dice.randint(0, 9), dice.choice(["", "\\", '"', ",", "\n", "\x01", "ä"]))], base=place)
    for one in TEXTS:
        add(*one, edits=[])
    monkeypatch.undo()
    check(FOLDER / "parsed.json", found, short=True)
    assert sum(isinstance(one["result"], list) for one in found) > 75


# Files and what is done with them --------------------------------------------

NAMES = ["a.py", "A.PYI", "a.py.", "a.py ", ".py", "..py", "x/.py", "a.b.sh", "a.bash", "a", "a.", ".sh", "Dockerfile", "x/dockerfile.dev", "DOCKERFILE", "doc\u212aerfile", "a.Dockerfile",
         "Dockerfile/x", "a.İno", "a.INO", "a.vhd", "a.VHDL", "a.c", "a.C", "a.h", "a.cxx", "a.rs", "a.go", "a.html", "a.HTM", "a.css", "a.vue", "a.d.ts", "a.mjs", "a.astro", WORKFLOW,
         ".github/workflows/b.yaml", ".github/workflows/c.YML", ".github/workflows/x/d.yml", "x/.github/workflows/a.yml", ".github/workflows/a.json", "a.yml", "a.json", "a.jsonc", "a.svg",
         "a.XSLT", "a.zsh", "a.ZSH", ".zshrc", "x/.zlogin", "x.zshrc", "Cargo.lock", "x/Cargo.lock", "cargo.lock", "aCargo.lock", "ä ö.py", RAW + ".py", "a\nb.py", "a.p\u0443", "a.py\n"]
CONTENTS = [
    b"# shellcheck disable=SC1", b"#shellcheck\tshell=sh disable=all", b"# shellcheck x-disable=1", b"# shellcheck xdisable=1", b"# shellcheck \xc3\xa4disable=1", b"# shellcheck", b"# shellcheck ",
    b"shellcheck\ndisable=1", b"# shellcheck source=x\n# disable=", b"shellcheck shellcheck disable=1 disable=2 xdisable=3", b"shellcheck disable=1 shellcheck x", b"shellcheckdisable=1",
    b"// eslint-disable-next-line", b"eslint-disableslint-disable", b"eslint -disable oxlint-disable-line eslint-enable", b"biome-ignore biome-ignored ast-grep-ignore ast-grep ignore",
    b"oxlinteslint-disable", b"\xff\xfebiome-ignore\x00", b"",
]
PATHS = ["a", "./a", "././a//b/./c", "../a", "a/../b", "", ".", "/", "//", "///a", "/etc/passwd", "//etc/x", "{source}", "{source}/", "{source}/a", "{source}//a/./b", "{source}x/a", "/{source}/a",
         "{source}/../a", "./{source}", RAW]
LINES = ["", "\n", "a", "a\n", "a\r\nb\rc\n\nd", "a\x0bb\x0cc\x1cd\x1de\x1ef\x1fg", "a\x85b\u2028c\u2029", "ä\n\x85", RAW + "\n" + RAW]


def test_files_are_up_to_date() -> None:
    def path_of(name: str) -> str:
        source = Path("/home/s")
        return analysers._relative(name.replace("{source}", str(source)), source)

    order = ["b", "a", "ab", "", "\ue000", "\U0001f980", RAW, "ä", "a" + RAW, "\uffff", RAW + "a", "é\udcff"]
    check(FOLDER / "files.json", {
        "applies": [[text(name), [number for number, one in enumerate(ANALYSERS) if one.applies(name)]] for name in NAMES],
        "analysers": [[one.name, one.pack, one.list_name, one.one_by_one, one.every_line, one.needs, max(one.exit_codes), analysers.TIMEOUT, analysers.MAX_FILE] for one in ANALYSERS],
        "commands": [[part.replace(analysers.RUST_RULES, "{config}/rust.yml").replace(analysers.GO_RULES, "{config}/go.yml") for part in one.command]
                     if one.command[1] != "-I" else ["", Path(one.command[2]).stem, *one.command[3:]] for one in ANALYSERS],
        "config": analysers._CONFIG,
        "disarmed": [[text(data), text(analysers._DIRECTIVE.sub(analysers._disarm, data))] for data in CONTENTS],
        "templates": [[data, syntax.template(data.encode())] for data in ("", "{", "{{", "${{", "${{{", "$ {{", "a{%", "{ {", "${{ a }} {{", "%{")],
        "relative": [[text(name), text(path_of(name))] for name in PATHS],
        "lines": [[text(one), [text(line) for line in one.splitlines()]] for one in LINES],
        "sorted": [[text(name) for name in order], [text(name) for name in sorted(order)]],
        "quoted": [[text(one), json.dumps(one)] for one in (*LINES, "\x00\x7f\"\\/\b\t", "ä€\U0001f980", RAW)],
    })


def test_jobs_are_up_to_date() -> None:
    sent: list[dict[str, Any]] = []
    answers = ['{"rows": []}', '{"rows": [["a", 1, "b", "c"], ["\\udcff", "2", null, 3]]}', '{"missing": true}', '{"missing": false, "rows": []}', '{"error": "x"}', '{"error": null}',
               json.dumps({"error": "ä" * 600}), '{"missing": true, "error": "x"}']

    def told(answer: str) -> Any:
        try:
            rows = checkers.through(lambda job: sent.append(job) or json.loads(answer))(ANALYSERS[3], {"a b": b"x\x00", RAW: b"", "ä": b"\xff" * 5})  # type: ignore[func-returns-value]
            return [[text(file), line, rule, message] for file, line, rule, message in rows]
        except NotInstalledError:
            return "missing"
        except OutputError as error:
            return kept(str(error))

    found = [[answer, told(answer)] for answer in answers]
    sent[0]["files"] = dict(sorted(sent[0]["files"].items(), key=lambda one: one[0].encode("utf-8", "surrogateescape")))  # as git has them
    check(FOLDER / "jobs.json", {"job": json.dumps(sent[0]), "answers": found})


# Our own programs ------------------------------------------------------------

DATA = {
    ".json": ('{"a": 1, "b": [1, 2, {"c": null}],\n "d": "x\\u00e4\\n"}\n', '// c\n{"a": "x,]", /* b\n */ "c": [1,],\n}\n', '[\n 1,\n 2.5e3,\n -0,\n NaN\n]\n', '{\n "a": {"b": {}},\n "a": []\n}\n'),
    ".yaml": ("a: 1\nb:\n  - x\n  - y: z\n    w: [1, 2, {q: r}]\nc: \"x\\n\"\n", "---\na: &x [1]\nb: *x\n---\nc: *x\n", "a: |\n  text\n   more\n\n  x\nb: >-\n  folded\n  y\n",
              "on:\n  push:\n    branches: [main]\njobs:\n  a:\n    steps:\n      - run: |\n          echo \"$A\"\n      - uses: x@v1\n        with: {a: \"b\"}\n", "a: [https://x.example/?a=b, c?]\n"),
    ".xml": ('<?xml version="1.0" encoding="utf-8"?>\n<!-- c -->\n<a x="1" y=\'2\'>\n <b/>\n text &amp; &#65; &#x41;\n <c>\n</c>\n</a>\n',
             '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">\n<g id="a">\n<use xlink:href="#a"/>\n</g>\n<![CDATA[ < & ]]>\n</svg>\n',
             '<a>\n<?php echo ?>\n<b>ä é 漢</b>\n<ä ü="1"/>\n</a>\n<!-- end -->\n<?x y?>\n'),
}
PIECES = {
    ".json": [*'{}[]",:\\/ \n\t0-.e1anu*', "//", "/*", "*/", "\\u", "\\ud800", "\ufeff", "null", "ä", "\x00", "\u00a0"],
    ".yaml": [*'{}[]",: \n-#|>%@`\'1a', "---", "...", "- ", ": ", "  ", "\n\n", "\x07", "ä"],
    ".xml": [*'<>&;"\'=/!?-[] \n\t:a1', "<!--", "-->", "<?", "?>", "<![CDATA[", "]]>", "</a>", "<a>", "<b ", 'xmlns:x="y"', "x:", "&x;", "&#0;", "ä", "\x01", "×"],
}
ENTITIES = "<!DOCTYPE a [\n<!ENTITY x \"{}\">\n{}]>\n<a>&x;</a>\n"
FILES: list[tuple[str, str | bytes]] = [
    *((path, body) for mark in test_analysers.test_syntax_of_data_files.pytestmark for path, body, _line in mark.args[1] if len(body) < 1000),
    *(("a.json", body) for body in ("", " ", '"', '"\\', '"\\u12', '"\\ud83d\\ude0"', '"\\ud83d\\ude00"', "01", "-", "1.", "1e", "+1", "tru", "Infinity", "[1 2]", "{1: 2}", '{"a" 1}', '{"a":}', "[,]", "\n\n[1,]",
                                  "\ufeff\ufeff1", "1\n2", "\"a\nb\"", '// "\n"', '"\\"//"', "[1, /* ]", "[1,\u00a0]//", '{"a": "\x7f"}', "1" * 4300, "# x")),
    ("tsconfig.build.json", "[1,]"), ("x/.vscode/a.json", "[1,]"), (".vscode/x/a.json", "[1,]"), ("a.JSONC", "[1,]"), ("a.jsonc", "[1,]"), ("devcontainer.json", "[1,]"), ("a.tsconfig.json", "[1,]"),
    *(("a.json", '{"a":\n "ä🦀"}'.encode(code)) for code in ("utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be", "utf-8-sig", "utf-8")),
    *(("a.json", body) for body in (b'{"a":\n"\xff"}', b'\xff\xfe1', b'1\x00', b'\x00', b'\x001', b'"\xed\xa0\x80"', b'"\xed\x80"', b"[\n\xe2\x82", b'\xff\xfe"\x00\x00\xd8"\x00', b"\x00\x00\x00", b"{{\n")),
    *(("a.yml", body) for body in ("", "#", "a: *b\n", "a: b: c", "a:\n\t- b", "%YAML 1.3\n---\na\n", "%YAML 1.2\n---\na\n", "a: 'b", "- a\nb", "a: |\n  b\n c: d\n", "a: 1\na: 2\n", "a\x00", "&a *a",
                                 "a: \"foo\nb: \"bar\"\n", "<<: 1\n", "a: {b: c, d}\n", "!!binary x", "? a\n? b\n", "@a", "a: %b", "x: [*y, \"*z\", 'b *c']\n  q: :\n", "- [a\n- b]\n", "{{ a }}: [")),
    *(("a.yml", "a:\n  - ä\n  - [\n".encode(code)) for code in ("utf-16", "latin-1", "utf-8-sig")),
    *(("a.xml", body) for body in (
        "", "\n\n", "a", "<", "<a", "<a>\n", "<a/>\nx", "<a/><b/>", "<a/>&", "</a>", "<a></b>", "<a><b></a></b>", "<a b='1' b='2'/>", "<a b=1/>", "<a b='1'c='2'/>", "<a b='<'/>", "<a>&b;</a>", "<a>&lt</a>",
        "<a>]]></a>", "<a><!-- -- --></a>", "<a><?xml version='1.0'?></a>", " <?xml version='1.0'?><a/>", "<?xml version='2.0'?><a/>", "<?xml?><a/>", "<a:b/>", "<a:b:c/>", "<a xmlns:b=''/>", "<a xmlns:b='c d'/>",
        "<xml:a xml:b='1'/>", "<a xmlns:xml='x'/>", "<a xmlns:x='u'><x:b/></a>", "<a><b xmlns:x='u'/><x:c/></a>", "<a>&#xD800;</a>", "<a>&#x1F980;</a>", "<a>\uffff</a>", "<1/>", "<a\r\nb\r/>", "<é/>", "<a×/>",
        "<!DOCTYPE a SYSTEM 'x'><a>&b;</a>", "<!DOCTYPE a PUBLIC 'x{}' 'y'><a/>", "<!DOCTYPE a><!DOCTYPE a><a/>", "<!DOCTYPE a [<!ELEMENT a (b)><!ATTLIST a b CDATA 'c'>]><a/>", "<!DOCTYPE a [%b;]><a>&c;</a>",
        "<?xml version='1.0' standalone='yes'?><!DOCTYPE a SYSTEM 'x'><a>&b;</a>", "<a>\n<![CDATA[\n", "<a>\n<!--", "<a><!x></a>", "<a>\x0c</a>", "<a><?x?><?y z?></a>", "<a><?x+?></a>", "<!-- a --->\n<a/>", "<a><?x? y?></a>", "<!DOCTYPE a PUBLIC 'x''y'><a/>", "<?xml version='1.0' encoding='iso-8859-1'?>\n<a \xd7='1'/>",
        *(ENTITIES.format(*one) for one in (
            ("y", ""), ("&x;", ""), ("&y;", "<!ENTITY y '&x;'>\n"), ("<b>", ""), ("</a>", ""), ("<b/>&amp;&#60;", ""), ("&#38;#60;", ""), ("&y;", ""), ("%y;", ""), ("%", ""), ("<b c='&x;'/>", ""),
            ("&a9;", "<!ENTITY a0 'xxxxxxxxxx'>" + "".join(f"<!ENTITY a{n + 1} '{f'&a{n};' * 10}'>\n" for n in range(9))))),
        "<!DOCTYPE a [<!ENTITY b SYSTEM 'c' NDATA d><!ENTITY e SYSTEM 'f'>]><a>&e;</a>", "<!DOCTYPE a [<!ENTITY b SYSTEM 'c' NDATA d>]><a>&b;</a>", "<!DOCTYPE a [<!ENTITY e SYSTEM 'f'>]><a b='&e;'/>",
        "<!DOCTYPE a [<!ENTITY b '<c/>'>]><a b='&b;'/>")),
    *(("a.xml", f"<?xml version='1.0' encoding='{name}'?>\n<a>\xe4</a>".encode("latin-1")) for name in (
        "utf-8", "UTF8", "iso-8859-1", "ISO-8859-15", "windows-1252", "us-ascii", "ascii", "utf-16", "gb2312", "nonsense", "latin1", "koi8-r")),
    *(("a.xml", "<a>\nä</b>".encode(code)) for code in ("utf-16", "utf-16-le", "utf-16-be", "utf-8-sig")), ("a.svg", b"<a>\n\xc3"), ("a.xsd", b"<a b='\xe2\x82'/>"), ("a.xsl", "<a>{{ b }}"),
]


def test_syntax_is_up_to_date() -> None:
    dice, files = Dice(5), list(FILES)
    for ending, whole in DATA.items():
        for _ in range(170):
            files.append((f"a{ending}", broken(dice, dice.choice(whole), PIECES[ending])))
    found = []
    for path, body in files:
        data = body.encode("utf-8", "surrogatepass") if isinstance(body, str) else body
        error = syntax.check(f"./{path}", data)
        same = error and path.lower().endswith((".json", ".jsonc"))  # the other texts are those of a library
        found.append([path, text(data), error and error[0], error[1] if error and same else None])
    check(FOLDER / "syntax.json", found, short=True)


def test_emulation_is_up_to_date(monkeypatch: pytest.MonkeyPatch) -> None:
    """The workflows of the other tests, and invented ones."""
    asked, real = [], emulation.check
    monkeypatch.setattr(emulation, "check", lambda data: asked.append(data) or real(data))  # type: ignore[func-returns-value]
    for name, test in vars(test_emulation).items():
        if name.startswith("test_") and name not in ("test_message_on_a_changed_line", "test_strange_files"):
            marks = [mark for mark in getattr(test, "pytestmark", []) if mark.name == "parametrize"]
            for values in marks[0].args[1] if marks else [()]:
                test(*(values if isinstance(values, tuple) else (values,)))
    dice = Dice(6)
    asked += [dice.workflow().encode() for _ in range(70)]
    asked += [one.replace(b"\n", b"\r\n") for one in asked[-3:]] + [b"a: 1\n---\n" + asked[0], b"\xff" + asked[0], b"x: [a?b, c? ]\n" + asked[0], b"x: *y\n" + asked[0], b"", b"- a", b"jobs: 1", b"jobs: {a: 1}"]
    monkeypatch.undo()
    found = [[text(data), [[line, what[:22]] for line, what in real(data)]] for data in asked]
    sentence = next(what for _, places in ((0, real(data)) for data in asked) for _line, what in places)
    check(FOLDER / "emulation.json", [[sentence, []], *found], short=True)
    assert sum(len(places) for _, places in found) > 50


TOML = [
    "", "a = 1", "a=1 # x\n\n[b]\nc.d = 'x'\n[[e]]\n[e.f]\n[[e]]\n[e.f]\n", "a = 1\na = 2", "[a]\n[a]", "[a.b]\n[a]\nc = 1\n", "[a]\nb.c = 1\n[a.b]\n", "[a]\nb.c = 1\nb.d = 2\n", "[a.b.c]\n[a]\nb.d = 1\n",
    "[a.b]\n[a]\nb.c = 1\n", "a = {b = 1, c.d = 2, c.e = 3}", "a = {b = 1}\na.c = 2", "a = {b = 1}\n[a.c]", "a = [{b = 1}]\n[[a]]", "[[a]]\n[a]", "[a]\n[[a]]", "a = []\n[[a]]", "a = {b = 1, b = 2}",
    "a = {b.c = 1, b = 2}", "a = {b = {c = 1}, b.d = 2}", "a = {,}", "a = {}", "a = {b = 1,}", "a = [1, 'x', [2,], # c\n]", "a = [,]", "a = [1 2]", "a = [", "a = ", "a", "= 1", "a b = 1", "a. b = 1", "a..b = 1",
    "a = 1 b = 2", '"a b".\'c d\' = 1', '"" = 1', 'a = "\\u00e4\\U0001F980\\b\\t\\n\\f\\r\\"\\\\"', 'a = "\\ud800"', 'a = "\\x41x"', 'a = "\\u12"', 'a = "b', "a = 'b", 'a = "b\nc"', "a = '\\'",
    'a = """\nb\\\n   c""d"""""', 'a = """b""""""', "a = '''\nb''c'''''", "a = '''b", 'a = """\\   \n\n x"""', 'a = """\\ x"""', "a = true", "a = trueish", "a = false", "a = True", "a = 0x1F", "a = 0xg", "a = 0o7",
    "a = 0b2", "a = 01", "a = +1_000", "a = 1__0", "a = 1_", "a = -0.5e+1_0", "a = 1.", "a = .5", "a = inf", "a = +nan", "a = infx", "a = 2021-01-02", "a = 2021-13-02", "a = 2021-02-30", "a = 0000-01-01",
    "a = 2021-01-02T03:04:05Z", "a = 2021-01-02 03:04:05.123456789+01:00", "a = 2021-01-02 ", "a = 03:04:05", "a = 24:00:00", "a = 2021-01-02T03:04:60Z", "a = 'x'\r\nb = 1\r\n", "a = 1\rb = 2", "# \x01", "# \t ä",
    "a = '\x7f'", "a = '\t'", "\ufeffa = 1", "[a", "[a]]", "[[a]", "[ a . b ]", "[ [a]]", "[]", "[a] b = 1", "ä = 1", "a-b_1 = 1", "a = " + "[" * 99 + "]" * 99, "[a]\n[a.b]\nc = 1\n[a.b.d]\n[a.e]\n[a.b.d.f]\n",
    "[fruit]\napple.color = 1\n[fruit.apple.texture]\n", "[[a.b]]\n[a]\nb.c = 1\n", "a.b = 1\na.b.c = 2\n", "a = 1\n[a.b]\n", "package = 1", "package = [1]", "package = []", "package = {}", "package = 'x'", "package = ''",
]


@pytest.mark.skipif(sys.version_info >= (3, 15), reason="tomllib also reads TOML 1.1 there, and Go only 1.0")
def test_rustsec_is_up_to_date() -> None:
    dice = Dice(7)
    entry, lock = test_rustsec.entry, test_rustsec.lock
    entries = [
        entry(), entry(number=2, more='withdrawn = "2021-01-01"'), entry(number=3, more='informational = "unmaintained"'), entry(number=5, versions='patched = ["soon"]'), "no entry",
        entry("b", 4, "patched = []", 'informational = "unsound"\naliases = ["CVE-1"]', '[affected]\nos = ["windows"]\n'), entry("b", 6, 'patched = ["^1.2", ">= 2.0.0-rc.1, < 3"]\nunaffected = ["< 1"]'),
        entry("a", 7, 'patched = ["= 1.0"]').replace("# Segfault in a", "No title"), entry("a", 8, 'unaffected = ["~1.1"]'), entry("c", 10, "patched = []").replace("# S", "#  ä\u2028 S"),
        entry("a", 11, "patched = []", "withdrawn = 2021-01-01"), entry("a", 12, "patched = []", 'withdrawn = ""\ndate = 2021-01-01'), entry("a", 13, "patched = [1]"), entry("a", 14, 'patched = ["1", ""]'),
        entry("b", 15, 'patched = [">= 2, < 9, x", "x"]'), entry("b", 16, 'patched = [">= 2, < 9, x"]')]
    packed = test_rustsec.archive(*entries)
    known = rustsec.read(packed)

    def version() -> str:
        return ".".join(str(dice.randint(0, 3)) for _ in range(3)) + dice.choice(("", "", "", "-rc.1", "-rc.10", "-alpha", "-0", "+b.1", "-a..b", ".", "x"))

    locks = [f"{one}\n" for one in TOML] + [lock(("time", "0.1.43"), ("b", "0.9.0"), ("a", "1.0.3"), ("c", "x"), ("a", "1.1.0"), ("b", "2.0.0-rc.1"))]
    locks += [lock(("time", "0.1.43")).replace('version = "0.1.43"', written) for mark in test_rustsec.test_no_package_gets_lost_by_the_way_it_is_written.pytestmark for written, _ in mark.args[1]]
    locks += [lock(("time", "0.1.43")).replace("\n", "\r\n"), lock(("time", "0.1.43")).replace('name = "time"', "name = 1"), lock(("time", "1")).replace("source", "#"), lock(("time", "9" * 20)), lock(("time", "\u0660.1.0")),
              lock(("time", "0.1.43"), source='source = "sparse+https://index.crates.io/"\n'), lock(("time", "0.1.43"), source="source = 1\n"), 'package = [{name = "time", version = "0.1.0", source = "sparse+https://index.crates.io/"}]',
              lock(("a'", "1.0.0")).replace('"', "'"), lock(("time", "0.1.43")) + "\xff"]
    for _ in range(90):
        whole = lock(*((dice.choice(("time", "a", "b", "c", "own")), version()) for _ in range(dice.randint(1, 3))))
        locks.append(broken(dice, whole, [*'[]{}"\'=,.#\n\t \\-_+:', "[[package]]", '"""', "a.b = 1\n", "[a]\n", "true", "1.5", "version = '1.0.0'\n"], 2) if dice.random() < 0.7 else whole)

    def compared(body: str) -> Any:
        try:
            chosen = rustsec.packages(body.encode())
        except ValueError:
            return "unread"
        found = []
        for (name, number), line in chosen.items():
            for advisory in known.get(name, ()):
                try:
                    if advisory.affects(number):
                        found.append([name, number, line, advisory.id])
                except ValueError:
                    continue
        return found

    def fits(own: str, wanted: str) -> Any:
        try:
            return rustsec.matches(own, wanted)
        except ValueError:
            return None

    bounds = [(own, wanted) for mark in test_rustsec.test_requirements_of_versions.pytestmark for own, wanted, _ in mark.args[1]]
    bounds += [(version(), ", ".join(dice.choice((">=", "<=", ">", "<", "=", "^", "~", "", "==", "> ")) + dice.choice(("", " ")) + version().rsplit(".", dice.randint(0, 2))[0] for _ in range(dice.choice((1, 1, 2)))))
               for _ in range(250)]
    check(FOLDER / "rustsec.json", {
        "list": entries,
        "entries": {name: [[one.id, one.title, one.patched, one.unaffected, one.unsound, one.systems, one.aliases] for one in all_] for name, all_ in known.items()},
        "locks": [[body, compared(body)] for body in locks],
        "fits": [[own, wanted, fits(own, wanted)] for own, wanted in bounds]})


# A review --------------------------------------------------------------------

LONG = "a = 1\n" * 20
RECIPE = [
    commit({"a.py": LONG, "b.py": LONG, "c.rs": LONG, "broken.json": "{\n1", "t.yml": "a: 1\n", "x/Cargo.lock": "1\n", "old/Cargo.lock": "moved = 1\n" * 9, "run": "#!/bin/zsh\n", "link.py": "a.py"}, modes={"link.py": "120000"}),
    commit({"a.py": LONG.replace("1\n", "2\n", 3), "b.py": LONG + "b = 2\n", "c.rs": "b\n" * 9 + LONG, "broken.json": "{\n2\n", "good.json": "{\n\n\n", "t.yml": "{{ a }}\n", "Cargo.lock": "2\n", "x/Cargo.lock": "3\n",
            "old/Cargo.lock": None, "new/Cargo.lock": "moved = 1\n" * 9, "run": "#!/bin/zsh\na\n", "tool": "#!/usr/bin/env bash\n", "s.sh": "#! /bin/dash -e\n", "z.sh": "#!/bin/zsh\n", "n.txt": "#!/bin/sh\n", "c.ts": "a\n", RAW + ".py": "a\n",
            "a\nb.py": "a\n", "v.vhd": "a\n", "i.ino": "a\n", "big.py": "#" * 2_000_001, "big/Cargo.lock": "#" * 2_000_001, "link.py": "b.py", WORKFLOW: "a\n", "Dockerfile": "a\n"}, 0, modes={"link.py": "120000"}),
    commit({"x/Cargo.lock": "4\n", "a.py": LONG.replace("1\n", "3\n", 5)}, 1),
]
VIEWS: list[dict[str, Any]] = [{"base": 0, "head": 1}, {"base": 0, "head": 2, "since": 1}, {"head": 1}, {"base": 0, "head": 1, "ignore": ["**/*.lock", "*.py"]}, {"base": 1, "head": 1}]


def view(folder: Path, names: list[str], which: dict[str, Any]) -> Snapshot:
    if "base" not in which:
        return Snapshot.whole(folder, names[which["head"]], tuple(which.get("ignore", ())))
    return Snapshot.open(folder, names[which["base"]], names[which["head"]], tuple(which.get("ignore", ())), names[which["since"]] if "since" in which else "")


class Invented:
    """A check that answers at random, and remembers what it was asked and what it has said."""

    def __init__(self, dice: random.Random, rows: Any) -> None:
        self.dice, self.rows, self.calls = dice, rows, []  # type: ignore[var-annotated]

    def __call__(self, analyser: analysers.Analyser, files: dict[str, bytes]) -> list[Row]:
        number = next(place for place, one in enumerate(ANALYSERS) if one is analyser)
        rows, error = self.rows(self.dice, analyser, list(files)), self.dice.choice([""] * 12 + ["missing", "x y"])
        self.calls.append({"number": number, "files": {text(path): kept(text(data)) for path, data in files.items()}, "error": error,
                           "rows": [] if error else [[text(path), line, rule, message] for path, line, rule, message in rows]})
        if error == "missing":
            raise NotInstalledError(analyser.name)
        if error:
            raise OutputError(error)
        return rows


def invented_rows(dice: random.Random, analyser: analysers.Analyser, paths: list[str]) -> list[Row]:
    def one() -> Row:
        rule = dice.choice(("syntax", "syntax", "x", "y")) if dice.random() < 0.5 else "x"
        return dice.choice([*paths, *paths, "other.py"]), dice.randint(0, 22), rule, dice.choice(("m", "n", "m (lines 2 to 4)"))
    return [one() for _ in range(dice.randint(0, 9))]


def reports(found: list[analysers.Report]) -> list[Any]:
    return [[one.tool, one.files, one.state, [[text(m.path), m.line, m.rule, m.text] for m in one.messages]] for one in found]


def test_reviews_are_up_to_date(tmp_path: Path) -> None:
    names, found, dice = recipe.build(tmp_path / "r", RECIPE), [], Dice(9)
    for which in VIEWS * 3:
        shown_ = view(tmp_path / "r", names, which)
        asked, packs = Invented(dice, invented_rows), dice.choice(((), tuple(PACKS), ("arduino",)))
        made = reports(analysers.run(shown_, check=asked, packs=packs))
        found.append({"view": which, "packs": packs, "calls": asked.calls, "reports": made})
    check(FOLDER / "reviews.json", [{"recipe": short(RECIPE), "names": names}, *found], short=True)
    assert {one["number"] for entry in found for one in entry["calls"]} == set(range(len(ANALYSERS))) - {7, 8, 11, 15, 16}


def short(made: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The large files only as what they begin with, which is repeated."""
    return [one | {"files": [file | ({"data": "#", "times": len(file["data"])} if file["data"] and len(file["data"]) > 10_000 else {}) for file in one["files"]]} for one in made]


def invented_hits(dice: random.Random, _analyser: analysers.Analyser, paths: list[str]) -> list[Row]:
    found: list[Row] = []
    for path in paths:
        if dice.random() < 0.15:
            found.append((path, 1, "", "{}"))
        for _ in range(dice.randint(0, 4)):
            number = dice.randint(1, 3)
            found.append((path, dice.randint(1, 3), f"R-{number}", json.dumps({
                "package": dice.choice("ab"), "version": "1", "title": "ä", "fixed": [">= 2"] * (number - 1), "systems": ["x"] * (number == 2), "aliases": [], "unsound": number == 3})))
    return found


def test_vulnerabilities_are_up_to_date(tmp_path: Path) -> None:
    names, found, dice = recipe.build(tmp_path / "r", RECIPE), [], Dice(10)
    for which in VIEWS * 5:
        shown_ = view(tmp_path / "r", names, which)
        asked, day = Invented(dice, invented_hits), dice.choice(("", "", "2026-12-01", "error"))

        class Lists:
            def refresh(self, name: str, day: str = day) -> str:
                assert name == "rustsec"
                if day == "error":
                    raise ListError("no answer")
                return day

        results = [{"report": [one.report.tool, one.report.files, text(shown(one.report.state))], "complete": one.complete, "unread": sorted(map(text, one.unread)), "hits": [
            [text(hit.path), hit.line, hit.id, hit.package, hit.version, hit.title, hit.fixed, hit.systems, hit.aliases, hit.unsound] for hit in one.hits]}
            for one in vulnerabilities.Vulnerabilities(Lists(), asked).find(shown_)]  # type: ignore[arg-type]
        found.append({"view": which, "day": day, "calls": asked.calls, "results": results, "concerns": vulnerabilities.concerns(shown_)})
    check(KNOWN / "reviews.json", [{"recipe": short(RECIPE), "names": names, "texts": list(vulnerabilities.TEXTS.values())}, *found], short=True)
