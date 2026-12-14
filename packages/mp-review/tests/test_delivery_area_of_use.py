"""Delivery GeoJSON selects its operation by delivered extent, like the online map (PR #60 review)."""

from pathlib import Path
from runpy import run_path

import pytest
from mp_review.delivery import publish_delivery

pytest.importorskip("pyproj")

_placed_case = run_path(str(Path(__file__).with_name("test_delivery_store.py")))["_placed_case"]


def test_delivery_passes_deed_extent_to_projection(tmp_path, monkeypatch):
    import mp_review.webmap_projection as module

    seen = {}
    real = module.build_web_map_projection

    def spy(scene, extent=None):
        seen["extent"] = extent
        return real(scene, extent=extent)

    monkeypatch.setattr(module, "build_web_map_projection", spy)
    bundle, revision, request = _placed_case(tmp_path, crs="EPSG:24376", rotation=90.0)
    publish_delivery(bundle, revision, request, tmp_path / "deliveries")
    # A clockwise quarter turn maps 125 ft east to south and 50 ft north to east.
    assert seen["extent"] == pytest.approx(
        (1000, 2000 - 125 * 0.3048, 1000 + 50 * 0.3048, 2000), abs=1e-7
    )


def test_geojson_outside_operation_area_of_use_fails_closed(tmp_path):
    bundle, revision, request = _placed_case(tmp_path, crs="EPSG:24376", rotation=90.0)
    result = publish_delivery(bundle, revision, request, tmp_path / "deliveries")
    assert result["status"] == "error", result
    assert any("operation" in e.lower() or "area" in e.lower() for e in result["errors"]), result
    assert not (tmp_path / "deliveries" / request.id / "delivery-manifest.json").exists()


def test_delivery_uses_the_same_covering_operation_as_prepare_web_map(tmp_path, monkeypatch):
    import json

    import mp_review.webmap_projection as module
    from mp_models.plot import PlotScene
    from pyproj import Transformer

    x0, y0 = Transformer.from_crs(4326, 24376, always_xy=True).transform(74, 34)
    chosen = []
    real = module.build_web_map_projection

    def spy(scene, extent=None):
        projection = real(scene, extent=extent)
        chosen.append(projection.pipeline)
        return projection

    monkeypatch.setattr(module, "build_web_map_projection", spy)
    bundle, revision, request = _placed_case(tmp_path, crs="EPSG:24376", origin=(x0, y0))
    result = publish_delivery(bundle, revision, request, tmp_path / "deliveries")
    assert result["status"] == "needs_review", result
    scene = PlotScene(id="g", name="g", kind="projected", crs="EPSG:24376", units="m", basis="g")
    first_listed = real(scene).pipeline
    assert chosen and chosen[0] != first_listed  # not the Pakistan-south default operation
    geojson = json.loads((tmp_path / "deliveries" / request.id / "drawing.geojson").read_text())
    course = next(f for f in geojson["features"] if f["properties"]["kind"] == "recorded_course")
    lon, lat = course["geometry"]["coordinates"][0]
    assert (lon, lat) == pytest.approx((74, 34), abs=0.01)
