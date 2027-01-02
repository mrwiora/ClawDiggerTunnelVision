"""The description of schematics and boards in Go has to be that of Python, sign by sign.

Python writes down what it says about invented files, and ``internal/kicad`` has to come to the same. Long descriptions are only
kept as a hash. After a change: ``CLAWDIGGER_WRITE_CASES=1 pytest tests/test_go_kicad.py``.

@relation(REV-061, scope=file)
"""

from __future__ import annotations

import hashlib
import math
import random
from pathlib import Path
from typing import Any

import recipe
from recipe import commit, shown
from test_go_github import INTERNAL, check
from test_go_snapshot import view
from test_kicad import (
    GROUND,
    JOIN,
    LIBRARY,
    PIN,
    R1,
    R2,
    TRACK,
    board,
    footprint,
    schematic,
    symbol,
    wire,
    zone,
)

from clawdigger import kicad

DATA = INTERNAL / "kicad" / "testdata"
#: Files, with pieces that are repeated. Their number stands for the ``#``.
Pieces = list[list[Any]]


def kept(text: str) -> str:
    return text if len(text) <= 250 else f"{len(text)} {hashlib.sha256(text.encode()).hexdigest()}"


def said(path: str, old: str | bytes | None, new: str | bytes, earlier: str = "") -> str:
    old, new = (one.encode() if isinstance(one, str) else one for one in (old, new))
    try:
        return "\n".join(kicad._describe(path, old, new, earlier or path))
    except kicad.KicadError as error:
        return f"error: {error}"


# Random files ---------------------------------------------------------------

LENGTHS = ("0", "5", "10", "12", "20", "-5", "2.5", "1.27", "10.00005", "0.15", "1e1", "5.0")
ODD = ("nan", "inf", "-1e400", "1e308", "-1e308", "1e-320", "1_0", "x", '"5"', "\u0661\u0662", "0x1", "-0", "123456789.123", "0.00001234", '"\xa05"', "()",
    "(a b)", '"1 2"')
TURNS = ("0", "90", "180", "270", "-90", "45", "360", "89.5", "90.5", "1e20")
TEXTS = ('"R1"', '"R2"', '"GND"', '"SDA"', '""', '"~"', '"#PWR1"', '"it\'s"', '"a \\" b"', '"both \' and \\""', '"tab\tand\nline"',
    '"\x1c\x00\x7f\u2028\u00ad"',
         '"🦀 ä"', f'"{"long " * 21}"', f'"{"x" * 100}"', f'"{"y" * 101}"', '"1.50"', "word", '"ki_x"', '"Sheetname"', '"Value"', '"are not listed here"',
             '"back\\\\slash"', '"F.Cu"', '"B.Cu"')
IDS = ("u1", "u2", "u3", "u4", "u5", "u6")
PARTS = (
    '(symbol "D:R" (symbol "R_1_1" {} {}))'.format(PIN.format(kind="passive", at="0 5", name="~", number=1), PIN.format(kind="passive", at="0 -5", name="~",
        number=2)),
    '(symbol "P:G" (power) (symbol "G_0_0" {}))'.format(PIN.format(kind="power_in", at="0 0", name="GND", number=1)),
    '(symbol "P:F" (power) (symbol "F_1_1" {}))'.format(PIN.format(kind="power_out", at="0 0", name="", number=1)),
    '(symbol "U" (symbol "U_0_1" {}) (symbol "U_1_0" {}) (symbol "U_2_1\n" {}) (symbol "U_2_2" {}) (symbol "U_x_2" {}))'.format(
        "(pin power_in line (at 5 0) hide (name VCC) (number 9))", PIN.format(kind="input", at="5 5", name="A", number="A1"), PIN.format(kind="output",
            at="-5 5", name="B", number="B1"),
        PIN.format(kind="bidirectional", at="x 0", name="it is long " * 11, number="C1"), PIN.format(kind="input", at="0 0", name="never", number=7)),
    '(symbol "U" (symbol "U_1_1" (pin input (number 1)) (pin (number (1)) (name))))',
)
NAMES = tuple(f'"{name}"' for name in ("D:R", "P:G", "P:F", "U", "gone"))
OPEN = (
    "(kicad_sch", "(kicad_pcb", "(version", "(lib_symbols", "(symbol", "(lib_id", "(lib_name", "(at", "(mirror", "(unit", "(convert", "(body_style",
    "(uuid", "(tstamp", "(property", "(instances", "(project", "(path", "(reference", "(wire", "(pts", "(xy", "(junction", "(label", "(global_label",
    "(hierarchical_label", "(no_connect", "(sheet", "(pin", "(text", "(text_box", "(title_block", "(bus", "(dnp", "(in_bom", "(on_board", "(net",
    "(net_name", "(footprint", "(module", "(layer", "(layers", "(attr", "(pad", "(fp_text", "(fp_line", "(fp_arc", "(size", "(drill", "(start", "(mid",
    "(end", "(width", "(segment", "(arc", "(via", "(zone", "(keepout", "(priority", "(min_thickness", "(connect_pads", "(fill", "(polygon",
    "(filled_polygon", "(gr_line", "(gr_text", "(gr_poly", "(setup", "(general", "(net_class", "(dimension", "(group", "(pinfunction", "(pintype",
    "(roundrect_rratio", "(primitives", "(stroke", "(clearance", "(paper")
WORDS = tuple(dict.fromkeys((")", *OPEN, *LENGTHS, *TURNS, *ODD, *TEXTS, *IDS, *PARTS, *NAMES, "(", "\n", "x", "y", "yes", "no", "dnp", "in_bom", "hide",
    "smd", "rect", "reference", "value", "1", "2", "3",
                             "Edge.Cuts", "F.CrtYd", "no_connect", "power_in", "passive", '"', "20231120", "20240108", '"a"b', '"\\')))
LETTERS = "".join(chr(code) for code in (*range(0x21, 0x7F), *range(0xC0, 0x250)) if chr(code) not in '"\\')[:len(WORDS)]
CODE = dict(zip(WORDS, LETTERS, strict=True))
KINDS = (LENGTHS, TURNS, IDS, NAMES, TEXTS, ("yes", "no"), ("1", "2", "3"), ('"F.Cu"', '"B.Cu"', "Edge.Cuts"))
Item = list[str]


def text_of(words: Item) -> str:
    return " ".join(words)


class Dice(random.Random):
    def some(self, make: Any, most: int, least: int = 0) -> Item:
        return [word for _ in range(self.randint(least, most)) for word in make()]

    def maybe(self, chance: float, *words: str) -> Item:
        return list(words) if self.random() < chance else []

    def length(self) -> str:
        return self.choice(ODD if self.random() < 0.01 else LENGTHS)

    def point(self, name: str = "(at") -> Item:
        return [name, self.length(), self.length(), ")"]

    def turned(self) -> Item:
        return ["(at", self.length(), self.length(), *self.maybe(0.8, self.choice(TURNS)), ")"]

    def text(self) -> str:
        return self.choice(TEXTS)

    def field(self, name: str) -> Item:
        return [name, self.text(), ")"]

    def id(self) -> Item:
        return self.maybe(0.9, self.choice(("(uuid", "(uuid", "(tstamp")), self.choice(IDS), ")")

    def property(self) -> Item:
        return ["(property", self.choice(('"Value"', '"Sheetname"', *TEXTS)), self.text(), ")"]

    def points(self) -> Item:
        return ["(pts", *self.some(lambda: self.point("(xy"), 4, 2), ")"]

    def schematic(self) -> Item:
        kind = self.choices(("symbol", "wire", "label", "no_connect", "sheet", "other"), (6, 6, 3, 1, 1, 1))[0]
        if kind == "symbol":
            return ["(symbol", "(lib_id", self.choice(NAMES), ")", *self.turned(), *self.maybe(0.2, "(mirror", self.choice(("x", "y")), ")"),
                    *self.maybe(0.5, "(unit", self.choice(("1", "2", "3")), ")"), *self.maybe(0.1, self.choice(("(convert", "(body_style")), "2", ")"),
                    *self.maybe(0.1, self.choice(("(dnp", "(in_bom", "(on_board")), self.choice(("yes", "no")), ")"), *self.maybe(0.05, self.choice(("dnp",
                        "in_bom"))), *self.id(),
                    *self.maybe(0.1, "(lib_name", self.choice(NAMES), ")"), *self.some(self.property, 3),
                    *(["(instances", "(project", '""', *self.some(lambda: ["(path", "x", *self.field("(reference"), ")"], 3), ")",
                        ")"] if self.random() < 0.3 else []), ")"]
        if kind == "wire":
            if self.random() < 0.6:  # mostly along an axis, as in real files
                same, one, other = self.length(), self.length(), self.length()
                pair = ("(xy", same, one, ")", "(xy", same, other, ")") if self.random() < 0.5 else ("(xy", one, same, ")", "(xy", other, same, ")")
                return ["(wire", "(pts", *pair, ")", ")"]
            return ["(wire", *self.points(), ")"]
        if kind == "label":
            return [self.choice(("(label", "(global_label", "(hierarchical_label", "(junction")), self.text(), *self.point(), ")"]
        if kind == "no_connect":
            return ["(no_connect", *self.point(), ")"]
        if kind == "sheet":
            return ["(sheet", *self.point(), *self.id(), *self.some(self.property, 2), *self.some(lambda: ["(pin", self.text(), "x", *self.point(), ")"], 3),
                ")"]
        return [self.choice(("(text", "(text_box", "(bus", "(title_block")), self.text(), *self.point(), *self.maybe(0.3, "(a b)", "()"), ")"]

    def net(self) -> Item:
        return self.maybe(0.9, "(net", *self.choice((("1",), ("2",), ("1", '"GND"'), ('"SDA"',), ("2", self.text()), ("(a b)",), ())), ")")

    def layer(self, name: str = "(layer") -> Item:
        return [name, self.choice(('"F.Cu"', '"B.Cu"', "F.CrtYd", "Edge.Cuts", "(a b)")), ")"]

    def pad(self) -> Item:
        return ["(pad", self.choice(("1", "2", '"5"', '""')), "smd", self.choice(("rect", "(a b)")), *self.turned(), *self.point("(size"), *self.maybe(0.3,
            "(drill", self.length(), ")"),
                *self.maybe(0.3, *self.layer("(layers")), *self.net(), *self.maybe(0.3, *self.field("(pinfunction")), *self.maybe(0.3, "(pintype",
                    self.choice(("passive", "no_connect", "power_in")), ")"),
                *self.maybe(0.2, "(roundrect_rratio", self.length(), ")"), *self.maybe(0.2, "(primitives", "(gr_poly", *self.points(), ")", ")"), ")"]

    def drawing(self) -> Item:
        return [self.choice(("(fp_line", "(fp_arc")), *self.point("(start"), *self.point("(end"), *self.layer(), *self.id(), ")"]

    def board(self) -> Item:
        kind = self.choices(("footprint", "track", "via", "zone", "drawing", "setting", "net", "other"), (5, 5, 2, 2, 2, 1, 1, 1))[0]
        if kind == "footprint":
            return [self.choice(("(footprint", "(module")), self.text(), *self.layer(), *self.id(), *self.turned(), *self.some(self.property, 3),
                    *self.maybe(0.3, "(fp_text", self.choice(("reference", "value")), self.text(), ")"), *self.maybe(0.2, "(attr", "smd", "(a b)", "dnp", ")"),
                    *self.some(self.pad, 4), *self.some(self.drawing, 2), ")"]
        if kind == "track":
            return [self.choice(("(segment", "(arc")), *self.point("(start"), *self.maybe(0.1, *self.point("(mid")), *self.point("(end"), "(width",
                self.length(), ")", *self.layer(), *self.net(), ")"]
        if kind == "via":
            return ["(via", *self.point(), "(size", self.length(), ")", "(drill", self.length(), ")", *self.net(), ")"]
        if kind == "zone":
            return ["(zone", *self.net(), *self.maybe(0.5, *self.field("(net_name")), *self.layer(self.choice(("(layer", "(layers"))), *self.id(),
                *self.maybe(0.3, "(priority", "2", ")"),
                    *self.maybe(0.3, "(connect_pads", *self.choice((("yes",), (), ("(clearance", "5", ")"))), ")"), *self.maybe(0.3, "(fill", "yes", "(a b)",
                        ")"), *self.maybe(0.2, "(keepout", "(a b)", ")"),
                    *self.maybe(0.9, "(polygon", *self.points(), ")"), *self.maybe(0.7, "(filled_polygon", *self.points(), ")"), ")"]
        if kind == "drawing":
            return [self.choice(("(gr_line", "(gr_poly", "(gr_text")), *self.point("(start"), *self.point("(end"), *self.maybe(0.2, *self.points()),
                *self.layer(), *self.id(), ")"]
        if kind == "setting":
            return [self.choice(("(setup", "(general", "(layers", "(title_block", "(net_class")), "x", *self.field("(clearance"), *self.field("(size"), ")"]
        if kind == "net":
            return ["(net", self.choice(("1", "2")), self.text(), ")"]
        return [self.choice(("(group", "(paper", "(stroke", "(dimension", "()", "(")), self.text(), *self.maybe(0.5, "(a b)"), ")"]

    def changed(self, items: list[Item], make: Any) -> list[Item]:
        items = [list(item) for item in items]
        for _ in range(self.choice((0, 1, 2, 3, 5, 8))):
            what, place = self.random(), self.randrange(len(items))
            if what < 0.15:
                items.insert(place, make())
            elif what < 0.25 and len(items) > 1:
                del items[place]
            elif what < 0.3:
                items.append(list(items[place]))
            elif what < 0.35:
                self.shuffle(items)
            else:  # another word of the same kind, or any other
                item = items[place]
                places = [(at, kind) for at, word in enumerate(item) for kind in KINDS if word in kind]
                if places and self.random() < 0.97:
                    at, kind = self.choice(places)
                    item[at] = self.choice(kind)
                elif item:
                    item[self.randrange(len(item))] = self.choice(WORDS)
        return items

    def files(self) -> tuple[str, Item | None, Item]:
        """The path, and the words of both states."""
        is_board = self.random() < 0.5
        make, many = (self.board if is_board else self.schematic), self.choice((1, 4, 12))
        head = ["(kicad_pcb", "(version", "20240108", ")", "(net", "1", '"GND"', ")", "(net", "2", '"SDA"', ")", "\n"] if is_board else \
            ["(kicad_sch", "(version", "20231120", ")", "\n", "(lib_symbols", *self.sample(PARTS, 4), ")"]
        items = [[*make(), *self.maybe(0.3, "\n")] for _ in range(self.randint(1, many))]
        old, new = (head + [word for item in found for word in item] + [")"] for found in (items, self.changed(items, make)))
        if self.random() < 0.1:
            old[2] = "1"
        for words in (old, new):
            if self.random() < 0.02:
                words[self.randrange(len(words))] = self.choice(WORDS)
        return "a.kicad_pcb" if is_board else "a.kicad_sch", None if self.random() < 0.1 else old, new


def drawn(seed: int, count: int) -> list[dict[str, Any]]:
    dice, found = Dice(seed), []
    for _ in range(count):
        path, old, new = dice.files()
        found.append({"path": path, "old": None if old is None else "".join(CODE[word] for word in old), "new": "".join(CODE[word] for word in new),
                      "said": kept(said(path, None if old is None else text_of(old), text_of(new)))})
    return found


def test_random_files_are_up_to_date() -> None:
    found = drawn(11, 300)
    check(DATA / "random.json", [{"letters": LETTERS, "words": WORDS}, *found], short=True)
    assert sum(one["said"].startswith("error") for one in found) < len(found) / 4


# Files with a purpose -------------------------------------------------------

def pieces(*given: Any) -> Pieces:
    return [[one, 1] if isinstance(one, str) else list(one) for one in given]


def built(given: Pieces) -> str:
    return "".join(text.replace("#", str(number)) if times > 1 else text for text, times in given for number in range(times))


HEAD = f"(kicad_sch (version 1)\n{LIBRARY}\n"
SYMBOL = '(symbol (lib_id "D:R") (at # 0 0) (uuid u#) (property "Reference" "R#"))\n'
FOOT = '(footprint "F" (uuid f#) (at 0 0) (property "Reference" "R#") (pad "1" smd rect (at # 0) (size 1 1) (net 1 "N")) (pad "1" smd rect (at 0 #) (size 1 1) (net # "M#")))\n'


def pads(ratio: str, points: int = 1, copies: int = 1, version: str = "1") -> Pieces:
    pad = (f'(pad "1" smd roundrect (at 1 0) (size 1.25 1.75) (layers "F.Cu" "F.Paste" "F.Mask") (roundrect_rratio {ratio}) (solder_mask_margin 0.05)'
           f" (primitives (gr_poly (pts {' '.join(f'(xy {number} 0)' for number in range(points))}))))")
    return pieces(f'(kicad_pcb (version {version}) (footprint "L:R" (layer "F.Cu") (uuid f1) (at 5 5) (property "Reference" "R1") {pad * copies}))')


def pairs() -> list[tuple[str, Pieces | None, Pieces]]:
    sch, pcb = "a.kicad_sch", "b/a.kicad_pcb"
    label = '(label "NET" (at {}))'
    flags = [symbol("P:FLAG", "#FLG1", "PWR_FLAG", "10 8 0"), symbol("P:FLAG", "#FLG2", "PWR_FLAG", "22 12 0")]
    crossing = [R1, R2, GROUND, *flags, wire("10 12", "10 16"), wire("8 14", "12 14"), label.format("10 15")]
    old_board = board(footprint("R1", '(net 1 "GND"),(net 2 "SDA")'), footprint("R2", '(net 2 "SDA")'), TRACK.format(0.5, 1), zone(5))
    new_board = board(footprint("R1", '(net 1 "GND"),(net 2 "SDA")', 7), footprint("R2", '(net 1 "GND")'), TRACK.format(0.2, 1), zone(9), '(gr_line (start 0 0) (end 30 20) (layer "Edge.Cuts"))')
    huge = "1" * 300
    found: list[tuple[str, Any, Any]] = [
        (sch, schematic(R1, R2, GROUND, JOIN), schematic(R1.replace("10k", "1M"), R2, GROUND, JOIN)), (sch, schematic(R1, R2, GROUND, JOIN), schematic(R1, R2, GROUND)),
        (sch, None, schematic(*crossing)), (sch, None, schematic(*crossing, label.format("18 12"))),
        (sch, schematic(R1, "(no_connect (at 10 8))"), schematic(R1.replace("(unit 1)", "(unit 1) (dnp yes)"))), (pcb, old_board, new_board), (pcb, new_board, old_board),
        (pcb, None, board(zone(5, filled=False))), (pcb, None, board(footprint("R1", '(net "SDA")'), TRACK.format(0.2, '"SDA"'))),
        (pcb, None, '(kicad_pcb (net 1 (net "SDA")) (zone (net 1) (layer "F.Cu")))'), (sch, "(kicad_sch\n(wire", schematic(R1)), (sch, schematic(R1), schematic(R1)),
        (pcb, pads("0.2"), pads("0.25")), (pcb, pads("0.2", 90), pads("0.2", 91)), (pcb, pads("0.2", 1, 12), pads("0.25", 1, 12, "2")), (pcb, pads("0.2", 2, 3), pads("0.2", 2, 2)),
        # Wires with a slope, at the limit of 64 bits and beyond it.
        (sch, None, schematic(wire("0 0", "30 10"), wire("0 10", "30 0"), label.format("15 5"), *(f'(label "L{x}" (at {x} {y}))' for x, y in ((3, 1), (3, 1.0001), (27, 9), (33, 11), (-3, -1))))),
        (sch, None, schematic(wire(f"0 0 {huge}", f"{huge} {huge}"), f'(label "A" (at {huge[:-9]} {huge[:-9]}))', f'(label "B" (at {huge} 0))', label.format("0 0"))),
        (sch, None, schematic(wire("0 0", "107374.1824 107374.1824", "300000 0"), label.format("107374.1823 107374.1823"), '(label "B" (at 200000 55701.0))')),
        *((sch, None, text) for text in (
            "", " \n", "(", ")", "()", "(())", "()()", "x", '"', '("', '("\\"', "(kicad_sch", "(kicad_sch))", "(kicad_sch)", '("kicad_sch")', "(kicad_pcb)", "EESchema Schematic File Version 4\n",
            "\ufeff(kicad_sch)", "\u2003\x1c\x85(kicad_sch)\u3000", "(kicad_sch (wire (pts (xy a b))))", "(kicad_sch\n(wire (pts (xy 1))))", "(kicad_sch (wire (pts (xy 1e999 0) (xy 1 0))))",
            "(kicad_sch (wire (pts (xy nan 0))))", "(kicad_sch (wire (pts (xy 1e306 0))))", "(kicad_sch (label x (at 1e305 0)) (label y (at 1e304 0)))", "(kicad_sch (property (a) (b)))\n(x)",
            "(kicad_sch)\n\nx", '(kicad_sch (version "a\n\n") (version 2)\n(wire (pts (xy', '(kicad_sch(text"a"b"c"))', "(kicad_sch (label a) (label b (at 0)) (no_connect) (no_connect (at 9 9)))")),
        *((sch, None, pieces("(kicad_sch\n", ("(a ", depth), (")", depth), ")")) for depth in (100, 101, 2000)), (sch, None, pieces('(kicad_sch\n(text "', ('\\"', 200_000))),
        (pcb, pieces("(kicad_pcb ", ("(a ", 100), ("\n)", 100), ")"), pieces("(kicad_pcb ", ("(setup ", 100), ("\n)", 100), ")")),
        # The limits of the output.
        *((sch, None, pieces(HEAD, (SYMBOL, count), ")")) for count in (2000, 2001)), (sch, pieces(HEAD, (SYMBOL, 2105), ")"), pieces(HEAD, (SYMBOL.replace("# 0 0", "# 7 0"), 2105), ")")),
        (sch, pieces(HEAD, ("(text # (at 0 0))", 1500), ")"), pieces(HEAD, ("(text a# (at 0 0))", 2100), ")")), (pcb, None, pieces('(kicad_pcb (version 1) (net 1 "N")', (FOOT, 2050), ")")),
        (pcb, pieces('(kicad_pcb (version 1) (net 1 "N")', (FOOT, 2050), ")"), pieces('(kicad_pcb (version 1) (net 1 "X")', (FOOT.replace("# 0", "#.5 0"), 2050), ")")),
        (pcb, pieces('(kicad_pcb (version 1) (net 1 "N")', (FOOT, 45), ")"), pieces('(kicad_pcb (version 1) (net 1 "N")', (FOOT.replace('1 "N"', '1 "O"'), 44), ")")),
        (pcb, None, pieces("(kicad_pcb ", ('(segment (start 0 0) (end 0.15 0.2) (width 0.#) (layer "F.Cu") (net "n#"))', 2100), ("(zone (uuid z#) (net #))", 2100), ")")),
        (sch, None, pieces(HEAD, ("(wire (pts (xy # 0) (xy #.5 0)))", 300), ("(wire (pts (xy 0 #) (xy 400 #)))", 300), ("(wire (pts (xy # #) (xy 0 400)))", 300), ('(label "l#" (at # #))', 400), (SYMBOL, 300), ")")),
    ]
    return [(path, pieces(old) if isinstance(old, str) else old, pieces(new) if isinstance(new, str) else new) for path, old, new in found]


def test_files_are_up_to_date() -> None:
    found = [{"path": path, "old": old, "new": new, "said": kept(said(path, None if old is None else built(old), built(new)))} for path, old, new in pairs()]
    check(DATA / "files.json", found, short=True)


# Whole changes --------------------------------------------------------------

ODD_NAME = b"\xff\xfe[1]*?\\.kicad_sch".decode("utf-8", "surrogateescape")
SMALL = f"(lib_symbols {PARTS[0]})"


def small(*items: str) -> str:
    return schematic(*items).replace(LIBRARY, SMALL)


RECIPE = [
    commit({"a.kicad_sch": small(R1, R2, GROUND, JOIN), "old.kicad_sch": small(R1, R2), "gone.kicad_pcb": board(zone(5)), "x.txt": "1\n", "broken.kicad_sch": "(kicad_sch\n(wire", "link.kicad_sch": "x.txt",
            "sub/b.kicad_pcb": board(footprint("R1", '(net "SDA")'), zone(5)), "old.txt": small(R1, GROUND), "left.kicad_sch": small(R1)}, modes={"link.kicad_sch": "120000"}),
    commit({"a.kicad_sch": small(R1.replace("10k", "1M"), R2, GROUND, JOIN), "old.kicad_sch": None, "b[1].kicad_sch": small(R1.replace("10k", "1M"), R2), "gone.kicad_pcb": None, "x.txt": "2\n",
            "broken.kicad_sch": small(R1), "link.kicad_sch": "other", "old.txt": None, "was.kicad_sch": small(R1, GROUND), ODD_NAME: small(R2), "left.kicad_sch": small(R2),
            ".kicad_sch": small(R1), "lib.kicad_sym": "(x)\n"}, 0, modes={"link.kicad_sch": "120000"}),
    commit({"a.kicad_sch": small(R1.replace("10k", "1M"), R2), ODD_NAME: b"(kicad_sch \xff\xe2\x82(text \xf0\x9f\xa6))", "sub/b.kicad_pcb": "(kicad_pcb\n\n", "b[1].kicad_sch": "x\n"}, 1),
    commit({"x.txt": "3\n"}, 2), commit({"x.txt": "0\n", "a.kicad_sch": small(R2, R1, GROUND, JOIN)}, 0),
    commit({"many.kicad_sch": "(kicad_sch" + "(symbol)" * 2001 + ")"}, 3),
]
VIEWS: list[dict[str, Any]] = [
    {"base": 0, "head": 1}, {"base": 0, "head": 2}, {"base": 0, "head": 2, "since": 1}, {"base": 4, "head": 2, "since": 1}, {"base": 2, "head": 3}, {"base": 1, "head": 0}, {"base": 3, "head": 5},
    {"base": 0, "head": 2, "ignore": ["left*", "sub/**"]}, {"head": 1}, {"head": 2, "only": ["a.kicad_sch", "b[1].kicad_sch", "x.txt"]}, {"base": 3, "head": 3},
]


def test_changes_are_up_to_date(tmp_path: Path) -> None:
    names, found = recipe.build(tmp_path / "r", RECIPE), []
    for which in VIEWS:
        one = kicad.read(view(tmp_path / "r", names, which))
        found.append({"view": which, "touched": [shown(path) for path in one.touched_files], "lines": kept(shown("\n".join(one.lines))), "size": one.size, "left": [shown(path) for path in one.snapshot.touched_files],
                      "ignore": [shown(pattern) for pattern in one.snapshot.ignore], "report": one.report and {
                          "tool": one.report.tool, "files": one.report.files, "state": one.report.state,
                          "messages": [{"tool": message.tool, "path": shown(message.path), "line": message.line, "rule": message.rule, "text": message.text} for message in one.report.messages]}})
    names_of_files = ["a.kicad_sch", "a/b.c.kicad_pcb", ".kicad_sch", "..kicad_sch", "a/...x.kicad_sch", "a..kicad_sch", "a.kicad_sch.", "a.KICAD_SCH", "kicad_sch", "a.kicad_sch/b", "", "a.kicad_sym"]
    check(DATA / "changes.json", {"recipe": RECIPE, "names": names, "changes": found, "described": [[name, kicad.is_described(name)] for name in names_of_files]})


# Numbers and texts ----------------------------------------------------------

NUMBERS = (
    "", " ", "1", "-1", "+1", " 1\n", "\x1c1", "\u20031\x85", "\u0661\u0662.\u0665", "\uff11e\uff12", "\U0001d7d9\U0001d7e3", "1_0", "1__0", "_1", "1_", "1_.5", "1._5", "1.5_5", "1e5", "1E+05", "1e-5", "1e", "e1", "1e+", "1_e5", "1e_5", "1e1_0", "+-1",
    ".", ".5", "5.", "-.5e1", "1.2.3", "0x10", "1p3", "inf", "-Infinity", "+iNf", "infinit", "nan", "-nan", "+NaN", "nan0", "1\x00", "1\x7f", "1 2", "1é", "0", "-0", "-0.0e9", "1e400", "-1e400", "1e-400", "0e999999999999999999999",
    "1e99999999999999999999", "1e-99999999999999999999", "4.9e-324", "2.4703282292062327e-324", "2.4703282292062328e-324", "1.7976931348623157e308", "1.7976931348623159e308", "9007199254740993", "0.1", "0.15", "0.25", "0.35", "2.5", "100000", "999999.5",
    "999999.4", "1000000", "123456.5", "123457.5", "0.0001", "0.00001", "0.000123456789", "1234567", "0." + "0" * 400 + "1e401", "1" * 400, "1" * 400 + "e-390", "0.1" + "0" * 800 + "1")


def rest(value: int) -> float:
    return value % 10007 / 1000


def test_numbers_and_texts_are_up_to_date() -> None:
    def read(text: str) -> list[str] | None:
        try:
            value = float(text)
        except ValueError:
            return None
        return [value.hex(), f"{value:g}", f"{value:.1f}"]

    distances = [math.dist((rest(number * 7919), rest(number * 31)), (rest(number * 104729), rest(number * 5))).hex() for number in range(20_000)]
    edges = [(3e-320, 4e-320), (5e-324, 0.0), (1e308, 1e308), (1e-300, 1e300), (1e-308, 2e-308), (0.0, 0.0), (1.5e308, 1.5e308), (0.15, 0.2), (1e-9, 1.0)]
    texts = ["", "a b", " a\n\tb\x1cc\x85d\u2029 ", "x" * 100, "x" * 101, "x" * 99 + " y", "x" * 100 + " ", "x" * 99 + "  yz", "'", '"', "'\"", "\\'", "\x00\x1f\x7f\x80\xa0\xad\u200b\ue000\uffff\U000e0001", "ä…🦀\ufffd", " " * 300, "\u0301e"]
    check(DATA / "values.json", {
        "numbers": [[text, read(text)] for text in NUMBERS], "distances": hashlib.sha256("\n".join(distances).encode()).hexdigest(),
        "edges": [[x.hex(), y.hex(), math.dist((x, y), (0.0, 0.0)).hex()] for x, y in edges], "texts": [[text, kicad._short(text), repr(text)] for text in texts]})
