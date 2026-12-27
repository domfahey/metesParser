"""Which curve a course runs along when its text names more than one."""

from __future__ import annotations

import re
from bisect import bisect_left

from .units import LENGTH_NUMBER, LENGTH_UNIT

# One curve-word spelling (curve/curved/curving) shared by every curve gate.
CURVE_WORD = r"curv(?:e|ed|ing)"
_LABEL_WINDOW = 64

# "leaving a curve having a radius of 90 feet, along a curve to the right having ...": the
# first curve is the previous course's. The curve left behind must be the direct object,
# and the new one must state its own direction or radius ("along said curve" does not).
_LEFT_BEHIND_CURVE = re.compile(
    r"\b(?:(?:leaving|departing|quitting)(?:\s+from)?|from)\s+"
    r"(?:(?!(?:with|by|on|along|via|in|to|and|through|thence|which|having|radius|chord|tangent"
    rf"|cent(?:er|re)|middle)\b)[\w-]+\s+){{0,6}}?{CURVE_WORD}\b",
    re.IGNORECASE,
)
_TURN = r"(?:to|towards?)\s+the\s+(?:left|right)\b"
_NEW_CURVE = re.compile(
    r"\b(?:(?:along|on|upon|following|around|by|entering|into|onto|with)\s+(?:the\s+arc\s+of\s+)?"
    rf"(?:an?|another|(?P<the>the))\s+(?:[\w-]+\s+){{0,3}}?{CURVE_WORD}"
    rf"(?:\s+{_TURN}|\s*,?\s*(?:having|with|whose|of|radius)\b)|(?:curving|turning)\s+{_TURN})",
    re.IGNORECASE,
)


def without_curve_left_behind(text: str) -> str:
    """Remove each curve the course leaves before it runs along a new one.

    "The curve" is a new one after "leaving a curve", but after "from the beginning of a
    curve" it is the curve already described.
    """
    curves = list(_NEW_CURVE.finditer(text))
    after_leaving = [curve.start() for curve in curves]
    after_from = [curve.start() for curve in curves if curve.group("the") is None]
    pieces: list[str] = []
    position = 0
    for left in _LEFT_BEHIND_CURVE.finditer(text):
        new_starts = after_from if left.group().lower().startswith("from") else after_leaving
        following = bisect_left(new_starts, left.end())
        if following == len(new_starts):
            continue
        if left.start() >= position:
            pieces.append(text[position : left.start()])
            position = new_starts[following]
    return "".join(pieces) + text[position:]


# "to the beginning of a curve to the left", "to a point on a curve": the next course's curve.
_BEFORE_NEXT_CURVE = re.compile(
    r"\b(?:(?:beginning|start|commencement|point|p\.?c\.?)\s+(?:of|on|in)\s+(?:(?:an?|another)\s+)?"
    r"|to\s+(?:an?|another)\s+)(?:(?:non-?tangent|tangent|circular|compound|reverse|simple)\s+)?$",
    re.IGNORECASE,
)
_CURVE_MENTION = re.compile(rf"\b{CURVE_WORD}\b", re.IGNORECASE)
_CURVE_DIRECTION = re.compile(
    rf"\b(?:(?P<curve>{CURVE_WORD})|turning)\s+(?:to|towards?)\s+the\s+(?P<side>left|right)\b",
    re.IGNORECASE,
)
_STATED_RADIUS = re.compile(
    rf"radius\s+(?:of\s+)?({LENGTH_NUMBER})\s*({LENGTH_UNIT})?", re.IGNORECASE
)


def _is_next_curve(text: str, start: int) -> bool:
    """Return True when the curve named at ``start`` is only where the course ends."""
    return bool(_BEFORE_NEXT_CURVE.search(text, max(0, start - _LABEL_WINDOW), start))


def course_curve_direction(text: str) -> re.Match[str] | None:
    """Return the direction of the curve being run.

    The curve's own direction outranks a "turning to the right" beside it; the direction
    of the curve the course ends on is used only when no other is stated.
    """

    def _rank(match: re.Match[str]) -> int:
        if match.group("curve") is None:
            return 1
        return 2 if _is_next_curve(text, match.start()) else 0

    return min(_CURVE_DIRECTION.finditer(text), key=_rank, default=None)


def course_curve_radius(text: str, direction: re.Match[str] | None) -> re.Match[str] | None:
    """Return the radius of the curve being run: stated after its direction, else before.

    A radius stated for the curve the course ends on is never this curve's.
    """
    radii = list(_STATED_RADIUS.finditer(text))
    if direction is None:
        return radii[0] if radii else None
    end = next(
        (
            curve.start()
            for curve in _CURVE_MENTION.finditer(text, direction.end())
            if _is_next_curve(text, curve.start())
        ),
        len(text),
    )
    after = (radius for radius in radii if direction.start() <= radius.start() < end)
    before = (radius for radius in radii if radius.start() < direction.start())
    return next(after, None) or next(before, None)
