"""U+02B9 and U+02BA (modifier-letter primes) are minute and second marks."""

import pytest
from mp_bearing import bearing_to_azimuth, dms, parse_quadrant_bearing


@pytest.mark.parametrize(
    ("text", "azimuth"),
    [
        ("N 45°30ʹ E", 45.5),
        ("N 45°30ʹ15ʺ E", 45.5 + 15 / 3600),
        ("S 45°30ʹ15ʺ W", 225.5 + 15 / 3600),
    ],
)
def test_quadrant_bearings_with_modifier_primes_convert(text, azimuth):
    assert bearing_to_azimuth(text) == pytest.approx(azimuth)
    assert parse_quadrant_bearing(text) is not None
    assert dms.structured_quadrant_to_azimuth(text) == pytest.approx(azimuth)


@pytest.mark.parametrize("text", ["N 45°60ʹ E", "N 45°30ʹ60ʺ E"])
def test_out_of_range_components_with_modifier_primes_stay_unread(text):
    assert bearing_to_azimuth(text) is None


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        (dms.MARKED_DMS_BEARING, "N 45°30ʹ15ʺ E"),
        (dms.MARKED_DMS_BEARING, "N 45°30ʹ15ʹʹ E"),
        (dms.MARKED_DMS_BEARING, "North 45 degrees 30ʹ East"),
        (dms.HYPHEN_MARKED_DMS_BEARING, "N 45-30ʹ-15ʺ E"),
    ],
)
def test_marked_forms_accept_modifier_primes(pattern, text):
    match = pattern.fullmatch(text)
    assert match is not None
    assert match.group(3) == "30"
