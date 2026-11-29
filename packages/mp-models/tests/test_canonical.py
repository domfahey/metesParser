"""Regression tests for canonical JSON/SHA-256 helpers and public cross-package APIs."""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path

import pytest

WORKSPACE_PACKAGES = frozenset(
    {
        "mp_models",
        "mp_bearing",
        "mp_parse",
        "mp_verify",
        "mp_export",
        "mp_review",
        "mp_ocr",
    }
)


def test_canonical_json_and_sha256_compact_utf8_default() -> None:
    from mp_models import canonical_json, canonical_sha256

    payload = {"z": 1, "a": "N 90°00' E", "nested": {"b": [True, None, 2.5]}}
    expected_json = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    assert canonical_json(payload) == expected_json
    assert "°" in canonical_json(payload)
    assert canonical_sha256(payload) == hashlib.sha256(expected_json.encode("utf-8")).hexdigest()


def test_canonical_json_and_sha256_ensure_ascii_true() -> None:
    from mp_models import canonical_json, canonical_sha256

    payload = {"direction_text": "N 90°00' E", "course": 1}
    expected_json = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    assert canonical_json(payload, ensure_ascii=True) == expected_json
    assert "\\u00b0" in canonical_json(payload, ensure_ascii=True)
    assert (
        canonical_sha256(payload, ensure_ascii=True)
        == hashlib.sha256(expected_json.encode("utf-8")).hexdigest()
    )
    assert canonical_sha256(payload, ensure_ascii=True) != canonical_sha256(
        payload, ensure_ascii=False
    )


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
def test_canonical_json_rejects_nonfinite_floats(bad_value: float) -> None:
    from mp_models import canonical_json, canonical_sha256

    with pytest.raises(ValueError):
        canonical_json({"x": bad_value})
    with pytest.raises(ValueError):
        canonical_sha256({"x": bad_value})


def test_strict_model_is_public() -> None:
    from mp_models import StrictModel

    class _Demo(StrictModel):
        flag: bool = False
        name: str

    demo = _Demo(flag="yes", name="  lot 1  ")  # type: ignore[arg-type]
    assert demo.flag is True
    assert demo.name == "lot 1"


def test_ring_candidate_pairs_is_public() -> None:
    from mp_models.plot import ring_candidate_pairs

    square = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0), (0.0, 0.0))
    assert list(ring_candidate_pairs(square)) == []

    bowtie = ((0.0, 0.0), (10.0, 10.0), (10.0, 0.0), (0.0, 10.0), (0.0, 0.0))
    pairs = list(ring_candidate_pairs(bowtie))
    assert pairs == [((0.0, 0.0), (10.0, 10.0), (10.0, 0.0), (0.0, 10.0))]


def test_verify_dashboard_source_data_is_public() -> None:
    from mp_models.dashboard import DashboardBundle
    from mp_verify.dashboard import source_data

    fixture = (
        Path(__file__).resolve().parents[2] / "mp-review/tests/fixtures/dashboard-absolute.json"
    )
    bundle = DashboardBundle.model_validate_json(fixture.read_text(encoding="utf-8"))
    extracted = source_data(bundle)
    assert tuple(extracted.keys()) == (
        "schema_version",
        "documents",
        "pages",
        "parcels",
        "occurrences",
        "calls",
        "evidence",
    )


def test_verify_plot_build_dashboard_geometry_is_public() -> None:
    from mp_models.dashboard import DashboardBundle
    from mp_verify.plot import build_dashboard_geometry

    fixture = (
        Path(__file__).resolve().parents[2] / "mp-review/tests/fixtures/dashboard-absolute.json"
    )
    bundle = DashboardBundle.model_validate_json(fixture.read_text(encoding="utf-8"))
    spec = bundle.calculations[0]
    geometry = build_dashboard_geometry(bundle, spec, None)
    assert geometry.calculation_id == spec.id
    assert geometry.occurrence_id == spec.occurrence_id


def _is_private_name(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def test_no_cross_package_private_imports() -> None:
    root = Path(__file__).resolve().parents[3]
    packages_dir = root / "packages"
    assert packages_dir.is_dir()

    violations: list[str] = []
    for path in sorted(packages_dir.glob("*/src/**/*.py")):
        own_pkg_mod = path.parts[len(packages_dir.parts) :][0].replace("-", "_")
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported_modules: dict[str, str] = {}

        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                target_pkg = node.module.split(".", 1)[0]
                if target_pkg in WORKSPACE_PACKAGES and target_pkg != own_pkg_mod:
                    for alias in node.names:
                        if _is_private_name(alias.name):
                            violations.append(
                                f"{path.relative_to(root)}:{node.lineno}: "
                                f"from {node.module} import {alias.name}"
                            )
                        else:
                            local = alias.asname or alias.name
                            imported_modules[local] = f"{node.module}.{alias.name}"
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    target_pkg = alias.name.split(".", 1)[0]
                    if target_pkg in WORKSPACE_PACKAGES and target_pkg != own_pkg_mod:
                        local = alias.asname or alias.name
                        imported_modules[local] = alias.name

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and _is_private_name(node.attr)
                and isinstance(node.value, ast.Name)
                and node.value.id in imported_modules
            ):
                violations.append(
                    f"{path.relative_to(root)}:{node.lineno}: "
                    f"{imported_modules[node.value.id]}.{node.attr}"
                )

    assert not violations, "Cross-package private imports found:\n" + "\n".join(violations)
