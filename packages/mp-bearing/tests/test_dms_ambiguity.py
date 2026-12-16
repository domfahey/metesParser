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
        # Four or more decimals: 46.1631 is 46°16'31" packed but 46.1631° decimal.
        ("46.1631", True),
        ("45.5000", True),
        ("45.7500", True),
        ("45.0001", True),
        ("46.16315", True),
        # Whole degrees read the same either way, at any of these precisions.
        ("45.0000", False),
        ("45.00000", False),
        # One and three decimals are never DD.MM[SS], even when zero.
        ("45.0", True),
        ("45.000", True),
        ("45", False),
    ],
)
def test_packed_and_decimal_readings_that_differ_are_ambiguous(value, ambiguous):
    assert is_ambiguous_packed_dms(value) is ambiguous


@pytest.mark.parametrize(
    "quadrant",
    [
        "N 45.50° E",
        "South 12.25° West",
        "N0.30°E",
        "N 45.75° E",
        "N 46.1631° E",
        "South 12.3018° West",
        "N12.3018°E",
        "N 45.7500° E",
    ],
)
def test_structured_decimal_degree_quadrant_is_rejected(quadrant):
    with pytest.raises(ValueError, match="Ambiguous packed DMS"):
        structured_quadrant_to_azimuth(quadrant)


@pytest.mark.parametrize(
    ("quadrant", "azimuth"),
    [("N 45.00° E", 45.0), ("S 00.00° W", 180.0), ("N 45.0000° E", 45.0)],
)
def test_structured_unambiguous_packed_quadrant_still_reads(quadrant, azimuth):
    assert structured_quadrant_to_azimuth(quadrant) == pytest.approx(azimuth)
