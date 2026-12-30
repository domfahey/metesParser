"""The monolith never restores a bearing that the package check removed."""

from metesparser.bearing_converter import BearingConverter
from metesparser.call_extractor import CallExtractor

DEED = (
    "BEGINNING at a pin; THENCE N 45o E 100 feet to a pin; THENCE due East 100 feet; "
    "THENCE due South 100 feet; THENCE due West 100 feet to the POINT OF BEGINNING."
)


def test_removed_bearing_stays_removed() -> None:
    call = CallExtractor.extract_calls(DEED)[0]
    assert call.bearing_azimuth_deg_from_north is None
    assert "bearing not accounted for: " in (call.notes or "")
    assert BearingConverter.enrich_call_with_azimuth(call) == call
    enriched = CallExtractor.enrich_calls_with_azimuths([call])
    assert enriched[0].bearing_azimuth_deg_from_north is None
    supplied = call.model_copy(update={"bearing_quadrant": "N 45° E"})
    assert BearingConverter.enrich_call_with_azimuth(supplied).bearing_azimuth_deg_from_north == 45
