"""Red-green regression tests for revision load TOCTOU hardening and O(N) call preparation."""

from __future__ import annotations

import json
import math
from pathlib import Path

import mp_review.revisions as revisions_mod
import pytest
from mp_models.dashboard import DashboardBundle
from mp_models.plot_request import PlotCall, PlotRequest
from mp_models.revisions import DashboardRevision, revision_template
from mp_review.revision_view import render_revision_file
from mp_review.revisions import (
    _prepare_calls,
    import_revision,
    load_revision,
    publish_revision,
)
from mp_verify.plot import prepare_plot


@pytest.fixture
def bundle() -> DashboardBundle:
    return DashboardBundle.model_validate_json(
        (Path(__file__).parent / "fixtures/dashboard-absolute.json").read_text()
    )


def _structured_line(bearing: str = "90", distance: str = "50", **extra: str) -> dict[str, str]:
    raw = {
        "geometry_type": "line",
        "role": "boundary",
        "orientation": "supplied",
        "bearing_format": "decimal_azimuth",
        "bearing_value": bearing,
        "distance_value": distance,
        "distance_unit": "feet",
    }
    raw.update(extra)
    return raw


def _structured_arc(
    *,
    bearing: str = "0",
    radius: str = "20",
    delta: str = "45",
    curve_dir: str = "right",
    orientation: str = "supplied",
    **extra: str,
) -> dict[str, str]:
    raw = {
        "geometry_type": "circular_arc",
        "role": "boundary",
        "orientation": orientation,
        "bearing_format": "decimal_azimuth",
        "bearing_value": bearing,
        "distance_unit": "feet",
        "radius_value": radius,
        "delta_format": "decimal_degrees",
        "delta_value": delta,
        "curve_dir": curve_dir,
    }
    raw.update(extra)
    return raw


def _reference_ending_tangent(previous: list, foot_definition: str = "unknown_ft") -> float | None:
    """Reference implementation matching original _ending_tangent via prepare_plot."""
    if not previous or previous[-1].role != "boundary" or previous[-1].call is None:
        return None
    if any(c.role != "boundary" or c.call is None for c in previous):
        return None
    plot = prepare_plot(
        PlotRequest(
            title="Inherited orientation prerequisite",
            calls=tuple(PlotCall(id=c.id, call=c.call) for c in previous),
            foot_definition=foot_definition,  # type: ignore[arg-type]
        )
    )
    if plot.geometry.completeness != "complete" or not plot.geometry.primitives:
        return None
    last = plot.geometry.primitives[-1]
    if last.kind == "arc":
        assert last.start_tangent_deg is not None and last.sweep_deg is not None
        return (
            last.start_tangent_deg + (1 if last.curve_dir == "right" else -1) * last.sweep_deg
        ) % 360
    return math.degrees(math.atan2(last.end[0] - last.start[0], last.end[1] - last.start[1])) % 360


def test_load_revision_rejects_omitted_and_symlinked_revision_json_before_reading(
    bundle: DashboardBundle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "store"
    parent_data = revision_template(bundle, revision_id="parent-rev").model_dump(mode="json")
    assert publish_revision(bundle, parent_data, store)["save_state"] == "published"

    child_data = revision_template(bundle, revision_id="child-rev").model_dump(mode="json")
    child_data["generation"] = 1
    child_data["parent_revision_id"] = "parent-rev"
    assert publish_revision(bundle, child_data, store)["save_state"] == "published"

    child_dir = store / "child-rev"
    outside = tmp_path / "outside-secret.json"
    outside.write_bytes((child_dir / "revision.json").read_bytes())

    # Replace revision.json with a symlink to outside-secret.json and drop it from manifest.json.
    (child_dir / "revision.json").unlink()
    (child_dir / "revision.json").symlink_to(outside)

    manifest = json.loads((child_dir / "manifest.json").read_text())
    manifest["artifacts"].pop("revision.json")
    (child_dir / "manifest.json").write_text(json.dumps(manifest))

    read_paths: list[Path] = []
    real_read_bytes = Path.read_bytes
    real_read_text = Path.read_text

    def spy_read_bytes(self: Path) -> bytes:
        read_paths.append(self)
        return real_read_bytes(self)

    def spy_read_text(self: Path, *args: object, **kwargs: object) -> str:
        read_paths.append(self)
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_bytes", spy_read_bytes)
    monkeypatch.setattr(Path, "read_text", spy_read_text)

    with pytest.raises(ValueError, match="missing revision.json"):
        load_revision(bundle, child_dir)

    assert child_dir / "revision.json" not in read_paths
    assert outside not in read_paths
    assert not any(p.parent.name == "parent-rev" for p in read_paths)

    # Also verify symlinked revision.json is rejected even when listed in manifest["artifacts"].
    manifest["artifacts"]["revision.json"] = "0" * 64
    (child_dir / "manifest.json").write_text(json.dumps(manifest))
    read_paths.clear()
    with pytest.raises(ValueError, match="unsafe artifact"):
        load_revision(bundle, child_dir)
    assert outside not in read_paths


def test_render_revision_file_reuses_validated_bytes_without_disk_reread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mp_review.revision_store as store_mod

    bundle_bytes = (Path(__file__).parent / "fixtures/dashboard-absolute.json").read_bytes()
    source = tmp_path / "bundle.json"
    source.write_bytes(bundle_bytes)
    bundle = DashboardBundle.model_validate_json(bundle_bytes)

    store = tmp_path / "store"
    rev = revision_template(bundle, revision_id="view-rev")
    assert publish_revision(bundle, rev, store)["save_state"] == "published"
    rev_dir = store / "view-rev"

    reads: dict[Path, int] = {}
    real_read_bytes = Path.read_bytes
    real_read_text = Path.read_text
    real_read_safe_bytes = store_mod.read_safe_bytes

    def spy_read_bytes(self: Path) -> bytes:
        reads[self] = reads.get(self, 0) + 1
        return real_read_bytes(self)

    def spy_read_text(self: Path, *args: object, **kwargs: object) -> str:
        reads[self] = reads.get(self, 0) + 1
        return real_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    def spy_read_safe_bytes(path: Path, **kwargs: object) -> bytes:
        reads[path] = reads.get(path, 0) + 1
        return real_read_safe_bytes(path, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_bytes", spy_read_bytes)
    monkeypatch.setattr(Path, "read_text", spy_read_text)
    monkeypatch.setattr(store_mod, "read_safe_bytes", spy_read_safe_bytes)

    output = tmp_path / "view"
    result = render_revision_file(source, rev_dir, output)
    assert result["status"] == "needs_review", result

    # Each file in the revision directory must be read at most once (validated bytes reused).
    assert reads.get(rev_dir / "manifest.json", 0) == 1
    assert reads.get(rev_dir / "revision.json", 0) == 1
    assert reads.get(rev_dir / "pending.json", 0) == 1
    assert reads.get(rev_dir / "prepared-revision.json", 0) == 1
    assert reads.get(rev_dir / "tract-occ-one.json", 0) == 1


def test_render_revision_file_ignores_post_load_disk_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mp_review.revision_view as view_mod

    bundle_bytes = (Path(__file__).parent / "fixtures/dashboard-absolute.json").read_bytes()
    source = tmp_path / "bundle.json"
    source.write_bytes(bundle_bytes)
    bundle = DashboardBundle.model_validate_json(bundle_bytes)

    store = tmp_path / "store"
    rev = revision_template(bundle, revision_id="swap-rev")
    assert publish_revision(bundle, rev, store)["save_state"] == "published"
    rev_dir = store / "swap-rev"
    original_revision_bytes = (rev_dir / "revision.json").read_bytes()
    original_manifest_bytes = (rev_dir / "manifest.json").read_bytes()

    real_loader = view_mod.load_revision_with_bytes

    def swap_after_load(b: DashboardBundle, d: Path | str):
        loaded = real_loader(b, d)
        # Mutate files on disk AFTER load_revision_with_bytes returns.
        (rev_dir / "revision.json").write_bytes(b'{"tampered": true}')
        (rev_dir / "manifest.json").write_bytes(b'{"tampered": true}')
        return loaded

    monkeypatch.setattr(view_mod, "load_revision_with_bytes", swap_after_load)

    output = tmp_path / "view"
    result = render_revision_file(source, rev_dir, output)
    assert result["status"] == "needs_review", result
    assert (output / "revision.json").read_bytes() == original_revision_bytes
    view_manifest = json.loads((output / "revision-view-manifest.json").read_text())
    import hashlib

    assert view_manifest["revision_sha256"] == hashlib.sha256(original_revision_bytes).hexdigest()
    assert (
        view_manifest["source_manifest_sha256"]
        == hashlib.sha256(original_manifest_bytes).hexdigest()
    )


def test_prepare_calls_avoids_quadratic_prepare_plot_for_supplied_and_inherited(
    bundle: DashboardBundle, monkeypatch: pytest.MonkeyPatch
) -> None:
    def make_revision(inherited: bool) -> DashboardRevision:
        data = revision_template(bundle, revision_id="perf-rev").model_dump(mode="json")
        data["schema_version"] = "1.1"
        edits = [
            {
                "call_id": c.id,
                "occurrence_id": "occ-one",
                "tract_id": "parcel-one",
                "document_id": "doc-one",
                "action": "remove",
            }
            for c in bundle.calls
        ]
        order: list[str] = []
        for idx in range(25):
            cid = f"step-{idx:02d}"
            order.append(cid)
            if idx == 0:
                raw = _structured_line(bearing="15.25", distance="100")
            elif inherited:
                if idx % 3 == 0:
                    raw = _structured_arc(
                        orientation="inherited_tangent",
                        bearing="",
                        radius="50",
                        delta="30",
                        curve_dir="right" if idx % 2 == 0 else "left",
                    )
                else:
                    raw = _structured_line(
                        orientation="inherited_tangent", bearing="", distance="25"
                    )
            else:
                raw = _structured_line(bearing=str((idx * 13) % 360), distance="25")
            edits.append(
                {
                    "call_id": cid,
                    "occurrence_id": "occ-one",
                    "tract_id": "parcel-one",
                    "document_id": "doc-one",
                    "action": "add",
                    "structured_input": raw,
                }
            )
        data["tracts"][0]["call_order"] = order
        data["edits"] = edits
        return DashboardRevision.model_validate(data)

    plot_calls = 0
    real_prepare_plot = revisions_mod.prepare_plot

    def spy_prepare_plot(request: PlotRequest):
        nonlocal plot_calls
        plot_calls += 1
        return real_prepare_plot(request)

    monkeypatch.setattr(revisions_mod, "prepare_plot", spy_prepare_plot)

    supplied_rev = make_revision(inherited=False)
    errors_supplied: list = []
    prepared_supplied = _prepare_calls(bundle, supplied_rev, {}, errors_supplied)
    assert errors_supplied == []
    assert len([c for c in prepared_supplied if not c.removed]) == 25
    assert plot_calls == 0

    plot_calls = 0
    inherited_rev = make_revision(inherited=True)
    errors_inherited: list = []
    prepared_inherited = _prepare_calls(bundle, inherited_rev, {}, errors_inherited)
    assert errors_inherited == []
    # Must be O(1) per edit (at most N, never O(N^2) = 300).
    assert plot_calls <= 25

    # Verify bit-for-bit numerical equivalence against reference _ending_tangent on the prefix.
    active = [c for c in prepared_inherited if not c.removed]
    for i in range(1, len(active)):
        expected_azimuth = _reference_ending_tangent(active[:i])
        assert expected_azimuth is not None
        assert active[i].call is not None
        assert active[i].call.bearing_azimuth_deg_from_north == expected_azimuth


def test_incremental_tangent_matches_reference_on_arcs_gaps_and_broken_prefixes(
    bundle: DashboardBundle,
) -> None:
    # 1. Mixed lines + arcs (including chord-bearing and non-tangent radial arcs)
    data = revision_template(bundle, revision_id="equiv-rev").model_dump(mode="json")
    data["schema_version"] = "1.1"
    edits = [
        {
            "call_id": c.id,
            "occurrence_id": "occ-one",
            "tract_id": "parcel-one",
            "document_id": "doc-one",
            "action": "remove",
        }
        for c in bundle.calls
    ]
    steps = [
        ("c1", _structured_line(bearing="12.3456789", distance="12345.678")),
        ("c2", _structured_line(orientation="inherited_tangent", bearing="", distance="3.25")),
        (
            "c3",
            _structured_arc(
                orientation="inherited_tangent",
                bearing="",
                radius="100",
                delta="42.5",
                curve_dir="left",
            ),
        ),
        ("c4", _structured_line(orientation="inherited_tangent", bearing="", distance="75")),
        (
            "c5",
            _structured_arc(
                orientation="supplied",
                bearing="",
                radius="50",
                delta="30",
                curve_dir="right",
                chord_bearing_format="decimal_azimuth",
                chord_bearing_value="80",
            ),
        ),
        ("c6", _structured_line(orientation="inherited_tangent", bearing="", distance="10")),
    ]
    for cid, raw in steps:
        edits.append(
            {
                "call_id": cid,
                "occurrence_id": "occ-one",
                "tract_id": "parcel-one",
                "document_id": "doc-one",
                "action": "add",
                "structured_input": raw,
            }
        )
    data["tracts"][0]["call_order"] = [cid for cid, _ in steps]
    data["edits"] = edits

    rev = DashboardRevision.model_validate(data)
    errors: list = []
    prepared = _prepare_calls(bundle, rev, {}, errors)
    assert errors == []
    active = [c for c in prepared if not c.removed]
    for i in range(1, len(active)):
        if active[i].raw_input and active[i].raw_input.get("orientation") == "inherited_tangent":
            expected = _reference_ending_tangent(active[:i])
            assert expected is not None
            assert active[i].call is not None
            assert active[i].call.bearing_azimuth_deg_from_north == expected

    # 2. Broken prefix (annotation/reference in middle) must fail inherited tangent after it
    broken = json.loads(json.dumps(data))
    broken["tracts"][0]["call_order"] = ["c1", "gap-ref", "c2", "c3", "c4", "c5", "c6"]
    broken["edits"].append(
        {
            "call_id": "gap-ref",
            "occurrence_id": "occ-one",
            "tract_id": "parcel-one",
            "document_id": "doc-one",
            "action": "add",
            "structured_input": {
                "geometry_type": "annotation",
                "role": "reference",
                "notes": "breaks chain",
            },
        }
    )
    assert import_revision(bundle, broken).state == "draft"

    # 3. Indefinite / invalid prefix call also invalidates inherited tangent (matching reference)
    indef = json.loads(json.dumps(data))
    indef["edits"][4]["structured_input"]["is_indefinite"] = "true"
    indef_rev = DashboardRevision.model_validate(indef)
    indef_errors: list = []
    indef_prepared = _prepare_calls(bundle, indef_rev, {}, indef_errors)
    assert indef_errors  # c2 cannot inherit from indefinite c1
    indef_active = [c for c in indef_prepared if not c.removed]
    assert _reference_ending_tangent(indef_active[:1]) is None


def test_source_order_gap_skips_prepare_plot_and_rejects_inheritance(
    bundle: DashboardBundle, monkeypatch: pytest.MonkeyPatch
) -> None:
    plot_calls = 0
    real_prepare_plot = revisions_mod.prepare_plot

    def spy_prepare_plot(request: PlotRequest):
        nonlocal plot_calls
        plot_calls += 1
        return real_prepare_plot(request)

    monkeypatch.setattr(revisions_mod, "prepare_plot", spy_prepare_plot)

    data = revision_template(bundle, revision_id="gap-seq").model_dump(mode="json")
    data["schema_version"] = "1.1"
    data["tracts"][0]["call_order"] = ["call-one", "call-three", "call-four"]
    data["edits"] = [
        {
            "call_id": "call-two",
            "occurrence_id": "occ-one",
            "tract_id": "parcel-one",
            "document_id": "doc-one",
            "action": "remove",
        },
        {
            "call_id": "call-three",
            "occurrence_id": "occ-one",
            "tract_id": "parcel-one",
            "document_id": "doc-one",
            "structured_input": _structured_line(orientation="inherited_tangent", bearing=""),
        },
    ]
    rev = DashboardRevision.model_validate(data)
    errors: list = []
    _prepare_calls(bundle, rev, {}, errors)
    assert plot_calls == 0
    assert len(errors) == 1
    assert "Inherited tangent" in errors[0].message


def test_publish_revision_calls_import_revision_once_with_parent(
    bundle: DashboardBundle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "store"
    parent_data = revision_template(bundle, revision_id="parent-rev").model_dump(mode="json")
    assert publish_revision(bundle, parent_data, store)["save_state"] == "published"

    child_data = revision_template(bundle, revision_id="child-rev").model_dump(mode="json")
    child_data["generation"] = 1
    child_data["parent_revision_id"] = "parent-rev"

    imported_ids: list[str] = []
    real_import = revisions_mod.import_revision

    def spy_import(*args: object, **kwargs: object):
        payload = args[1]
        if isinstance(payload, DashboardRevision):
            imported_ids.append(payload.id)
        elif isinstance(payload, dict):
            imported_ids.append(str(payload["id"]))
        else:
            imported_ids.append("raw")
        return real_import(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(revisions_mod, "import_revision", spy_import)

    res = publish_revision(bundle, child_data, store)
    assert res["save_state"] == "published", res
    assert imported_ids.count("child-rev") == 1
    assert imported_ids == ["parent-rev", "child-rev"]

    # Missing parent in a non-existent store directory must fail without creating directories.
    missing_store = tmp_path / "uncreated-store"
    bad_child = json.loads(json.dumps(child_data))
    bad_child["id"] = "orphan-child"
    bad_child["parent_revision_id"] = "does-not-exist"
    bad_res = publish_revision(bundle, bad_child, missing_store)
    assert bad_res["save_state"] == "failed"
    assert not missing_store.exists()
