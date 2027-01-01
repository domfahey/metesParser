"""Left/right is read from "a curve bearing to the right" and "curving Northwesterly to the left"."""

import pytest
from mp_parse import extract_calls, extract_single_call

REST = "with a radius of 200.00 feet, an arc distance of 60.00 feet to a point"


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize(
    "turn",
    [
        "along a curve bearing to the {}",
        "Eastwardly, along the curved line of Farmdale Drive, along a curve bearing to the {}",
        "along a curve bearing to the {} in a northeasterly direction",
        "along a curve bearing Northeasterly to the {}",
        "along a curve bending to the {}",
        "along a curve turning to the {}",
        "along a curve running towards the {}",
        "Curving Northwesterly to the {}",
        "Curving northwestwardly to the {}",
        "Along the same curving Southerly to the {}",
        "along a curve\nbearing to the {}",
    ],
)
def test_turn_is_read(turn: str, side: str) -> None:
    call = extract_single_call(f"{turn.format(side)} {REST}", 1)
    assert call is not None
    assert (call.curve_dir, call.radius_ft, call.arc_length_ft) == (side, 200.0, 60.0)
    assert call.bearing_azimuth_deg_from_north is None


def test_turn_with_a_central_angle_is_read() -> None:
    call = extract_single_call(
        "along a curve bearing to the left having a radius of 200.00 feet, a central angle of "
        "17°11'19\", an arc distance of 60.00 feet to a point",
        1,
    )
    assert call is not None
    assert (call.curve_dir, call.radius_ft) == ("left", 200.0)
    assert call.delta_deg == pytest.approx(17.1886, abs=1e-3)


def test_the_first_curve_named_gives_the_turn() -> None:
    call = extract_single_call(
        f"along a curve bearing to the right {REST} of a curve to the left", 1
    )
    assert call is not None
    assert call.curve_dir == "right"


@pytest.mark.parametrize(
    "turn",
    [
        "along the curve to the right of way line of Main Street",
        "along the curve to the right-of-way line of Main Street",
        "along a curve bearing Northerly to the right of way line of Main Street",
        "along a curve bearing Northerly",
        "Curving Southeastwardly,",
    ],
)
def test_right_of_way_or_no_side_is_not_a_turn(turn: str) -> None:
    with pytest.raises(ValueError, match="left/right"):
        extract_single_call(f"{turn} {REST}", 1)


def test_deed_keeps_its_curve_course() -> None:
    skipped = []
    calls, _ = extract_calls(
        "BEGINNING at a pin; thence N 0° E 100 feet to a pin; thence Curving Northwesterly to the "
        "left with a radius of 2814.93 feet, an arc distance of 27.15 feet; thence S 0° E 100 feet "
        "to the point of beginning.",
        strict=False,
        skipped_courses=skipped,
    )
    assert skipped == []
    assert [c.curve_dir for c in calls] == [None, "left", None]
