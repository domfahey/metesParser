"""Review deliveries carry a calculated curve bearing beside the deed's blank one."""

import json
from pathlib import Path
from runpy import run_path

from mp_review.delivery import load_delivery, publish_delivery

TESTS = Path(__file__).resolve().parent
PACKAGES = TESTS.parents[1]
_placed_case = run_path(str(TESTS / "test_delivery_store.py"))["_placed_case"]
_lot = run_path(str(PACKAGES / "mp-verify/tests/test_calculated_curve_plot.py"))["lot"]


def test_every_format_marks_the_curve_as_calculated(tmp_path):
    bundle, revision, request = _placed_case(tmp_path, calls=_lot())
    result = publish_delivery(bundle, revision, request, tmp_path / "deliveries")
    assert result["status"] == "needs_review", result

    directory = tmp_path / "deliveries" / request.id
    features = json.loads((directory / "drawing.geojson").read_text())["features"]
    courses = [f["properties"] for f in features if f["properties"].get("call_id")]
    marked = [c for c in courses if "calculated_chord_azimuth_deg" in c]
    (curve,) = marked
    assert len(courses) >= 4
    assert abs(curve["calculated_chord_azimuth_deg"] - 90) < 1e-6
    assert curve["original_recorded_bearing_deg"] is None
    assert curve["selected_bearing_deg"] is None
    assert "not stated in the deed" in (directory / "drawing.svg").read_text()
    assert "calculated_chord_azimuth_deg" in (directory / "drawing.dxf").read_text()
    # Replay recomputes the snapshot and compares it with the published one.
    snapshot = load_delivery(bundle, revision, directory)
    assert any(
        p.calculated_chord_azimuth_deg is not None for i in snapshot.items for p in i.primitives
    )
