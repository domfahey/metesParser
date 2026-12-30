"""The monolith facade reads curve tangents as the packages do (ADR 0012)."""

import pytest
from mp_parse import extract_calls

from metesparser import CallExtractor

CURVE = (
    "along a curve to the right with a radius of 100 feet, an arc length of 50 feet, "
    "chord bearing N 60°00'00\" E, chord distance 49.48 feet"
)
TAIL = (
    "; THENCE S 0°00'00.0000\" E 150.0000 feet; THENCE N 90°00'00.0000\" W 42.8509 feet; "
    "THENCE N 0°00'00.0000\" E 125.2600 feet to the point of beginning."
)


@pytest.mark.parametrize(
    ("first_course", "azimuth"),
    [
        (f"S 10*30' W {CURVE}", None),
        (f"{CURVE}, N 10°00' E", None),
        (f"N 45°40'33.80\" E {CURVE}, S 95°30'00\" W", None),
        (f"{CURVE}, convex to N 45°40' E", None),
        (f"{CURVE}, radius point N 10°00' E", None),
        (f"N 45.0000° E {CURVE}", 45.0),
        (f"{CURVE}, the tangent of which is N 45°40' E", 45 + 40 / 60),
    ],
)
def test_monolith_and_package_agree_on_curve_tangent(first_course, azimuth):
    text = f"BEGINNING at a pin; THENCE {first_course}{TAIL}"
    package_calls, _tracts = extract_calls(text)
    monolith_calls = CallExtractor.extract_calls(text)
    for calls in (package_calls, monolith_calls):
        assert len(calls) == 4
        assert calls[0].bearing_azimuth_deg_from_north == (
            None if azimuth is None else pytest.approx(azimuth)
        )
        assert ("tangent bearing not read: " in (calls[0].notes or "")) is (azimuth is None)
