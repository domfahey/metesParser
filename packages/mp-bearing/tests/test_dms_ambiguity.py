"""Packed DD.MMSS values that could also be decimal degrees are never converted."""

import pytest
from mp_bearing.dms import is_ambiguous_packed_dms, structured_quadrant_to_azimuth


@pytest.mark.parametrize(
    ("value", "ambiguous"),
    [
        ("45.5", True),
        ("45.125", True),
        # Two decimals: 45.50 is 45°50' packed but 45.5° decimal.
        ("45.50", True),
        ("45.01", True),
        ("45.59", True),
        # Both readings agree when the minutes are zero.
        ("45.00", False),
        # Sixty or more cannot be minutes, so these can only be decimal degrees.
        ("45.60", True),
        ("45.75", True),
        # Four or more decimals keep the packed DD.MMSS reading (bug #43).
        ("46.1631", False),
        ("45.0000", False),
    ],
)
def test_packed_and_decimal_readings_that_differ_are_ambiguous(value, ambiguous):
    assert is_ambiguous_packed_dms(value) is ambiguous


@pytest.mark.parametrize("quadrant", ["N 45.50° E", "South 12.25° West", "N0.30°E", "N 45.75° E"])
def test_structured_two_decimal_quadrant_is_rejected(quadrant):
    with pytest.raises(ValueError, match="Ambiguous packed DMS"):
        structured_quadrant_to_azimuth(quadrant)


@pytest.mark.parametrize(
    ("quadrant", "azimuth"),
    [("N 45.00° E", 45.0), ("S 00.00° W", 180.0), ("N 46.1631° E", 46.275277777)],
)
def test_structured_unambiguous_packed_quadrant_still_reads(quadrant, azimuth):
    assert structured_quadrant_to_azimuth(quadrant) == pytest.approx(azimuth)
