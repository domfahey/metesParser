"""A stated tangent the parser cannot read blocks a curve its chord could still place."""

import math

import pytest
from mp_export import calls_to_csv, csv_to_calls, export_verified_csv
from mp_models import DeedCall
from mp_parse import extract_calls
from mp_verify import verify_closure

CURVE = (
    "along a curve to the right with a radius of 100 feet, an arc length of 50 feet, "
    "chord bearing N 60°00'00\" E, chord distance 49.48 feet"
)


def _quadrant(dx: float, dy: float) -> str:
    angle = math.degrees(math.atan2(abs(dx), abs(dy)))
    minutes, seconds = divmod(round(angle * 3600, 4), 60)
    degrees, minutes = divmod(minutes, 60)
    return (
        f"{'N' if dy >= 0 else 'S'} {int(degrees)}°{int(minutes):02d}'{seconds:07.4f}\" "
        f"{'E' if dx >= 0 else 'W'}"
    )


def _closed_deed(first_course: str) -> str:
    """The curve's chord and three straight courses close, whatever the tangent says."""
    x, y = 49.48 * math.sin(math.radians(60)), 49.48 * math.cos(math.radians(60))
    corners = [(x, y), (x, y - 150), (0.0, y - 150), (0.0, 0.0)]
    lines = "".join(
        f"; THENCE {_quadrant(b[0] - a[0], b[1] - a[1])} {math.dist(a, b):.4f} feet"
        for a, b in zip(corners, corners[1:], strict=False)
    )
    return f"BEGINNING at a pin; THENCE {first_course}{lines} to the point of beginning."


def _calls(first_course: str) -> list[DeedCall]:
    calls, _tracts = extract_calls(_closed_deed(first_course))
    return calls


@pytest.mark.parametrize(
    "tangent",
    [
        # Packed DMS or decimal degrees (ADR 0008, ADR 0009).
        "S 10.3000° W",
        "S 10.30° W",
        "S 10.5° W",
        # Out of range, or a form no bearing pattern reads.
        "S 95°30'00\" W",
        "S 95-30-00 W",
        "S 10°75'00\" W",
        "South 95 degrees 30 minutes West",
        "S10.3000° W",
        "S 10.5 deg W",
    ],
)
@pytest.mark.parametrize("placement", ["before", "after"])
def test_unreadable_stated_tangent_blocks_verified_export(tmp_path, tangent, placement):
    course = (
        f"{tangent} {CURVE}" if placement == "before" else f"{CURVE}, tangent bearing {tangent}"
    )
    calls = _calls(course)
    assert calls[0].bearing_azimuth_deg_from_north is None
    result = verify_closure(calls)
    assert not result.is_fully_verified()
    assert any(warning.startswith("Course 1: ") for warning in result.warnings)
    with pytest.raises(ValueError):
        export_verified_csv(calls, result, str(tmp_path / "parcel.csv"))


@pytest.mark.parametrize("tangent", ["S 10.3000° W", "S 95°30'00\" W"])
def test_unreadable_tangent_still_blocks_after_a_csv_round_trip(tmp_path, tangent):
    path = tmp_path / "calls.csv"
    calls_to_csv(_calls(f"{tangent} {CURVE}"), str(path))
    assert not verify_closure(csv_to_calls(str(path))).is_fully_verified()


def test_unreadable_tangent_is_kept_verbatim_in_the_notes():
    call = _calls(f"S 95°30'00\" W {CURVE}")[0]
    assert "tangent bearing not read: 'S 95°30\\'00\" W'" in (call.notes or "")


def test_curve_that_states_no_tangent_still_verifies_by_its_chord():
    calls = _calls(CURVE)
    assert "not read" not in (calls[0].notes or "")
    assert verify_closure(calls).is_fully_verified()


@pytest.mark.parametrize(
    "wording",
    [
        "along Lot N 12-3 E and",
        "along the South 10 feet of the West lot and",
        "along Route N 9-1 E and",
    ],
)
def test_identifiers_and_widths_are_not_unread_tangents(wording):
    assert "not read" not in (_calls(f"{wording} {CURVE}")[0].notes or "")


@pytest.mark.parametrize("tangent", ["S 10.3000° W", "S 95°30'00\" W"])
def test_supplied_azimuth_resolves_an_unread_tangent(tangent):
    calls = _calls(f"{tangent} {CURVE}")
    # Right curve, 50 ft arc on a 100 ft radius: tangent = chord - half the sweep.
    azimuth = 60 - math.degrees(50 / 100) / 2
    calls[0] = calls[0].model_copy(update={"bearing_azimuth_deg_from_north": azimuth})
    warnings = verify_closure(calls).warnings
    assert not any("not read" in w or "ambiguous" in w for w in warnings)


@pytest.mark.parametrize("quadrant", ["S 10.3000° W", "S 95°30'00\" W"])
def test_structured_unread_tangent_blocks_a_chord_placed_curve(quadrant):
    calls = _calls(CURVE)
    calls[0] = calls[0].model_copy(update={"bearing_quadrant": quadrant})
    assert not verify_closure(calls).is_fully_verified()
