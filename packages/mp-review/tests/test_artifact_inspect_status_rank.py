"""Tests that _Inspector.link() preserves higher-severity artifact status monotonically."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from mp_models.plot import PlotScene
from mp_models.webmap import WebMapRequest
from mp_review.api import review_file
from mp_review.artifact_inspect import inspect_artifacts
from mp_review.compose import compose_map_file
from mp_review.dashboard import dashboard_file
from mp_review.online_map import render_map_file
from mp_review.plot import plot_file

FIXTURES = Path(__file__).parent / "fixtures"
SOURCE_FIXTURES = FIXTURES / "source_handoff"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _wjson(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _nodes(res: dict, kind: str) -> list[dict]:
    return [a for a in res["artifacts"] if a["kind"] == kind]


def _codes(node: dict) -> set[str]:
    return {r["code"] for r in node["reasons"]}


def _rewrite_review_manifest(directory: Path, name: str) -> None:
    manifest_path = directory / "review-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest["artifacts"][name] = _sha((directory / name).read_bytes())
    _wjson(manifest_path, manifest)


def _add_duplicate_selection_candidate(root: Path) -> None:
    sel_path = root / "description-selection.json"
    data = json.loads(sel_path.read_bytes())
    duplicate = dict(data["candidates"][0], id="candidate-duplicate", role="historical")
    data["candidates"].append(duplicate)
    _wjson(sel_path, data)


def _setup_dashboard_source_ref_bundle(tmp_path: Path, *, mode: str) -> Path:
    acq_src = json.loads((SOURCE_FIXTURES / "source-acquisition.json").read_text())
    doc_id = acq_src["sources"][0]["id"]
    doc_sha = acq_src["sources"][0]["sha256"]

    dash_data = json.loads((FIXTURES / "dashboard-absolute.json").read_text())
    dash_data["schema_version"] = "1.1"
    dash_data["documents"][0]["id"] = doc_id
    dash_data["documents"][0]["sha256"] = doc_sha if mode == "ambiguous" else "a" * 64
    for page in dash_data["pages"]:
        page["document_id"] = doc_id

    root = tmp_path / f"dash-{mode}"
    root.mkdir()
    for item in SOURCE_FIXTURES.iterdir():
        if item.is_file() and item.name != "description-selection.json":
            (root / item.name).write_bytes(item.read_bytes())

    if mode == "ambiguous":
        (root / "acq-1").mkdir()
        (root / "acq-2").mkdir()
        raw_acq = (SOURCE_FIXTURES / "source-acquisition.json").read_bytes()
        (root / "acq-1/source-acquisition.json").write_bytes(raw_acq)
        (root / "acq-2/source-acquisition.json").write_bytes(raw_acq)
        (root / "source-acquisition.json").unlink()

    dash_in = tmp_path / f"dash-in-{mode}.json"
    _wjson(dash_in, dash_data)
    assert dashboard_file(dash_in, root / "dash")["status"] == "needs_review"
    return root


def _setup_ambiguous_plot_online_map_bundle(tmp_path: Path) -> Path:
    root = tmp_path / "ambiguous-plot-map"
    root.mkdir()
    calls_src = root / "calls.json"
    _wjson(
        calls_src,
        [
            {
                "course": 1,
                "direction_text": "N 0 E",
                "bearing_azimuth_deg_from_north": 0,
                "distance_ft": 100,
            }
        ],
    )
    assert plot_file(calls_src, root / "plot-1", input_format="calls")["status"] == "needs_review"
    assert plot_file(calls_src, root / "plot-2", input_format="calls")["status"] == "needs_review"

    scene = PlotScene(
        id="grid",
        name="Grid",
        kind="projected",
        crs="EPSG:3857",
        units="m",
    )
    layer_path = tmp_path / "layer.json"
    _wjson(layer_path, {"scenes": [scene.model_dump(mode="json")]})
    assert (
        compose_map_file(root / "plot-1", root / "comp-1", layers=[layer_path])["status"]
        == "needs_review"
    )
    assert (
        render_map_file(
            root / "comp-1/map-input.json",
            root / "map-1",
            online_map=WebMapRequest(scene_id="grid"),
        )["status"]
        == "needs_review"
    )
    # Remove composition so online_map falls back to plot_dependencies across plot-1 and plot-2.
    shutil.rmtree(root / "comp-1")
    return root


@pytest.mark.parametrize("severity", ["present_valid", "stale", "invalid"])
def test_review_ambiguous_source_occurrence_preserves_higher_severity_and_propagates_blocked(
    tmp_path: Path, severity: str
) -> None:
    root = tmp_path / f"review-amb-{severity}"
    shutil.copytree(SOURCE_FIXTURES, root)
    assert (
        review_file(root / "description-a.txt", output_dir=root / "review-a")["status"] != "error"
    )
    # A downstream plot referencing review-a/calls.json preserves calls_sha256 when audit.json is tampered.
    assert (
        plot_file(root / "review-a/calls.json", root / "plot-a", input_format="calls")["status"]
        != "error"
    )
    _add_duplicate_selection_candidate(root)

    audit_path = root / "review-a/audit.json"
    if severity == "stale":
        audit_path.write_bytes(audit_path.read_bytes() + b"\n")
    elif severity == "invalid":
        payload = json.loads(audit_path.read_bytes())
        payload["call_audits"] = []
        _wjson(audit_path, payload)
        _rewrite_review_manifest(root / "review-a", "audit.json")

    res = inspect_artifacts(root, requested_stage="plot")
    review = _nodes(res, "review")[0]
    review_display = _nodes(res, "review_display")[0]
    plot = _nodes(res, "plot")[0]

    assert "ambiguous_source_occurrence" in _codes(review)
    if severity == "present_valid":
        assert review["status"] == "unverifiable"
        assert review_display["status"] == "unverifiable"
        assert "upstream_unverifiable" in _codes(review_display)
        assert plot["status"] == "unverifiable"
        assert "upstream_unverifiable" in _codes(plot)
    else:
        assert review["status"] == severity
        expected_code = "artifact_hash_mismatch" if severity == "stale" else "replay_mismatch"
        assert expected_code in _codes(review)
        assert review_display["status"] == "blocked"
        assert "upstream_invalid" in _codes(review_display)
        assert plot["status"] == "blocked"
        assert "upstream_invalid" in _codes(plot)


@pytest.mark.parametrize("severity", ["present_valid", "stale", "invalid"])
def test_review_unlinked_source_occurrence_preserves_higher_severity_and_propagates_blocked(
    tmp_path: Path, severity: str
) -> None:
    root = tmp_path / f"review-unlinked-{severity}"
    shutil.copytree(SOURCE_FIXTURES, root)
    other_txt = root / "unrelated.txt"
    other_txt.write_text("BEGINNING at a pin; THENCE N 0° E 50 feet;")
    assert review_file(other_txt, output_dir=root / "rev-unrelated")["status"] != "error"
    assert (
        plot_file(root / "rev-unrelated/calls.json", root / "plot-unrelated", input_format="calls")[
            "status"
        ]
        != "error"
    )

    audit_path = root / "rev-unrelated/audit.json"
    if severity == "stale":
        audit_path.write_bytes(audit_path.read_bytes() + b"\n")
    elif severity == "invalid":
        payload = json.loads(audit_path.read_bytes())
        payload["call_audits"] = []
        _wjson(audit_path, payload)
        _rewrite_review_manifest(root / "rev-unrelated", "audit.json")

    res = inspect_artifacts(root, requested_stage="plot")
    review = _nodes(res, "review")[0]
    review_display = _nodes(res, "review_display")[0]
    plot = _nodes(res, "plot")[0]

    assert "unlinked_source_occurrence" in _codes(review)
    if severity == "present_valid":
        assert review["status"] == "unverifiable"
        assert review_display["status"] == "unverifiable"
        assert "upstream_unverifiable" in _codes(review_display)
        assert plot["status"] == "unverifiable"
        assert "upstream_unverifiable" in _codes(plot)
    else:
        assert review["status"] == severity
        expected_code = "artifact_hash_mismatch" if severity == "stale" else "replay_mismatch"
        assert expected_code in _codes(review)
        assert review_display["status"] == "blocked"
        assert "upstream_invalid" in _codes(review_display)
        assert plot["status"] == "blocked"
        assert "upstream_invalid" in _codes(plot)


@pytest.mark.parametrize("mode", ["ambiguous", "unlinked"])
@pytest.mark.parametrize("severity", ["present_valid", "stale", "invalid"])
def test_dashboard_source_ref_linking_preserves_higher_severity_and_propagates_blocked(
    tmp_path: Path, mode: str, severity: str
) -> None:
    from mp_models import canonical_sha256

    root = _setup_dashboard_source_ref_bundle(tmp_path, mode=mode)
    dash_dir = root / "dash"
    expected_link_code = (
        "ambiguous_source_occurrence" if mode == "ambiguous" else "unlinked_source_identity"
    )

    if severity == "stale":
        src_review = dash_dir / "source-review.json"
        data = json.loads(src_review.read_bytes())
        data["documents"] = []
        _wjson(src_review, data)
    elif severity == "invalid":
        calcs_path = dash_dir / "calculations.json"
        calcs = json.loads(calcs_path.read_bytes())
        calcs[0]["misclosure_ft"] = 999.0
        _wjson(calcs_path, calcs)
        manifest_path = dash_dir / "stage-manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["calculation_output_hash"] = canonical_sha256(calcs)
        _wjson(manifest_path, manifest)

    res = inspect_artifacts(root, requested_stage="dashboard")
    calc = _nodes(res, "dashboard_calculations")[0]
    dash_plot = _nodes(res, "dashboard_plot")[0]
    dashboard = _nodes(res, "dashboard")[0]

    assert expected_link_code in _codes(calc)
    if severity == "present_valid":
        assert calc["status"] == "unverifiable"
        assert dash_plot["status"] == "unverifiable"
        assert "upstream_unverifiable" in _codes(dash_plot)
        assert dashboard["status"] == "unverifiable"
        assert "upstream_unverifiable" in _codes(dashboard)
    else:
        assert calc["status"] == severity
        expected_code = "source_review_mismatch" if severity == "stale" else "replay_mismatch"
        assert expected_code in _codes(calc)
        assert dash_plot["status"] == "blocked"
        assert "upstream_invalid" in _codes(dash_plot)
        assert dashboard["status"] == "blocked"
        assert "upstream_invalid" in _codes(dashboard)


@pytest.mark.parametrize("severity", ["present_valid", "stale", "invalid"])
def test_online_map_ambiguous_plot_identity_preserves_higher_severity(
    tmp_path: Path, severity: str
) -> None:
    root = _setup_ambiguous_plot_online_map_bundle(tmp_path)
    map_dir = root / "map-1"

    if severity == "stale":
        html_path = map_dir / "online-map.html"
        html_path.write_bytes(html_path.read_bytes() + b"\n")
    elif severity == "invalid":
        manifest_path = map_dir / "web-map-manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["files"].pop("map-evidence.html")
        _wjson(manifest_path, manifest)

    res = inspect_artifacts(root, requested_stage="render-map")
    online_map = _nodes(res, "online_map")[0]

    assert "ambiguous_plot_identity" in _codes(online_map)
    if severity == "present_valid":
        assert online_map["status"] == "unverifiable"
    else:
        assert online_map["status"] == severity
        expected_code = (
            "artifact_hash_mismatch" if severity == "stale" else "display_file_inventory_mismatch"
        )
        assert expected_code in _codes(online_map)


@pytest.mark.parametrize("severity", ["stale", "invalid"])
def test_plot_ambiguous_source_occurrence_preserves_higher_severity_and_suppresses_command(
    tmp_path: Path, severity: str
) -> None:
    from mp_models import canonical_sha256
    from mp_models.plot_request import PlotRequest
    from mp_verify.plot import prepare_plot

    root = tmp_path / f"plot-amb-{severity}"
    shutil.copytree(SOURCE_FIXTURES, root)
    assert (
        plot_file(root / "description-a.txt", root / "plot-a", input_format="text")["status"]
        != "error"
    )
    _add_duplicate_selection_candidate(root)

    plot_dir = root / "plot-a"
    manifest_path = plot_dir / "plot-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    if severity == "stale":
        manifest["geometry_hash"] = "0" * 64
        _wjson(manifest_path, manifest)
    else:
        req_data = json.loads((plot_dir / "plot-input.json").read_bytes())
        req_data["title"] = "Tampered title"
        prepared = prepare_plot(PlotRequest.model_validate(req_data))
        _wjson(plot_dir / "plot-input.json", prepared.request.model_dump(mode="json"))
        _wjson(plot_dir / "plot-geometry.json", prepared.geometry.model_dump(mode="json"))
        manifest["plot_input_sha256"] = _sha((plot_dir / "plot-input.json").read_bytes())
        manifest["plot_geometry_sha256"] = _sha((plot_dir / "plot-geometry.json").read_bytes())
        manifest["input_hash"] = prepared.input_hash
        manifest["geometry_hash"] = prepared.geometry.geometry_hash
        _wjson(manifest_path, manifest)
        assert canonical_sha256(req_data) != prepared.input_hash

    res = inspect_artifacts(root, requested_stage="plot")
    plot = _nodes(res, "plot")[0]
    plot_display = _nodes(res, "plot_display")[0]

    assert plot["status"] == severity
    assert "ambiguous_source_occurrence" in _codes(plot)
    expected_code = "geometry_hash_mismatch" if severity == "stale" else "replay_mismatch"
    assert expected_code in _codes(plot)
    assert plot_display["status"] == "blocked"
    assert "upstream_invalid" in _codes(plot_display)
    assert res["recommendations"][0]["command"] is None
