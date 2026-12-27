import json
import math
from pathlib import Path

import pytest
from mp_review import corpus, path_safety
from mp_review.cli import main
from mp_review.corpus import run_corpus

FIXTURES = Path(__file__).parent / "fixtures"


def test_reviewed_corpus_checks_geometry_and_selected_fields(tmp_path):
    report = run_corpus(FIXTURES / "corpus.json", tmp_path / "report.json")
    assert report["status"] == "passed"
    assert report["passed"] == 5
    assert report["failed"] == 0
    persisted = json.loads((tmp_path / "report.json").read_text())
    square = persisted["cases"][0]
    assert all(check["passed"] for check in square["assertions"])


def test_expected_value_change_fails_instead_of_snapshotting_actual(tmp_path):
    manifest = json.loads((FIXTURES / "corpus.json").read_text())
    manifest["cases"][0]["expect"]["area_sq_ft"] = 9999
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(manifest))
    # Manifest-relative fixtures must stay relative to the manifest. Copy the small fixture set.
    for name in (
        "square.txt",
        "incomplete.txt",
        "bowtie.json",
        "compound-units.txt",
        "semicircle.json",
    ):
        (tmp_path / name).write_bytes((FIXTURES / name).read_bytes())
    report = run_corpus(changed)
    square = report["cases"][0]
    assert report["status"] == "failed"
    area_check = next(item for item in square["assertions"] if item["assertion"] == "area_sq_ft")
    assert area_check["expected"] == 9999
    assert math.isclose(area_check["actual"], 10000, abs_tol=0.01)
    assert area_check["passed"] is False


def test_bad_case_isolated_and_strict_csv_rejected(tmp_path):
    manifest = {
        "schema_version": "1.0",
        "reviewed_basis": "Reviewed known malformed CSV and square fixture.",
        "cases": [
            {
                "id": "bad-csv",
                "input": {"kind": "csv", "path": "malformed.csv"},
                "expect": {"status": "error", "error_code": ["invalid_input"]},
            },
            {
                "id": "good-square",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"status": "checks_passed", "call_count": 4},
            },
        ],
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest))
    for name in ("malformed.csv", "square.txt"):
        (tmp_path / name).write_bytes((FIXTURES / name).read_bytes())
    report = run_corpus(path)
    assert report["failed"] == 0 and report["passed"] == 2
    assert report["cases"][0]["status"] == "passed"
    assert report["cases"][0]["result"]["status"] == "error"
    assert report["cases"][0]["result"]["errors"][0]["code"] == "invalid_input"
    assert report["cases"][1]["status"] == "passed"


def test_expectation_typo_is_rejected_instead_of_ignored(tmp_path):
    manifest = json.loads((FIXTURES / "corpus.json").read_text())
    manifest["cases"][0]["expect"]["misclosur_ft"] = 0
    path = tmp_path / "typo.json"
    path.write_text(json.dumps(manifest))
    for fixture in FIXTURES.iterdir():
        if fixture.is_file() and fixture.name != "corpus.json":
            (tmp_path / fixture.name).write_bytes(fixture.read_bytes())
    report = run_corpus(path)
    case = report["cases"][0]
    assert report["status"] == "failed"
    assert case["error"]["type"] == "ValueError"
    assert "misclosur_ft" in case["error"]["message"]


def test_empty_selected_call_expectations_are_rejected(tmp_path):
    manifest = {
        "schema_version": "1.0",
        "reviewed_basis": "Reviewed that expectation lists cannot pass vacuously.",
        "cases": [
            {
                "id": "empty",
                "input": {"kind": "text", "path": "missing.txt"},
                "expect": {"selected_calls": []},
            }
        ],
    }
    path = tmp_path / "vacuous.json"
    path.write_text(json.dumps(manifest))
    report = run_corpus(path)
    assert report["status"] == "failed"
    assert "at least one field assertion" in report["cases"][0]["error"]["message"]


def test_empty_corpus_and_unreviewed_manifest_rejected(tmp_path):
    path = tmp_path / "empty.json"
    path.write_text(
        json.dumps({"schema_version": "1.0", "reviewed_basis": "fixture review", "cases": []})
    )
    try:
        run_corpus(path)
    except ValueError as exc:
        assert "must not be empty" in str(exc)
    else:
        raise AssertionError("empty corpus should be rejected")

    path.write_text(json.dumps({"schema_version": "1.0", "cases": [{"id": "x"}]}))
    try:
        run_corpus(path)
    except ValueError as exc:
        assert "reviewed_basis" in str(exc)
    else:
        raise AssertionError("unreviewed manifest should be rejected")


def test_malformed_case_is_isolated(tmp_path):
    manifest = {
        "schema_version": "1.0",
        "reviewed_basis": "Reviewed case schema behavior.",
        "cases": [
            None,
            {
                "id": "good",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"status": "checks_passed", "call_count": 4},
            },
        ],
    }
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(manifest))
    (tmp_path / "square.txt").write_bytes((FIXTURES / "square.txt").read_bytes())
    report = run_corpus(path)
    assert report["failed"] == 1 and report["passed"] == 1
    assert report["cases"][0]["error"]["message"] == "case must be an object"
    assert report["cases"][1]["status"] == "passed"


def test_cli_corpus_exit_codes_and_structured_manifest_error(tmp_path, monkeypatch, capsys):
    success_manifest = FIXTURES / "corpus.json"
    monkeypatch.setattr("sys.argv", ["metes-review", "corpus", str(success_manifest)])
    try:
        main()
    except SystemExit as exc:
        assert exc.code == 0
    else:
        raise AssertionError("successful corpus must exit zero")
    assert json.loads(capsys.readouterr().out)["status"] == "passed"

    failed_data = json.loads(success_manifest.read_text())
    failed_data["cases"][0]["expect"]["area_sq_ft"] = 9999
    failed_manifest = tmp_path / "failed.json"
    failed_manifest.write_text(json.dumps(failed_data))
    for fixture in FIXTURES.iterdir():
        if fixture.is_file() and fixture.name != "corpus.json":
            (tmp_path / fixture.name).write_bytes(fixture.read_bytes())
    monkeypatch.setattr("sys.argv", ["metes-review", "corpus", str(failed_manifest)])
    try:
        main()
    except SystemExit as exc:
        assert exc.code == 1
    else:
        raise AssertionError("failed corpus must exit one")
    assert json.loads(capsys.readouterr().out)["status"] == "failed"

    bad_manifest = tmp_path / "bad.json"
    bad_manifest.write_text("{}")
    monkeypatch.setattr("sys.argv", ["metes-review", "corpus", str(bad_manifest)])
    try:
        main()
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("malformed manifest must exit two")
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["errors"][0]["code"] == "invalid_manifest"


def test_corpus_rejects_malformed_manifest_case_fields_and_missing_selected_calls(tmp_path):
    # Non-object manifest fails top-level validation
    non_obj = tmp_path / "non_obj.json"
    non_obj.write_text("[]")
    with pytest.raises(ValueError, match="manifest must be an object"):
        run_corpus(non_obj)

    (tmp_path / "square.txt").write_bytes((FIXTURES / "square.txt").read_bytes())

    manifest = {
        "schema_version": "1.0",
        "reviewed_basis": "Edge-case validation coverage.",
        "cases": [
            {
                "id": "unknown-case-key",
                "extra": 1,
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"status": "checks_passed"},
            },
            {
                "id": "missing-expect",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {},
            },
            {
                "id": "only-tolerance",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"numeric_tolerance": 0.01},
            },
            {
                "id": "non-list-selected-calls",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"selected_calls": "bad"},
            },
            {
                "id": "bad-tolerance",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"status": "checks_passed", "numeric_tolerance": -1},
            },
            {
                "id": "empty-selected-entry",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"selected_calls": [{}]},
            },
            {
                "id": "unknown-selected-field",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"selected_calls": [{"nonexistent_field": 1}]},
            },
            {
                "id": "unsupported-kind",
                "input": {"kind": "pdf", "path": "square.txt"},
                "expect": {"status": "checks_passed"},
            },
            {
                "id": "missing-file",
                "input": {"kind": "text", "path": "absent.txt"},
                "expect": {"status": "checks_passed"},
            },
            {
                "id": "suffix-mismatch",
                "input": {"kind": "json", "path": "square.txt"},
                "expect": {"status": "checks_passed"},
            },
            {
                "id": "bool-mismatch-and-missing-call",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {
                    "selected_calls": [
                        {"is_tie_in": 0},  # int 0 vs bool False -> must fail!
                        {"course": 2},
                        {"course": 3},
                        {"course": 4},
                        {"distance_ft": 100.0, "direction_text": "extra"},  # index 4 missing
                    ]
                },
            },
        ],
    }
    manifest_file = tmp_path / "edge.json"
    manifest_file.write_text(json.dumps(manifest))
    report = run_corpus(manifest_file)
    assert report["status"] == "failed"
    assert report["passed"] == 0 and report["failed"] == len(manifest["cases"])

    by_id = {c["id"]: c for c in report["cases"]}
    assert "unknown case keys" in by_id["unknown-case-key"]["error"]["message"]
    assert "explicit expectations" in by_id["missing-expect"]["error"]["message"]
    assert "at least one assertion" in by_id["only-tolerance"]["error"]["message"]
    assert "must be a list" in by_id["non-list-selected-calls"]["error"]["message"]
    assert "non-negative finite" in by_id["bad-tolerance"]["error"]["message"]
    assert "non-empty object" in by_id["empty-selected-entry"]["error"]["message"]
    assert "unknown selected call fields" in by_id["unknown-selected-field"]["error"]["message"]
    assert "unsupported input kind" in by_id["unsupported-kind"]["error"]["message"]
    assert by_id["missing-file"]["error"]["type"] == "FileNotFoundError"
    assert "requires one of" in by_id["suffix-mismatch"]["error"]["message"]

    assertions = {a["assertion"]: a for a in by_id["bool-mismatch-and-missing-call"]["assertions"]}
    assert assertions["calls[0].is_tie_in"]["passed"] is False
    assert assertions["calls[4].distance_ft"]["actual"] == "<missing call>"
    assert assertions["calls[4].distance_ft"]["passed"] is False
    assert assertions["calls[4].direction_text"]["tolerance"] is None


def _square_manifest(tmp_path: Path, outside_path: str) -> Path:
    manifest = {
        "schema_version": "1.0",
        "reviewed_basis": "Reviewed containment cases.",
        "cases": [
            {
                "id": "outside",
                "input": {"kind": "text", "path": outside_path},
                "expect": {"status": "checks_passed"},
            },
            {
                "id": "local",
                "input": {"kind": "text", "path": "square.txt"},
                "expect": {"status": "checks_passed", "call_count": 4},
            },
        ],
    }
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "square.txt").write_bytes((FIXTURES / "square.txt").read_bytes())
    (tmp_path / "outside.txt").write_bytes((FIXTURES / "square.txt").read_bytes())
    (fixtures / "linked.txt").symlink_to(tmp_path / "outside.txt")
    path = fixtures / "manifest.json"
    path.write_text(json.dumps(manifest))
    return path


@pytest.mark.parametrize("outside_path", ["../outside.txt", "linked.txt"])
def test_manifest_input_outside_its_directory_fails_only_that_case(tmp_path, outside_path):
    report = run_corpus(_square_manifest(tmp_path, outside_path))
    by_id = {case["id"]: case for case in report["cases"]}
    assert by_id["outside"]["status"] == "failed"
    assert "result" not in by_id["outside"]
    assert by_id["local"]["status"] == "passed"


def test_corpus_report_refuses_an_existing_file_or_symlink(tmp_path):
    existing = tmp_path / "report.json"
    existing.write_bytes(b"keep")
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_bytes(b"sentinel")
    link = tmp_path / "link.json"
    link.symlink_to(sentinel)
    for dest in (existing, link):
        with pytest.raises(ValueError, match="already exists"):
            run_corpus(FIXTURES / "corpus.json", dest)
    assert existing.read_bytes() == b"keep"
    assert sentinel.read_bytes() == b"sentinel"


def test_corpus_report_refuses_a_symlinked_ancestor(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "alias").symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        run_corpus(FIXTURES / "corpus.json", tmp_path / "alias" / "report.json")
    assert list(real.iterdir()) == []


def test_corpus_input_swapped_for_a_symlink_after_validation_is_not_read(tmp_path, monkeypatch):
    manifest = _square_manifest(tmp_path, "square.txt")
    target = manifest.parent / "square.txt"
    real_require = path_safety.require_safe_file

    def swap_after_validation(path, *args, **kwargs):
        validated = real_require(path, *args, **kwargs)
        target.unlink()
        target.symlink_to(tmp_path / "outside.txt")
        return validated

    monkeypatch.setattr(path_safety, "require_safe_file", swap_after_validation)
    monkeypatch.setattr(corpus, "require_safe_file", swap_after_validation, raising=False)
    first = run_corpus(manifest)["cases"][0]
    assert target.is_symlink()
    assert first["status"] == "failed"
    assert "result" not in first
    assert "symlink refused" in first["error"]["message"]
