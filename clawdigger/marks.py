"""Small drawings of the web page: marks, filled layers for a severity, and bars for everything that advances.

What is done is solid, and what is still to come is dashed. The policy of the page allows no inline styles, so all
widths are attributes of SVG. Nothing here takes a text, so nothing here can carry one of a stranger.
"""

from __future__ import annotations

from collections.abc import Iterable

#: From the lightest to the heaviest. As many of the four layers are filled.
LAYERS = {"low": 1, "medium": 2, "high": 3, "critical": 4}
#: Up to so many parts are drawn one by one.
SINGLE = 40


def _mark(shape: str, size: int = 16) -> str:
    return (f'<svg class="mark" width="{size}" height="{size}" viewBox="0 0 16 16" fill="none" stroke="currentColor" '
            f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{shape}</svg>')


_RING = '<circle cx="8" cy="8" r="6.5"/>'
ALERT = _mark(f'{_RING}<path d="M8 4.5v4M8 11.3v.1"/>')
CLOCK = _mark(f'{_RING}<path d="M8 4.5V8l2.5 1.5"/>')
CROSS = _mark('<path d="M3.5 3.5l9 9M12.5 3.5l-9 9"/>')
FILE = _mark('<path d="M4 2h5l3 3v9H4zM9 2v3h3"/>')
INFO = _mark(f'{_RING}<path d="M8 7.3v4M8 4.6v.1"/>', 20)
LOCK = _mark('<rect x="3" y="7" width="10" height="7"/><path d="M5 7V5a3 3 0 0 1 6 0v2"/>')
OFFERED = _mark('<circle cx="8" cy="8" r="6" stroke-dasharray="2.5 2.5"/>')
OUT = _mark('<path d="M6 3h7v7M13 3 4 12"/>', 12)
PAUSE = _mark('<path d="M5.5 3v10M10.5 3v10"/>')
TICK = _mark('<path d="M2.5 8.5l3.5 3.5 7.5-8"/>')
#: The claws in the tunnel, next to the name.
BRAND = ('<svg class="mark" width="28" height="28" viewBox="0 0 28 28" fill="none" stroke-width="2.4" aria-hidden="true">'
         '<path class="arch" d="M3 24V14a11 11 0 0 1 22 0v10"/>'
         '<path class="claws" d="M10 11l-2 12M15 9l-2.4 15M20 11l-2.4 12" stroke-linecap="round"/></svg>')


def layers(severity: str) -> str:
    """How heavy a finding is, without a colour. It always stands beside the word."""
    filled = LAYERS.get(severity, 0)
    return ('<svg class="mark" width="14" height="15" viewBox="0 0 14 15" fill="currentColor" aria-hidden="true">'
            + "".join(f'<rect y="{4 * row}" width="14" height="3"/>' if row < filled else
                      f'<rect y="{4 * row + 1}" width="14" height="1" opacity=".5"/>' for row in range(4)) + "</svg>")


def tunnel(share: float, hard: bool = False) -> str:
    """A limit: ``share`` from 0 to 1 is used. A soft one ends in a dashed wall, a hard one in a solid one."""
    return (f'<div class="tunnel" aria-hidden="true">{_dug([(0, 100 * min(1.0, max(0.0, share)))])}'
            f'<span class="wall{" hard" if hard else ""}"></span></div>')


def parts(done: int, total: int) -> str:
    """How many parts are done. Many of them become one piece."""
    if not total:
        return ""
    each = 100 / total
    pieces = [(number * each, each - 0.3) for number in range(done)] if total <= SINGLE else [(0, done * each)]
    return f'<div class="tunnel closed" aria-hidden="true">{_dug(pieces)}</div>'


def _dug(pieces: Iterable[tuple[float, float]]) -> str:
    """Start and width in percent."""
    return ('<svg class="dug" width="100%" height="100%">'
            + "".join(f'<rect x="{start:.2f}%" width="{width:.2f}%" height="100%"/>' for start, width in pieces) + "</svg>")
