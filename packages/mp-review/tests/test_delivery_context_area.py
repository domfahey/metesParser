"""Delivery GeoJSON picks its operation from deed geometry and omits out-of-area context.

Mirrors ``prepare_web_map``: context vector layers and derived (corridor/PLSS)
sources never choose the coordinate operation while deed geometry is present;
each is checked against the deed-selected operation's area of use individually.
"""

import json
from pathlib import Path
from runpy import run_path

import pytest
from mp_models.delivery import DeliveryItem, DeliveryLayer, DeliveryRequest
from mp_review.delivery import load_delivery, prepare_delivery, publish_delivery

pytest.importorskip("pyproj")

_placed_case = run_path(str(Path(__file__).with_name("test_delivery_store.py")))["_placed_case"]


def _far_context_case(tmp_path, *, rotation=30.0):
    """The operation for the parcel at (74E, 34N) excludes the layer at (80E, 20N)."""
    from pyproj import Transformer

    to_grid = Transformer.from_crs(4326, 24376, always_xy=True)
    return _placed_case(
        tmp_path,
        crs="EPSG:24376",
        origin=to_grid.transform(74, 34),
        rotation=rotation,
        far_context=to_grid.transform(80, 20),
    )


def _with_far_layer(request, *, required):
    data = request.model_dump(mode="json")
    data["layers"].append(
        {
            "id": "far-context",
            "kind": "vector",
            "visible": True,
            "opacity": 1.0,
            "required": required,
        }
    )
    return DeliveryRequest.model_validate(data)


def test_out_of_area_context_layer_is_omitted_not_fatal(tmp_path):
    bundle, revision, request = _far_context_case(tmp_path)
    request = _with_far_layer(request, required=False)
    result = publish_delivery(bundle, revision, request, tmp_path / "deliveries")
    assert result["status"] == "needs_review", result
    omitted = [
        o
        for o in result["omissions"]
        if o["layer_id"] == "far-context" and o["format"] == "geojson"
    ]
    assert len(omitted) == 1 and "area of use" in omitted[0]["reason"], result["omissions"]
    directory = tmp_path / "deliveries" / request.id
    features = json.loads((directory / "drawing.geojson").read_text())["features"]
    layers = {f["properties"]["delivery_layer_id"] for f in features}
    assert "far-context" not in layers
    assert {"calc-one", "context"} <= layers
    # Scene-coordinate formats are not projected; the layer stays in them.
    assert 'data-layer-id="far-context"' in (directory / "drawing.svg").read_text()
    snapshot = load_delivery(bundle, revision, directory)
    assert any(o.layer_id == "far-context" and o.format == "geojson" for o in snapshot.omissions)


def test_required_out_of_area_context_layer_fails_closed(tmp_path):
    bundle, revision, request = _far_context_case(tmp_path)
    request = _with_far_layer(request, required=True)
    result = publish_delivery(bundle, revision, request, tmp_path / "deliveries")
    assert result["status"] == "error", result
    assert any("far-context" in e and "area of use" in e for e in result["errors"]), result
    assert not (tmp_path / "deliveries" / request.id / "delivery-manifest.json").exists()


def _map_for_placement(bundle, placement):
    from mp_models.dashboard import DashboardBundle
    from mp_models.webmap import WebMapOptions
    from mp_review.dashboard import prepare_dashboard
    from mp_review.webmap import prepare_web_map

    # A delivery revision and a dashboard bind placements to their own geometry hashes.
    geometry = prepare_dashboard(bundle).plots.geometries[0]
    data = bundle.model_dump(mode="json")
    data["placements"] = [
        placement.model_dump(mode="json") | {"geometry_hash": geometry.geometry_hash}
    ]
    dashboard = prepare_dashboard(DashboardBundle.model_validate(data))
    return prepare_web_map(dashboard, scene_id="scene", options=WebMapOptions()).artifact


def test_operation_extent_excludes_context_layers(tmp_path, monkeypatch):
    import mp_review.webmap as webmap
    import mp_review.webmap_projection as projections

    seen = []
    real = projections.build_web_map_projection

    def spy(scene, extent=None):
        seen.append(extent)
        return real(scene, extent=extent)

    monkeypatch.setattr(projections, "build_web_map_projection", spy)
    monkeypatch.setattr(webmap, "build_web_map_projection", spy)
    bundle, revision, request = _far_context_case(tmp_path, rotation=0)
    request = _with_far_layer(request, required=False)
    placement = request.placements[0]
    x, y = placement.translation
    # The arc reaches 25 ft past its chord. Including the nearby context or the
    # distant layer, or using just course endpoints, changes these bounds.
    expected = (x, y, x + 125 * 0.3048, y + 50 * 0.3048)
    delivery = publish_delivery(bundle, revision, request, tmp_path / "deliveries")
    assert delivery["status"] == "needs_review"
    assert seen
    for extent in seen:
        assert extent == pytest.approx(expected, abs=1e-7)

    seen.clear()
    assert _map_for_placement(bundle, placement).availability == "partial"
    assert seen
    for extent in seen:
        assert extent == pytest.approx(expected, abs=1e-7)


def test_out_of_area_derived_sources_are_checked_like_context(tmp_path):
    from mp_review.delivery import _geojson_area

    bundle, revision, request = _far_context_case(tmp_path)
    snapshot = prepare_delivery(bundle, revision, request)
    scene = next(s for s in bundle.scenes if s.id == request.scene_id)
    far = next(v for v in bundle.vector_layers if v.id == "far-context")
    near = next(v for v in bundle.vector_layers if v.id == "context")

    def plss(layer_id, vector, required):
        return DeliveryItem(
            selection=DeliveryLayer(
                id=layer_id, kind="plss_reference", visible=True, opacity=1.0, required=required
            ),
            vector=vector,
        )

    deed = next(i for i in snapshot.items if i.selection.id == "calc-one")
    assert deed.placement is not None

    def corridor(layer_id, translation):
        return DeliveryItem(
            selection=DeliveryLayer(
                id=layer_id, kind="corridor", visible=True, opacity=1.0, required=False
            ),
            plot=deed.plot,
            placement=deed.placement.model_copy(update={"translation": translation}),
        )

    far_xy = far.coordinates[0][0]
    items = (
        *snapshot.items,
        plss("far-plss", far, False),
        plss("near-plss", near, False),
        corridor("far-corridor", (far_xy[0], far_xy[1])),
        corridor("near-corridor", deed.placement.translation),
    )
    outside = _geojson_area(items, scene).outside
    assert set(outside) == {"far-plss", "far-corridor"}


def test_map_and_delivery_agree_on_placed_courses_and_omitted_context(tmp_path):
    bundle, revision, request = _far_context_case(tmp_path)
    request = _with_far_layer(request, required=False)
    artifact = _map_for_placement(bundle, request.placements[0])
    assert [(item.item_id, item.code) for item in artifact.unavailable] == [
        ("far-context", "outside_area_of_use")
    ]
    result = publish_delivery(bundle, revision, request, tmp_path / "deliveries")
    assert result["status"] == "needs_review", result
    drawing = tmp_path / "deliveries" / request.id / "drawing.geojson"
    features = json.loads(drawing.read_bytes())["features"]
    delivered = {
        f["properties"]["call_id"]: f["geometry"]["coordinates"]
        for f in features
        if f["properties"]["kind"] == "recorded_course"
    }
    mapped = {
        f.properties.call_id: f.geometry.coordinates
        for f in artifact.features
        if f.properties.call_id
    }
    assert set(delivered) == set(mapped) == {"call-one", "call-two", "call-three", "call-four"}
    assert mapped["call-one"][0] == pytest.approx((74, 34), abs=1e-6)
    for key, points in delivered.items():
        # The two renderers may legitimately densify arcs differently.
        assert points[0] == pytest.approx(mapped[key][0], abs=1e-8)
        assert points[-1] == pytest.approx(mapped[key][-1], abs=1e-8)
    assert len(delivered["call-two"]) > 2 and len(mapped["call-two"]) > 2
