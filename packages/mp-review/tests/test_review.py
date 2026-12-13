import hashlib
import json

import pytest
from mp_review import review_text, verify_file

SQUARE = """BEGINNING at an iron pin; THENCE N 0° E 100 feet;
THENCE N 90° E 100 feet; THENCE S 0° E 100 feet;
THENCE N 90° W 100 feet to the point of beginning."""


def test_square_artifacts_and_provenance(tmp_path):
    result = review_text(SQUARE, output_dir=tmp_path / "out")
    assert result["status"] == "checks_passed"
    assert result["input"]["sha256"] == hashlib.sha256(SQUARE.encode()).hexdigest()
    assert (tmp_path / "out/source.txt").read_text() == SQUARE
    assert (tmp_path / "out/calls_verified.csv").exists()
    audit = json.loads((tmp_path / "out/audit.json").read_text())
    assert audit["provider"] is None and audit["model"] is None


@pytest.mark.parametrize("value", ["100-1/2", "100-\n1/2", "100- \r\n\t1/2"])
def test_fraction_wrap_does_not_change_verified_area_or_export(tmp_path, value):
    source = SQUARE.replace("100 feet", f"{value} feet")
    output = tmp_path / "out"

    result = review_text(source, output_dir=output)

    assert result["status"] == "checks_passed"
    assert result["verification"]["area_sq_ft"] == pytest.approx(10100.25)
    assert (output / "calls_verified.csv").is_file()


@pytest.mark.parametrize(
    ("distance", "feet"),
    [
        ("for 100.\r\n50 feet", 100.50),
        ("a distance of about 100.\r\n50 feet", 100.50),
        ("along said line 100.\r\n50 feet", 100.50),
        ("a distance of 1,\n200 feet", 1200),
        ("a distance of 300,\n07 feet", 300.07),
        ("for 1, \r\n\t200.50 feet", 1200.50),
    ],
)
def test_number_wrap_preserves_verified_area_and_original_excerpt(tmp_path, distance, feet):
    source = SQUARE.replace("100 feet", distance)
    output = tmp_path / "out"

    result = review_text(source, output_dir=output)

    assert result["status"] == "checks_passed"
    assert result["verification"]["area_sq_ft"] == pytest.approx(feet**2)
    assert [call["distance_ft"] for call in result["calls"]] == [feet] * 4
    assert verify_file(output / "calls_verified.csv")["verification"][
        "area_sq_ft"
    ] == pytest.approx(feet**2)
    audit = json.loads((output / "audit.json").read_text())
    assert all(distance in entry["source_excerpt"] for entry in audit["call_audits"])


@pytest.mark.parametrize(
    "distance",
    [
        "along the line of Smith 100.\n50 feet",
        "along the line of Smith 100,\n50 feet",
        "for 1,\n23 feet",
        "a distance of 1,\n200.50.25 feet",
    ],
)
def test_ambiguous_number_wrap_cannot_make_a_verified_square(tmp_path, distance):
    source = SQUARE.replace("100 feet", distance)
    output = tmp_path / "out"

    result = review_text(source, output_dir=output)

    assert result["status"] != "checks_passed"
    assert not (output / "calls_verified.csv").exists()


def test_wrapped_minus_sign_never_creates_a_verified_positive_length(tmp_path):
    source = SQUARE.replace("100 feet", "-\n100 feet")
    output = tmp_path / "out"

    result = review_text(source, output_dir=output)

    assert result["status"] != "checks_passed"
    assert not (output / "calls_verified.csv").exists()


def test_audit_excerpt_and_wording_are_verbatim_in_review_artifacts(tmp_path):
    excerpt = "North 0 degrees East 100 feet along the R/W\r\n of Smith Road to an IPF"
    source = SQUARE.replace("N 0° E 100 feet", excerpt)
    output = tmp_path / "out"

    result = review_text(source, output_dir=output)

    assert result["status"] == "checks_passed"
    assert result["calls"][0]["along"] == "the R/W\r\n of Smith Road"
    assert result["calls"][0]["to"] == "an IPF"
    audit = json.loads((output / "audit.json").read_text())
    recorded_source = (output / "source.txt").read_bytes().decode("utf-8")
    assert recorded_source == source
    assert audit["call_audits"][0]["source_excerpt"] == excerpt
    assert all(entry["source_excerpt"] in recorded_source for entry in audit["call_audits"])


def test_existing_output_refused(tmp_path):
    result = review_text(SQUARE, output_dir=tmp_path)
    assert result["status"] == "error"
    assert result["errors"][0]["code"] == "output_exists"
    assert not list(tmp_path.iterdir())


def test_incomplete_bearing_never_verified(tmp_path):
    result = review_text("THENCE southwesterly 100 feet;", output_dir=tmp_path / "out")
    assert result["status"] != "checks_passed"
    assert all(c["bearing_azimuth_deg_from_north"] is None for c in result["calls"])
    assert not (tmp_path / "out/calls_verified.csv").exists()


def test_bad_json_fail_closed(tmp_path):
    source = tmp_path / "bad.json"
    source.write_text('[{"course":1,"distance_ft":100}, {"course":"oops"}]')
    result = verify_file(source)
    assert result["status"] == "error"
    assert result["calls"] == []


def test_html_escaped(tmp_path):
    review_text("<script>alert(1)</script>" + SQUARE, output_dir=tmp_path / "out")
    html = (tmp_path / "out/review.html").read_text()
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_poc_tie_in_not_part_of_boundary():
    text = (
        "COMMENCING at a stone; THENCE N 0° E 50 feet to the POINT OF BEGINNING; "
        + SQUARE.split("; ", 1)[1]
    )
    result = review_text(text)
    assert result["status"] == "checks_passed"
    assert result["calls"][0]["is_tie_in"] is True
    assert len(result["calls"]) == 5


def test_strict_csv_bad_row_never_partial(tmp_path):
    review_text(SQUARE, output_dir=tmp_path / "initial")
    path = tmp_path / "initial/calls.csv"
    with path.open("a") as handle:
        handle.write("bad,row\n")
    result = verify_file(path)
    assert result["status"] == "error"
    assert result["calls"] == []


def test_cli_one_json_and_status(tmp_path):
    import os
    import subprocess
    import sys

    source = tmp_path / "square.txt"
    source.write_text(SQUARE)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "mp_review",
            "review",
            str(source),
            "--output-dir",
            str(tmp_path / "out"),
        ],
        capture_output=True,
        text=True,
        env=os.environ.copy(),
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["status"] == "checks_passed"
    assert len(completed.stdout.splitlines()) == 1


def test_supplied_area_kept_through_export(tmp_path):
    result = review_text(SQUARE, stated_area_sq_ft=10000, output_dir=tmp_path / "out")
    assert result["status"] == "checks_passed", result["errors"]
    audit = json.loads((tmp_path / "out/audit.json").read_text())
    assert audit["legal_description"]["stated_area_sq_ft"] == 10000


def test_area_mismatch_no_verified_artifact(tmp_path):
    result = review_text(SQUARE, stated_area_sq_ft=50000, output_dir=tmp_path / "out")
    assert result["status"] == "needs_review"
    assert not (tmp_path / "out/calls_verified.csv").exists()


def test_field_audits_capture_excerpts_and_checks(tmp_path):
    review_text(SQUARE, output_dir=tmp_path / "out")
    audit = json.loads((tmp_path / "out/audit.json").read_text())
    assert len(audit["call_audits"]) == 4
    assert audit["call_audits"][0]["source_excerpt"]
    assert audit["call_audits"][0]["transformations"]
    assert audit["verification_audit"]["checks"]
    assert audit["extraction_record"] is None


def test_multiple_parcels_fail_closed(tmp_path):
    result = review_text(
        "Parcel A: " + SQUARE + "\nParcel B: " + SQUARE, output_dir=tmp_path / "out"
    )
    assert result["status"] == "error"
    assert result["errors"][0]["code"] == "invalid_input"
    assert not (tmp_path / "out/calls_verified.csv").exists()


def test_invalid_utf8_original_bytes_preserved(tmp_path):
    from mp_review import review_file

    source = tmp_path / "bad.txt"
    source.write_bytes(b"\xff\xfeN 0 E 100 feet")
    result = review_file(source, output_dir=tmp_path / "out")
    assert result["status"] == "error"
    assert (tmp_path / "out/source.txt").read_bytes() == source.read_bytes()
    assert result["input"]["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
