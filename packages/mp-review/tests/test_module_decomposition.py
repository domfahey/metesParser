"""Regression tests for decomposing mp_review god modules into cohesive submodules."""

from __future__ import annotations

import ast
import importlib
import subprocess
import sys
from pathlib import Path

import pytest
from mp_models.dashboard import DashboardBundle
from mp_models.delivery import DeliveryLayer, DeliveryRequest
from mp_models.revisions import revision_template

MP_REVIEW_SRC = Path(__file__).resolve().parents[1] / "src" / "mp_review"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

SUBMODULES = (
    "mp_review.artifact_inspect_io",
    "mp_review.artifact_inspect_stages",
    "mp_review.artifact_inspect_bundles",
    "mp_review.delivery_geojson",
    "mp_review.delivery_prepare",
    "mp_review.revision_structured",
    "mp_review.revision_import",
    "mp_review.revision_store",
)


@pytest.mark.parametrize("module_name", SUBMODULES)
def test_submodules_import_cleanly_in_isolation(module_name: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Failed importing {module_name}: {proc.stderr}"


def test_decomposed_modules_are_below_line_budget() -> None:
    for filename in (
        "artifact_inspect.py",
        "delivery.py",
        "revisions.py",
        "artifact_inspect_io.py",
        "artifact_inspect_stages.py",
        "artifact_inspect_bundles.py",
        "delivery_geojson.py",
        "delivery_prepare.py",
        "revision_structured.py",
        "revision_import.py",
        "revision_store.py",
    ):
        path = MP_REVIEW_SRC / filename
        assert path.is_file(), f"Missing module {path}"
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 850, f"{filename} has {line_count} lines (expected <= 850)"


def test_decomposed_module_import_graph_is_acyclic() -> None:
    targets = {
        "artifact_inspect",
        "artifact_inspect_io",
        "artifact_inspect_stages",
        "artifact_inspect_bundles",
        "delivery",
        "delivery_geojson",
        "delivery_prepare",
        "revisions",
        "revision_structured",
        "revision_import",
        "revision_store",
    }
    edges: dict[str, set[str]] = {name: set() for name in targets}
    for name in targets:
        path = MP_REVIEW_SRC / f"{name}.py"
        if not path.is_file():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
                dep = node.module.split(".", 1)[0]
                if dep in targets and dep != name:
                    edges[name].add(dep)

    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str) -> None:
        assert node not in visiting, f"Circular import involving {node}"
        if node in visited:
            return
        visiting.add(node)
        for dep in edges[node]:
            dfs(dep)
        visiting.remove(node)
        visited.add(node)

    for name in targets:
        dfs(name)


def test_public_and_private_reexports_preserved() -> None:
    artifact_inspect = importlib.import_module("mp_review.artifact_inspect")
    delivery = importlib.import_module("mp_review.delivery")
    revisions = importlib.import_module("mp_review.revisions")

    for name in (
        "STAGES",
        "KNOWN",
        "LIMITATIONS",
        "_STATUS_RANK",
        "_escalate_status",
        "_sha",
        "_Issue",
        "_Inspector",
        "inspect_artifacts",
    ):
        assert hasattr(artifact_inspect, name), f"Missing artifact_inspect.{name}"

    for name in (
        "prepare_delivery",
        "publish_delivery",
        "load_delivery",
        "replay_delivery",
        "DeliveryReplay",
        "DeliveryReplayIncomplete",
        "_recorded_plots",
        "_scale",
        "_prepare",
        "_software_versions",
        "_ring_area",
        "_orient_rfc7946",
        "_OUTSIDE_AREA",
        "_GEOJSON_UNAVAILABLE",
        "_UNAVAILABLE_CODES",
        "_GeoJSONArea",
        "_GeoJSONUnavailable",
        "_geojson_context",
        "_required_geojson",
        "_geojson_omissions",
        "_recorded_geojson_omissions",
        "_geojson_area",
        "_geojson_omitted",
        "_geojson",
        "_components",
        "_already_published",
        "_STAGING_PREFIX",
        "_LEGACY_NAMES",
        "_TEMP_LOOKALIKE",
        "_id_tag",
        "_staging_pattern",
        "_make_staging",
        "_clear_legacy_incomplete",
        "_fsync_directory",
        "_clear_stale_publishes",
        "_COORDINATES_NOT_VERIFIED",
        "_COORDINATES_HOST_LIMITED",
        "_load_package_artifact",
        "_replay_delivery",
        "_GEOJSON_COORD_TOL_DEG",
        "_coords_close",
        "_rings_closed",
        "_geojson_matches_within_tolerance",
        "_grids_installed",
        "_recorded_area",
        "_check_recorded_geojson",
    ):
        assert hasattr(delivery, name), f"Missing delivery.{name}"

    for name in (
        "_number",
        "_angle",
        "_quadrant_text",
        "_distance",
        "_structured_call",
        "_supported_geometry",
        "_step_tangent",
        "_prepare_calls",
        "_validate_identities",
        "_parse_corridor_request",
        "_corridor_identity",
        "_validate_corridor_inventory",
        "_prepare_corridors",
        "_plots",
        "_comparisons",
        "_parse_revision_envelope",
        "import_revision",
        "_write_once",
        "_revision_payload",
        "_prepared_revision_payload",
        "_artifacts",
        "publish_revision",
        "load_revision_with_bytes",
        "load_revision",
    ):
        assert hasattr(revisions, name), f"Missing revisions.{name}"


def test_submodule_smoke_matches_facade_outputs(tmp_path: Path) -> None:
    from mp_review import (
        artifact_inspect,
        artifact_inspect_io,
        delivery,
        delivery_geojson,
        delivery_prepare,
        revision_store,
        revision_structured,
        revisions,
    )

    # artifact_inspect_io smoke
    assert artifact_inspect_io._sha(b"abc") == artifact_inspect._sha(b"abc")
    node = {"status": "present_valid"}
    artifact_inspect_io._escalate_status(node, "stale")
    assert node["status"] == "stale"

    # revision_structured + revision_store smoke
    assert revision_structured._number("12.5", "distance_ft") == revisions._number(
        "12.5", "distance_ft"
    )
    assert revision_structured._quadrant_text(45.0) == revisions._quadrant_text(45.0)

    bundle = DashboardBundle.model_validate_json(
        (FIXTURES / "dashboard-absolute.json").read_text(encoding="utf-8")
    )
    rev = revision_template(bundle, revision_id="smoke-rev")
    rev_store = tmp_path / "revs"
    pub = revisions.publish_revision(bundle, rev, rev_store)
    assert pub["save_state"] == "published"
    loaded_facade, rev_bytes_f, man_bytes_f = revisions.load_revision_with_bytes(
        bundle, rev_store / "smoke-rev"
    )
    loaded_sub, rev_bytes_s, man_bytes_s = revision_store.load_revision_with_bytes(
        bundle, rev_store / "smoke-rev"
    )
    assert loaded_sub == loaded_facade
    assert rev_bytes_s == rev_bytes_f
    assert man_bytes_s == man_bytes_f

    # delivery_prepare + delivery_geojson smoke
    assert delivery_prepare._scale("us_survey_ft", "international_ft") == delivery._scale(
        "us_survey_ft", "international_ft"
    )
    ring = [[0.0, 0.0], [0.0, 1.0], [1.0, 1.0], [1.0, 0.0], [0.0, 0.0]]
    geom_sub = {"type": "Polygon", "coordinates": [list(ring)]}
    geom_fac = {"type": "Polygon", "coordinates": [list(ring)]}
    delivery_geojson._orient_rfc7946(geom_sub)
    delivery._orient_rfc7946(geom_fac)
    assert geom_sub == geom_fac

    req = DeliveryRequest(
        id="smoke-pkg",
        baseline=rev.baseline,
        revision_id="smoke-rev",
        revision_generation=0,
        geometry="scenario",
        coordinate_mode="local",
        units="unknown_ft",
        formats=("svg",),
        layers=(
            DeliveryLayer(
                id=bundle.calculations[0].id,
                kind="calculation",
                visible=True,
                opacity=1.0,
                required=True,
            ),
        ),
    )
    snap_facade = delivery.prepare_delivery(bundle, rev_store / "smoke-rev", req)
    snap_sub, _ = delivery_prepare._prepare(bundle, rev_store / "smoke-rev", req)
    assert snap_sub == snap_facade
