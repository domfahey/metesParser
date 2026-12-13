"""Verification evidence survives the review and compatibility export entry points."""

import json
import math

import pytest
from mp_export import csv_to_calls, export_verified_csv
from mp_export.csv_writer import calls_to_csv
from mp_models import DeedCall
from mp_parse import extract_calls
from mp_review.api import review_file, review_text
from mp_verify import verify_closure

from metesparser import cli
from metesparser.closure_checker import ClosureChecker
from metesparser.csv_builder import CSVBuilder


def _parcel(curve):
    return (
        f"BEGINNING at a point; THENCE {curve}; THENCE S 0° E 100 feet; "
        "THENCE N 90° W 100 feet to the point of beginning."
    )


def _square(second="N 90° E 100 feet"):
    return (
        f"BEGINNING at a post; THENCE N 0° E 100 feet; THENCE {second}; "
        "THENCE S 0° E 100 feet; THENCE N 90° W 100 feet to the point of beginning."
    )


@pytest.mark.parametrize("phrase", ["the same\nline of Smith", "continu-\ning along Smith"])
def test_verbatim_continuing_line_blocks_export_after_csv_round_trip(tmp_path, phrase):
    calls, _ = extract_calls(_square(second=f"along {phrase} N 90° E 100 feet"), strict=True)
    assert phrase in calls[1].along
    original = tmp_path / "calls.csv"
    calls_to_csv(calls, str(original))
    loaded = csv_to_calls(str(original))
    assert loaded[1].along == calls[1].along

    for candidate in (calls, loaded):
        result = verify_closure(candidate)
        parallelism = next(check for check in result.checks if check.name == "parallelism")
        assert parallelism.status == "failed"
        with pytest.raises(ValueError):
            export_verified_csv(candidate, result, str(tmp_path / "parcel.csv"))


@pytest.mark.parametrize(
    "bearing",
    [
        "S 00.0000° E",
        "S 00.00° West",
        "S 0-00' E",
        "S 0°00'00'' E",
        "South 0 degrees, 00 minutes and 00 seconds East",
        "South 0deg. 00 minutes, and 00 seconds East",
        "S 0 - 00 - 00 E",
        "S 0˚ E",
        "S 0d 00 E",
        "S 0d. 00 E",
        "South 0d. 00' 00'' East",
    ],
)
def test_parser_recognized_south_blocks_numeric_north_after_csv_round_trip(tmp_path, bearing):
    parsed, _ = extract_calls(f"THENCE {bearing} 100 feet to a pin.", strict=True)
    assert parsed[0].bearing_azimuth_deg_from_north == 180
    calls, _ = extract_calls(_square(), strict=True)
    calls[0] = calls[0].model_copy(update={"bearing_quadrant": bearing, "direction_text": bearing})
    original = tmp_path / "calls.csv"
    calls_to_csv(calls, str(original))
    loaded = csv_to_calls(str(original))
    assert loaded[0].bearing_quadrant == bearing

    for candidate in (calls, loaded):
        result = verify_closure(candidate)
        assert any("quadrant" in warning and "disagrees" in warning for warning in result.warnings)
        with pytest.raises(ValueError):
            export_verified_csv(candidate, result, str(tmp_path / "parcel.csv"))


@pytest.mark.parametrize(
    "curve, problem",
    [
        (
            "Northwesterly along a non-tangent curve to the right having a radius of 100 feet, "
            "central angle of 90 degrees, the radial line bears N 90° E",
            "indefinite call",
        ),
        (
            "N 0° E along a curve to the right having a radius of 100 feet, central angle of "
            "90 degrees, the radius point bears N 90° E 200 feet",
            "radius conflict",
        ),
        (
            "N 0° E along a curve to the right having a radius of 100 feet, central angle of "
            "90 degrees, the chord bears N 91° E",
            "chord bearing not read",
        ),
    ],
)
def test_unresolved_curve_requires_review_in_text_json_csv_and_monolith(tmp_path, curve, problem):
    output = tmp_path / "original"
    text = review_text(_parcel(curve), output_dir=output)
    original_csv = output / "calls.csv"
    reports = [
        (text, output),
        (review_file(output / "calls.json", output_dir=tmp_path / "json"), tmp_path / "json"),
        (review_file(original_csv, output_dir=tmp_path / "csv"), tmp_path / "csv"),
    ]
    for result, path in reports:
        assert result["status"] == "needs_review"
        assert any(problem in warning for warning in result["verification"]["warnings"])
        assert not (path / "calls_verified.csv").exists()

    monolith_calls = CSVBuilder.csv_to_calls(str(original_csv))
    monolith_result = ClosureChecker.verify_closure(monolith_calls)
    assert not monolith_result.is_fully_verified()
    assert any(problem in warning for warning in monolith_result.warnings)
    if problem == "indefinite call":
        assert all(
            result["calls"][0]["bearing_azimuth_deg_from_north"] is None for result, _ in reports
        )
        assert monolith_calls[0].bearing_azimuth_deg_from_north is None


@pytest.mark.parametrize("radial", ["", ", the radius point bears N 90° E 100 feet"])
def test_matching_radius_and_omitted_chord_are_eligible(tmp_path, radial):
    curve = (
        "N 0° E along a curve to the right having a radius of 100 feet, central angle "
        f"of 90 degrees{radial}"
    )
    result = review_text(_parcel(curve), output_dir=tmp_path / "original")
    assert result["status"] == "checks_passed"
    assert (tmp_path / "original" / "calls_verified.csv").is_file()


@pytest.mark.parametrize(
    "distance, arc_length, geometry_verified",
    [(157.08, None, True), (157.08, 157.08, True), (10.0, None, False), (10.0, 157.08, False)],
)
def test_geojson_perimeter_equals_arc_and_line_lengths(
    tmp_path, distance, arc_length, geometry_verified
):
    csv = tmp_path / "curve.csv"
    calls_to_csv(
        [
            DeedCall(
                course=1,
                direction_text="N 0° E",
                bearing_azimuth_deg_from_north=0,
                distance_ft=distance,
                curve_dir="right",
                radius_ft=100,
                delta_deg=90,
                arc_length_ft=arc_length,
            ),
            DeedCall(
                course=2,
                direction_text="South",
                bearing_azimuth_deg_from_north=180,
                distance_ft=100,
            ),
            DeedCall(
                course=3, direction_text="West", bearing_azimuth_deg_from_north=270, distance_ft=100
            ),
        ],
        str(csv),
    )
    cli.export_command(str(csv))
    data = json.loads(csv.with_suffix(".geojson").read_text(encoding="utf-8"))
    courses = [
        f["properties"] for f in data["features"] if f["properties"]["feature_kind"] == "course"
    ]
    assert data["metadata"]["geometry_verified"] is geometry_verified
    assert courses[0]["distance_ft"] == distance
    assert data["metadata"]["perimeter_ft"] == pytest.approx(200 + 50 * math.pi, abs=1e-8)
    assert data["metadata"]["perimeter_ft"] == pytest.approx(
        sum(c["length_ft"] for c in courses), abs=1e-8
    )
