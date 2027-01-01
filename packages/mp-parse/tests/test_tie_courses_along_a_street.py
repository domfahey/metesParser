"""Courses announced as leading to the beginning point are ties, however they are announced."""

from __future__ import annotations

import pytest
from mp_parse import extract_calls
from mp_verify import verify_closure

TIES = (
    "(a) North 47 degrees 06 minutes 30 seconds West, 148.00 feet to a point; thence (b) along a "
    "curve bearing to the right in a northeasterly direction having a radius of 29.00 feet an arc "
    "distance of 43.56 feet to a point; thence (c) North 42 degrees 53 minutes 30 seconds East, "
    "10.00 feet to the point and place of beginning and running; thence\n\n"
)
BOUNDARY = (
    "(1) Along the side of Gull Cove North 42 degrees 53 minutes 30 seconds East, 24.00 feet to a "
    "point; thence\n\n(2) South 47 degrees 06 minutes 30 seconds East 98.93 feet to a point; "
    "thence\n\n(3) South 42 degrees 53 minutes 30 seconds West 24.00 feet to a point; thence\n\n"
    "(4) North 47 degrees 06 minutes 30 seconds West 98.93 feet to the point and place of "
    "BEGINNING."
)


@pytest.mark.parametrize(
    "announced",
    [
        "the following three courses along the southeasterly side of Gull Cove from a point",
        "the following three courses from a point",
        "the following three courses and distances along the side of Gull Cove from a point",
        "the following courses along the southeasterly side of Gull Cove from a point",
        "the following three courses and distances from a point",
    ],
)
def test_announced_courses_are_ties_and_the_lot_verifies(announced: str) -> None:
    text = (
        f"BEGINNING at a point in the side of Gull Cove said point being {announced} of a curve "
        f"which forms its intersection with Arbegast Drive, {TIES}{BOUNDARY}"
    )
    calls, _ = extract_calls(text, strict=True)
    assert [c.is_tie_in for c in calls] == [True] * 3 + [False] * 4
    assert calls[0].distance_ft == 148.0
    result = verify_closure(calls)
    assert result.is_fully_verified()
    assert result.area_sq_ft == pytest.approx(24.0 * 98.93)


@pytest.mark.parametrize(
    "opening",
    [
        "BEGINNING at a point in the side of Gull Cove; thence the following four courses:\n\n",
        "BEGINNING at a point, the lot being the following four courses along lands now or "
        "formerly of Smith; from a survey by Jones; thence\n\n",
    ],
)
def test_boundary_courses_are_not_taken_for_ties(opening: str) -> None:
    calls, _ = extract_calls(opening + BOUNDARY, strict=False)
    assert calls and not any(c.is_tie_in for c in calls)
