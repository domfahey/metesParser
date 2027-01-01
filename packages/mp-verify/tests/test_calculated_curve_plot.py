"""Plots and dashboards draw the curve verification placed by closure, marked as calculated."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mp_models import DeedCall
from mp_models.dashboard import DashboardBundle
from mp_models.plot import PlotPrimitive
from mp_models.plot_request import PlotCall, PlotRequest, PreparedPlot
from mp_verify import verify_closure
from mp_verify.dashboard import calculate_dashboard
from mp_verify.plot import prepare_plot, validate_prepared_plot

FIXTURE = Path(__file__).resolve().parents[2] / "mp-review/tests/fixtures/dashboard-absolute.json"
CARDINAL_ONLY = "incomplete bearing - cardinal only"


def lot(rear: float = 104.19, side: float = 10.0) -> list[DeedCall]:
    """Return a curve square to two side lines, with a straight rear line."""
    curve = DeedCall(
        course=1,
        direction_text="eastwardly",
        distance_ft=69.81,
        arc_length_ft=69.81,
        radius_ft=200.0,
        curve_dir="right",
        notes=CARDINAL_ONLY,
        is_indefinite=True,
    )
    lines = [(2, side, 100.0), (3, 270.0, rear), (4, 180.0 - side, 100.0)]
    return [
        curve,
        *(
            DeedCall(
                course=course,
                direction_text="stated",
                bearing_azimuth_deg_from_north=azimuth,
                distance_ft=distance,
            )
            for course, azimuth, distance in lines
        ),
    ]


def plot(calls: list[DeedCall]) -> PreparedPlot:
    return prepare_plot(
        PlotRequest(
            title="Lot",
            calls=tuple(PlotCall(id=f"c{c.course}", call=c) for c in calls),
        )
    )


def dashboard(calls: list[DeedCall]):
    data = json.loads(FIXTURE.read_text())
    occurrence = data["calculations"][0]["occurrence_id"]
    template = next(c for c in data["calls"] if c["occurrence_id"] == occurrence)
    data["calls"] = [c for c in data["calls"] if c["occurrence_id"] != occurrence] + [
        {**template, "id": f"c{c.course}", "call": c.model_dump(mode="json")} for c in calls
    ]
    data["evidence"], data["scenarios"] = [], []
    return calculate_dashboard(DashboardBundle.model_validate(data))


def test_plot_draws_the_whole_lot_with_the_verified_area() -> None:
    calls = lot()
    geometry = plot(calls).geometry
    result = verify_closure(calls)

    assert geometry.completeness == "complete" and not geometry.unresolved
    assert [p.kind for p in geometry.primitives] == ["arc", "line", "line", "line"]
    assert geometry.misclosure_ft == pytest.approx(result.misclosure_ft, abs=1e-6)
    assert geometry.area_sq_ft == pytest.approx(result.area_sq_ft, abs=0.1)
    assert geometry.perimeter_ft == pytest.approx(result.perimeter_ft)


def test_drawn_curve_is_marked_as_calculated_and_the_call_is_unchanged() -> None:
    prepared = plot(lot())
    arc, *lines = prepared.geometry.primitives
    assert arc.calculated_chord_azimuth_deg == pytest.approx(90.0)
    assert all(line.calculated_chord_azimuth_deg is None for line in lines)
    (reason,) = prepared.geometry.reasons
    assert reason.startswith("c1: ") and "not stated in the deed" in reason
    call = prepared.request.calls[0].call
    assert call is not None and call.chord_bearing is None
    assert call.bearing_azimuth_deg_from_north is None
    assert validate_prepared_plot(prepared) == prepared


def test_stated_courses_serialize_as_before() -> None:
    line = plot(lot()[1:]).geometry.primitives[0]
    assert "calculated_chord_azimuth_deg" not in line.model_dump(mode="json")
    assert PlotPrimitive.model_validate(line.model_dump(mode="json")) == line


def test_a_line_cannot_carry_a_calculated_chord() -> None:
    with pytest.raises(ValueError, match="calculated chord"):
        PlotPrimitive(
            kind="line",
            call_id="c1",
            start=(0, 0),
            end=(1, 0),
            length_ft=1,
            calculated_chord_azimuth_deg=90,
        )


@pytest.mark.parametrize("calls", [lot(rear=104.29), lot(rear=69.46, side=0.0)])
def test_curve_verification_does_not_place_is_not_drawn(calls: list[DeedCall]) -> None:
    geometry = plot(calls).geometry
    assert not geometry.primitives and not geometry.reasons
    assert geometry.completeness == "unresolved"


def test_tie_course_does_not_stop_the_curve_being_drawn() -> None:
    tie = DeedCall(
        course=9,
        direction_text="tie",
        bearing_azimuth_deg_from_north=45.0,
        distance_ft=50.0,
        is_tie_in=True,
    )
    assert plot([tie, *lot()]).geometry.completeness == "complete"


def test_unknown_source_call_keeps_the_curve_unresolved() -> None:
    records = [PlotCall(id=f"c{c.course}", call=c) for c in lot()]
    records[2] = PlotCall(id="c3", call=None)
    geometry = prepare_plot(PlotRequest(title="Lot", calls=tuple(records))).geometry
    assert not geometry.primitives


def test_dashboard_analyzes_the_verified_lot() -> None:
    prepared = dashboard(lot())
    result = prepared.calculations[0]
    assert result.engine_verified
    assert result.geometry_status == "analyzed"
    assert len(result.courses) == 4
    assert result.courses[0].local_azimuth_deg == pytest.approx(80.0, abs=0.001)
    assert any("not stated in the deed" in warning for warning in result.warnings)
    assert prepared.plots.geometries[0].completeness == "complete"


def test_dashboard_leaves_an_unplaced_curve_blocked() -> None:
    result = dashboard(lot(rear=104.29)).calculations[0]
    assert not result.engine_verified and result.geometry_status == "blocked"
