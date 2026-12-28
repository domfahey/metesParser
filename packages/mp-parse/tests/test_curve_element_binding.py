"""Curve elements are read in bounded time and from the curve the course runs along."""

import time

import pytest
from mp_parse.calls import extract_calls, extract_curve_info
from mp_verify.closure import verify_closure

# North, a curve right through 90 degrees (radius 90 ft), east, south, west: it closes
# only with that direction and radius.
CURVE = "along a curve to the right having a radius of 90 feet"
ARC = "an arc length of 141.37167 feet"
PARCEL = (
    "BEGINNING at a pin; thence N 0°00'00\" E 100.00 feet; "
    f"thence N 0°00'00\" E {CURVE}, a central angle of 90°, {ARC}; "
    "thence N 90°00'00\" E 100.00 feet; thence S 0°00'00\" E 190.00 feet; "
    "thence N 90°00'00\" W 190.00 feet to the point of beginning."
)
NEXT_CURVE = " to the beginning of {article} curve to the right having a radius of 90 feet"


def _curve_call(parcel):
    """Return the parcel's curve course and whether the parcel verifies."""
    calls, _ = extract_calls(parcel, strict=False, skipped_courses=[])
    assert len(calls) == 5
    return calls[1], verify_closure(calls).is_fully_verified()


def test_parcel_with_its_own_curve_verifies():
    call, verified = _curve_call(PARCEL)
    assert (call.curve_dir, call.radius_ft) == ("right", pytest.approx(90.0))
    assert verified


@pytest.mark.parametrize(
    ("wording", "direction", "radius"),
    [
        (
            "turning to the right, along a curve to the left having a radius of 90 feet",
            "left",
            90.0,
        ),
        (
            "leaving a curve having a radius of 90 feet, along a curve to the right having a "
            "radius of 45 feet",
            "right",
            45.0,
        ),
    ],
)
def test_earlier_curve_element_never_replaces_the_curve_being_run(wording, direction, radius):
    call, verified = _curve_call(PARCEL.replace(CURVE, wording))
    assert (call.curve_dir, call.radius_ft) == (direction, pytest.approx(radius))
    assert not verified


@pytest.mark.parametrize("article", ["a", "the", "said", "another"])
@pytest.mark.parametrize(
    ("wording", "direction", "radius"),
    [
        ("along a curve turning to the left with a radius of 90 feet", "left", 90.0),
        ("having a radius of 45 feet along a curve to the right", "right", 45.0),
    ],
)
def test_next_curve_at_the_endpoint_never_replaces_the_curve_being_run(
    wording, direction, radius, article
):
    parcel = PARCEL.replace(CURVE, wording).replace(ARC, ARC + NEXT_CURVE.format(article=article))
    call, verified = _curve_call(parcel)
    assert (call.curve_dir, call.radius_ft) == (direction, pytest.approx(radius))
    assert not verified


@pytest.mark.parametrize(
    "clause",
    [
        "curve to the right radius of 1 feet ",
        "curve to the right, central angle as shown, ",
        "leaving a curve radius of 1 feet along a curve to the right ",
        "to the beginning of the curve to the right ",
    ],
)
def test_repeated_incomplete_curve_clauses_are_read_in_bounded_time(clause):
    started = time.perf_counter()
    extract_curve_info(clause * 200 + "x")
    assert time.perf_counter() - started < 1.0
