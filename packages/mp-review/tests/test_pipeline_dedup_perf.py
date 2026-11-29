"""TDD performance & deduplication regressions for dashboard, webmap, raster, and proj.db."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from mp_export.dashboard_html import render_dashboard
from mp_export.mapbox_mcp import build_mapbox_mcp_handoff
from mp_export.online_map_html import render_online_map
from mp_models.dashboard import DashboardBundle, PreparedDashboard
from mp_models.plot import PlotScene
from mp_models.webmap import MapboxViewOptions, WebMapOptions, WebMapRequest
from mp_review.artifact_inspect import inspect_artifacts
from mp_review.dashboard import dashboard_file, prepare_dashboard
from mp_review.online_map import render_map_file
from mp_review.raster_registration import image_layer, supplied_affine
from mp_review.webmap import prepare_web_map
from mp_review.webmap_projection import build_web_map_projection
from mp_review.webmap_raster import prepare_web_map_raster
from mp_verify.dashboard import calculate_dashboard, validate_prepared_dashboard
from mp_verify.webmap import normalize_web_map_context, validate_web_map_artifact
from PIL import Image

FIXTURE = Path(__file__).parent / "fixtures/dashboard-absolute.json"


def _mapped_bundle_data(*, with_raster: bool = False) -> dict:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["schema_version"] = "1.1"
    data["calculations"][0]["frame"]["foot_definition"] = "international_ft"
    data["scenarios"] = []
    initial = prepare_dashboard(DashboardBundle.model_validate(data))
    scene_dict = {
        "id": "grid",
        "name": "Synthetic",
        "kind": "projected",
        "units": "m",
        "crs": "+proj=webmerc +datum=WGS84 +units=m +type=crs",
    }
    data["scenes"] = [scene_dict]
    data["placements"] = [
        {
            "id": "placement",
            "calculation_id": "calc-one",
            "geometry_hash": initial.plots.geometries[0].geometry_hash,
            "scene_id": "grid",
            "rotation_deg": 0,
            "translation": [1000, 2000],
            "status": "approximate",
            "rationale": "Synthetic independent control",
        }
    ]
    if with_raster:
        stream = BytesIO()
        Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(stream, format="PNG")
        scene = PlotScene.model_validate(scene_dict)
        layer, source = image_layer(
            stream.getvalue(),
            scene=scene,
            registration=supplied_affine((1.0, 0.0, 1000.0, 0.0, -1.0, 2000.0)),
            filename="scan.png",
        )
        data["map_sources"] = [source.model_dump(mode="json")]
        data["raster_layers"] = [layer.model_dump(mode="json")]
    return data


def test_dashboard_file_calculates_dashboard_at_most_once(tmp_path: Path) -> None:
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(_mapped_bundle_data()), encoding="utf-8")

    with patch("mp_verify.dashboard.calculate_dashboard", wraps=calculate_dashboard) as spy_calc:
        result = dashboard_file(
            bundle_path,
            tmp_path / "out-offline",
        )
    assert result["status"] == "needs_review"
    assert spy_calc.call_count <= 1

    online_request = WebMapRequest(scene_id="grid")
    with patch("mp_verify.dashboard.calculate_dashboard", wraps=calculate_dashboard) as spy_calc:
        online_result = dashboard_file(
            bundle_path,
            tmp_path / "out-online",
            online_map=online_request,
        )
    assert online_result["status"] == "needs_review"
    assert spy_calc.call_count <= 1

    raster_bundle_path = tmp_path / "bundle-raster.json"
    raster_bundle_path.write_text(
        json.dumps(_mapped_bundle_data(with_raster=True)), encoding="utf-8"
    )
    with patch("mp_verify.dashboard.calculate_dashboard", wraps=calculate_dashboard) as spy_calc:
        raster_result = dashboard_file(
            raster_bundle_path,
            tmp_path / "out-raster",
            online_map=online_request,
        )
    assert raster_result["status"] == "needs_review"
    assert spy_calc.call_count <= 1


def test_prepare_web_map_and_render_online_map_dedup_calculation_and_context() -> None:
    prepared = prepare_dashboard(DashboardBundle.model_validate(_mapped_bundle_data()))

    with patch("mp_verify.dashboard.calculate_dashboard", wraps=calculate_dashboard) as spy_calc:
        with (
            patch(
                "mp_review.webmap.normalize_web_map_context", wraps=normalize_web_map_context
            ) as spy_review_norm,
            patch(
                "mp_export.online_map_html.normalize_web_map_context",
                wraps=normalize_web_map_context,
            ) as spy_export_norm,
        ):
            web_map = prepare_web_map(prepared, scene_id="grid", options=WebMapOptions())
            assert web_map.context is not None
            html = render_online_map(
                prepared,
                web_map.artifact,
                view=MapboxViewOptions(),
                context=web_map.context,
            )
    assert "Online map" in html
    assert spy_review_norm.call_count == 1
    assert spy_export_norm.call_count == 0
    assert spy_calc.call_count == 1

    # Even without passing context explicitly, render_online_map normalizes at most once.
    with patch("mp_verify.dashboard.calculate_dashboard", wraps=calculate_dashboard) as spy_calc:
        html_direct = render_online_map(prepared, web_map.artifact, view=MapboxViewOptions())
    assert "Online map" in html_direct
    assert spy_calc.call_count == 1


def test_artifact_inspect_online_map_does_not_recalculate_dashboard(tmp_path: Path) -> None:
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(_mapped_bundle_data()), encoding="utf-8")
    out_dir = tmp_path / "dash"
    res = dashboard_file(bundle_path, out_dir, online_map=WebMapRequest(scene_id="grid"))
    assert res["status"] == "needs_review"

    with patch("mp_verify.dashboard.calculate_dashboard", wraps=calculate_dashboard) as spy_calc:
        inspection = inspect_artifacts(tmp_path, requested_stage="render-map")
    assert inspection["earliest_invalid_stage"] is None
    # dashboard() calculates once on core and once on full bundle; online_map() must not recalculate.
    assert spy_calc.call_count <= 2


def test_build_web_map_projection_caches_proj_db_hash_and_invalidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import mp_review.webmap_projection as proj_mod
    import pyproj

    proj_mod._proj_database_sha256.cache_clear()
    fake_data_dir = tmp_path / "proj_data"
    fake_data_dir.mkdir()
    real_db = Path(pyproj.datadir.get_data_dir()) / "proj.db"
    initial_bytes = real_db.read_bytes()
    fake_db = fake_data_dir / "proj.db"
    fake_db.write_bytes(initial_bytes)

    monkeypatch.setattr(pyproj.datadir, "get_data_dir", lambda: str(fake_data_dir))

    scene = PlotScene(
        id="grid",
        name="Synthetic",
        kind="projected",
        units="m",
        crs="+proj=webmerc +datum=WGS84 +units=m +type=crs",
    )

    read_bytes_calls = 0
    orig_read_bytes = Path.read_bytes

    def spy_read_bytes(self: Path) -> bytes:
        nonlocal read_bytes_calls
        if self.name == "proj.db":
            read_bytes_calls += 1
        return orig_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", spy_read_bytes)

    first = build_web_map_projection(scene)
    second = build_web_map_projection(scene)
    assert first.versions == second.versions
    assert read_bytes_calls == 1

    # Bump mtime_ns + size on proj.db copy -> cache must invalidate and re-hash.
    updated_bytes = initial_bytes + b"\x00"
    fake_db.write_bytes(updated_bytes)
    stat = fake_db.stat()
    os.utime(fake_db, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

    third = build_web_map_projection(scene)
    assert read_bytes_calls == 2
    assert dict(third.versions)["proj_database_sha256"] == hashlib.sha256(updated_bytes).hexdigest()


def test_prepare_web_map_raster_decodes_image_once_and_preserves_validation() -> None:
    scene = PlotScene(
        id="grid",
        name="Synthetic",
        kind="projected",
        units="m",
        crs="+proj=webmerc +datum=WGS84 +units=m +type=crs",
    )
    stream = BytesIO()
    Image.fromarray(np.full((4, 4, 4), 255, dtype="uint8")).save(stream, format="PNG")
    raw = stream.getvalue()
    layer, _ = image_layer(
        raw,
        scene=scene,
        registration=supplied_affine((1.0, 0.0, 1000.0, 0.0, -1.0, 2000.0)),
        filename="scan.png",
    )
    projection = build_web_map_projection(scene)
    options = WebMapOptions()

    with patch("PIL.Image.open", wraps=Image.open) as spy_open:
        result = prepare_web_map_raster(layer, scene, projection=projection, options=options)
    assert result.record.width > 0
    assert spy_open.call_count == 1

    # Still rejects bad EXIF orientation
    exif = Image.Exif()
    exif[274] = 6
    rot_stream = BytesIO()
    Image.new("RGB", (4, 4)).save(rot_stream, format="JPEG", exif=exif.tobytes())
    rot_bytes = rot_stream.getvalue()
    rotated = layer.model_copy(
        update={
            "mime_type": "image/jpeg",
            "data_base64": base64.b64encode(rot_bytes).decode(),
            "sha256": hashlib.sha256(rot_bytes).hexdigest(),
        }
    )
    with pytest.raises(ValueError, match="EXIF Orientation"):
        prepare_web_map_raster(rotated, scene, projection=projection, options=options)

    # Still rejects wrong dimensions
    wrong_dims = layer.model_copy(update={"width": 99})
    with pytest.raises(ValueError, match="dimensions"):
        prepare_web_map_raster(wrong_dims, scene, projection=projection, options=options)

    # Still rejects wrong format (TIFF)
    tiff_buf = BytesIO()
    Image.new("RGB", (4, 4)).save(tiff_buf, format="TIFF")
    tiff_bytes = tiff_buf.getvalue()
    bad_fmt = layer.model_copy(
        update={
            "data_base64": base64.b64encode(tiff_bytes).decode(),
            "sha256": hashlib.sha256(tiff_bytes).hexdigest(),
        }
    )
    with pytest.raises(ValueError, match="Unsupported or malformed raster image header"):
        prepare_web_map_raster(bad_fmt, scene, projection=projection, options=options)


def test_security_tampered_prepared_dashboard_still_fails_closed() -> None:
    prepared = prepare_dashboard(DashboardBundle.model_validate(_mapped_bundle_data()))
    web_map = prepare_web_map(prepared, scene_id="grid", options=WebMapOptions())

    tampered_dict = prepared.model_dump(mode="json")
    tampered_dict["calculations"][0]["area_sq_ft"] = 999999.0
    tampered = PreparedDashboard.model_validate(tampered_dict)

    with pytest.raises(ValueError, match="deterministic"):
        validate_prepared_dashboard(tampered)
    with pytest.raises(ValueError, match="deterministic"):
        render_dashboard(tampered)
    with pytest.raises(ValueError, match="deterministic"):
        prepare_web_map(tampered, scene_id="grid", options=WebMapOptions())
    with pytest.raises(ValueError, match="deterministic"):
        validate_web_map_artifact(tampered, web_map.artifact)
    with pytest.raises(ValueError, match="deterministic"):
        render_online_map(tampered, web_map.artifact, view=MapboxViewOptions())
    with pytest.raises(ValueError, match="deterministic"):
        build_mapbox_mcp_handoff(tampered, web_map.artifact)
    with pytest.raises(ValueError, match="deterministic"):
        normalize_web_map_context(tampered)
    with pytest.raises(TypeError, match="WebMapContext"):
        validate_web_map_artifact(prepared, web_map.artifact, context="invalid")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="WebMapContext"):
        render_online_map(prepared, web_map.artifact, view=MapboxViewOptions(), context="invalid")  # type: ignore[arg-type]


def test_render_map_file_normalizes_standalone_context_once(tmp_path: Path) -> None:
    from mp_verify.plot import validate_prepared_plot

    standalone_path = tmp_path / "map-input.json"
    standalone_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "title": "Standalone",
                "scenes": [
                    {
                        "id": "grid",
                        "name": "Synthetic",
                        "kind": "projected",
                        "units": "m",
                        "crs": "+proj=webmerc +datum=WGS84 +units=m +type=crs",
                    }
                ],
                "plots": [],
                "placements": [],
            }
        ),
        encoding="utf-8",
    )
    with patch("mp_verify.plot.validate_prepared_plot", wraps=validate_prepared_plot) as spy_plot:
        with patch(
            "mp_review.webmap.normalize_web_map_context", wraps=normalize_web_map_context
        ) as spy_norm:
            res = render_map_file(
                standalone_path,
                tmp_path / "out",
                online_map=WebMapRequest(scene_id="grid"),
            )
    assert res["status"] == "needs_review"
    assert spy_norm.call_count == 1
    assert spy_plot.call_count == 0


def test_context_type_guards_and_png_chunk_verification(tmp_path: Path) -> None:
    from mp_export.map_evidence_html import render_map_evidence
    from mp_models.webmap import StandaloneWebMapInput

    prepared = prepare_dashboard(DashboardBundle.model_validate(_mapped_bundle_data()))
    with pytest.raises(TypeError, match="WebMapContext"):
        prepare_web_map(prepared, scene_id="grid", options=WebMapOptions(), context="bad")  # type: ignore[arg-type]

    scene = PlotScene(
        id="grid",
        name="Synthetic",
        kind="projected",
        units="m",
        crs="+proj=webmerc +datum=WGS84 +units=m +type=crs",
    )
    standalone = StandaloneWebMapInput(title="Standalone", scenes=(scene,))
    with pytest.raises(TypeError, match="WebMapContext"):
        render_map_evidence(standalone, context="bad")  # type: ignore[arg-type]
    stream = BytesIO()
    Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(stream, format="PNG")
    raw = bytearray(stream.getvalue())
    iend_pos = raw.index(b"IEND") - 4

    with pytest.raises(ValueError, match="truncated PNG file"):
        image_layer(
            bytes(raw[:iend_pos]),
            scene=scene,
            registration=supplied_affine((1.0, 0.0, 1000.0, 0.0, -1.0, 2000.0)),
            filename="truncated.png",
        )

    bad_crc = bytearray(raw)
    bad_crc[iend_pos - 1] ^= 0xFF
    with pytest.raises(ValueError, match="broken PNG file"):
        image_layer(
            bytes(bad_crc),
            scene=scene,
            registration=supplied_affine((1.0, 0.0, 1000.0, 0.0, -1.0, 2000.0)),
            filename="badcrc.png",
        )


def test_security_sealed_dashboard_token_and_bound_webmap_context_cannot_be_forged() -> None:
    from mp_export.map_evidence_html import render_map_evidence
    from mp_models.webmap import StandaloneWebMapInput
    from mp_verify.dashboard import ValidatedDashboardToken, calculate_dashboard_with_token
    from mp_verify.webmap import WebMapContext

    bundle_a = DashboardBundle.model_validate(_mapped_bundle_data())
    data_b = _mapped_bundle_data()
    data_b["title"] = "Second Bundle"
    bundle_b = DashboardBundle.model_validate(data_b)

    prepared_a, token_a = calculate_dashboard_with_token(bundle_a)
    prepared_b, _token_b = calculate_dashboard_with_token(bundle_b)

    # 1. ValidatedDashboardToken cannot be constructed externally.
    with pytest.raises(ValueError, match="ValidatedDashboardToken"):
        ValidatedDashboardToken(prepared_a, object())

    # 2. Legacy spoofable prevalidated=True keyword is removed.
    with pytest.raises(TypeError):
        render_dashboard(prepared_a, prevalidated=True)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        normalize_web_map_context(prepared_a, prevalidated=True)  # type: ignore[call-arg]

    # 3. Mismatched or forged ValidatedDashboardToken is rejected.
    with pytest.raises(ValueError, match="token"):
        render_dashboard(prepared_b, validated=token_a)
    with pytest.raises(ValueError, match="token"):
        normalize_web_map_context(prepared_b, validated=token_a)
    copied_a = prepared_a.model_copy()
    with pytest.raises(ValueError, match="token"):
        render_dashboard(copied_a, validated=token_a)
    with pytest.raises(ValueError, match="token"):
        render_dashboard(prepared_a, validated=True)  # type: ignore[arg-type]

    # 3b. In-place mutation of mutable CheckResult.inputs invalidates the sealed token.
    tamper_prepared, tamper_token = calculate_dashboard_with_token(bundle_a)
    tamper_prepared.calculations[0].checks[0].inputs["forged"] = "TAMPERED"
    with pytest.raises(ValueError, match="checks"):
        render_dashboard(tamper_prepared, validated=tamper_token)
    with pytest.raises(ValueError, match="checks"):
        normalize_web_map_context(tamper_prepared, validated=tamper_token)

    # 4. Hand-constructed WebMapContext is rejected everywhere.
    ctx_a = normalize_web_map_context(prepared_a, validated=token_a)
    web_map_a = prepare_web_map(prepared_a, scene_id="grid", options=WebMapOptions(), context=ctx_a)
    forged_ctx = WebMapContext(
        title=ctx_a.title,
        scenes=ctx_a.scenes,
        map_sources=ctx_a.map_sources,
        vector_layers=ctx_a.vector_layers,
        raster_layers=ctx_a.raster_layers,
        geometries=ctx_a.geometries,
        placements=ctx_a.placements,
        calls=ctx_a.calls,
        foot_definitions=ctx_a.foot_definitions,
        input_hashes=ctx_a.input_hashes,
    )
    with pytest.raises(ValueError, match="context"):
        validate_web_map_artifact(prepared_a, web_map_a.artifact, context=forged_ctx)
    with pytest.raises(ValueError, match="context"):
        prepare_web_map(prepared_a, scene_id="grid", options=WebMapOptions(), context=forged_ctx)
    with pytest.raises(ValueError, match="context"):
        render_online_map(
            prepared_a, web_map_a.artifact, view=MapboxViewOptions(), context=forged_ctx
        )

    # 5. Cross-input context mismatch is rejected everywhere.
    with pytest.raises(ValueError, match="context"):
        validate_web_map_artifact(prepared_b, web_map_a.artifact, context=ctx_a)
    with pytest.raises(ValueError, match="context"):
        prepare_web_map(prepared_b, scene_id="grid", options=WebMapOptions(), context=ctx_a)
    with pytest.raises(ValueError, match="context"):
        render_online_map(prepared_b, web_map_a.artifact, view=MapboxViewOptions(), context=ctx_a)

    scene = PlotScene(
        id="grid",
        name="Synthetic",
        kind="projected",
        units="m",
        crs="+proj=webmerc +datum=WGS84 +units=m +type=crs",
    )
    standalone_a = StandaloneWebMapInput(title="Standalone A", scenes=(scene,))
    standalone_b = StandaloneWebMapInput(title="Standalone B", scenes=(scene,))
    standalone_ctx_a = normalize_web_map_context(standalone_a)
    forged_standalone_ctx = WebMapContext(
        title=standalone_ctx_a.title,
        scenes=standalone_ctx_a.scenes,
        map_sources=standalone_ctx_a.map_sources,
        vector_layers=standalone_ctx_a.vector_layers,
        raster_layers=standalone_ctx_a.raster_layers,
        geometries=standalone_ctx_a.geometries,
        placements=standalone_ctx_a.placements,
        calls=standalone_ctx_a.calls,
        foot_definitions=standalone_ctx_a.foot_definitions,
        input_hashes=standalone_ctx_a.input_hashes,
    )
    with pytest.raises(ValueError, match="context"):
        render_map_evidence(standalone_a, context=forged_standalone_ctx)
    with pytest.raises(ValueError, match="context"):
        render_map_evidence(standalone_b, context=standalone_ctx_a)


def test_validate_raster_layer_closes_decoded_image_and_webmap_raster_closes_on_error() -> None:
    from mp_review.raster_registration import validate_raster_layer
    from mp_review.webmap_projection import WebMapUnavailable

    scene = PlotScene(
        id="grid",
        name="Synthetic",
        kind="projected",
        units="m",
        crs="+proj=webmerc +datum=WGS84 +units=m +type=crs",
    )
    stream = BytesIO()
    Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(stream, format="PNG")
    layer, _ = image_layer(
        stream.getvalue(),
        scene=scene,
        registration=supplied_affine((1.0, 0.0, 1000.0, 0.0, -1.0, 2000.0)),
        filename="scan.png",
    )

    closed_images: list[Image.Image] = []
    real_close = Image.Image.close

    def spy_close(self: Image.Image) -> None:
        closed_images.append(self)
        real_close(self)

    with patch.object(Image.Image, "close", autospec=True, side_effect=spy_close):
        result = validate_raster_layer(layer, scene)
    assert result is None
    assert len(closed_images) >= 1

    closed_images.clear()
    projection = build_web_map_projection(scene)
    # Trigger WebMapUnavailable("raster_limit") after validate_raster_layer(return_image=True).
    options = WebMapOptions(max_raster_dimension=1, max_raster_pixels=1)
    with patch.object(Image.Image, "close", autospec=True, side_effect=spy_close):
        with pytest.raises(WebMapUnavailable):
            prepare_web_map_raster(layer, scene, projection=projection, options=options)
    assert len(closed_images) >= 1
