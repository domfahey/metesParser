"""GeoJSON area-of-use validation, RFC 7946 orientation, rendering, and coordinate replay."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from mp_models import canonical_json
from mp_models.dashboard import DashboardBundle
from mp_models.delivery import (
    DeliveryItem,
    DeliveryOmission,
    DeliveryRequest,
    DeliverySnapshot,
)
from mp_models.plot import XY, PlotScene

from .json_input import InvalidInputJson, parse_json

if TYPE_CHECKING:
    from .webmap_projection import WebMapProjection


def _ring_area(ring: list[Any]) -> float:
    return float(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:], strict=False)) / 2)


def _orient_rfc7946(geometry: dict[str, Any]) -> None:
    """RFC 7946: exterior rings counterclockwise, holes clockwise (done before hashing)."""
    if geometry.get("type") == "Polygon":
        polygons = [geometry["coordinates"]]
    elif geometry.get("type") == "MultiPolygon":
        polygons = geometry["coordinates"]
    else:
        return
    for rings in polygons:
        for index, ring in enumerate(rings):
            area = _ring_area(ring)
            if (index == 0 and area < 0) or (index > 0 and area > 0):
                rings[index] = ring[::-1]


# Fixed reason text: the frozen snapshot records it and GeoJSON rendering re-derives it.
_OUTSIDE_AREA = (
    "Outside the deed-selected coordinate operation's area of use; omitted from GeoJSON "
    "and retained in scene-coordinate formats and the snapshot"
)


# Prefix of the whole-format GeoJSON omission (layer_id=None). It distinguishes that
# omission from the labels/rotation disclosure, which is also layer-less.
_GEOJSON_UNAVAILABLE = "GeoJSON omitted: "
# Projection failures that depend on installed operations/grids or the deed extent
# rather than an invalid request; they omit GeoJSON alone unless it is required.
_UNAVAILABLE_CODES = frozenset({"operation_unavailable", "missing_grid", "projection_domain"})


class _GeoJSONArea(NamedTuple):
    """Publish-time GeoJSON operation, out-of-area layers and sampled corridor rings."""

    projection: WebMapProjection
    outside: dict[str, str]
    # Geographic ring per corridor layer, sampled once for both area check and export.
    corridor_rings: dict[str, list[XY]]


class _GeoJSONUnavailable(ValueError):
    """No installed coordinate operation serves the deed extent (safe reason text)."""


def _geojson_context(item: DeliveryItem) -> bool:
    """Whether an item is area-checked context (not operation-selecting deed geometry)."""
    return (
        item.selection.visible
        and item.selection.kind != "calculation"
        and bool((item.plot and item.placement) or item.vector)
    )


def _required_geojson(items: Sequence[DeliveryItem]) -> list[str]:
    """Visible required selections GeoJSON would carry; rasters are never emitted."""
    return [
        i.selection.id
        for i in items
        if i.selection.kind != "raster" and i.selection.visible and i.selection.required
    ]


def _geojson_omissions(
    items: Sequence[DeliveryItem],
    scene: PlotScene | None,
    request: DeliveryRequest,
    *,
    recorded: Sequence[DeliveryOmission] | None = None,
) -> tuple[_GeoJSONArea | None, list[DeliveryOmission]]:
    """GeoJSON area-of-use omissions: computed at publish, accepted as recorded on replay.

    Publish (``recorded is None``) runs the fail-closed operation/area check. Replay
    never re-runs it: the choice depends on installed PROJ grids/operations, so the
    package's recorded omissions are validated against the request and items, and
    integrity rests on the stored artifact hashes and snapshot identity.
    """
    if scene is None:
        raise ValueError("Geographic GeoJSON area check requires an explicitly projected scene")
    if recorded is not None:
        return None, _recorded_geojson_omissions(items, request, recorded)
    # Like the web map: deed geometry selects the operation; each context or
    # derived layer it does not cover is omitted, or blocks when required.
    try:
        area = _geojson_area(items, scene, tolerance_m=request.geo_tolerance_m)
    except _GeoJSONUnavailable as exc:
        # No installed operation serves the deed extent. Scene-coordinate formats
        # need no projection, so GeoJSON alone is omitted -- unless a visible
        # required layer, required appearance or a GeoJSON-only request needs it.
        required = _required_geojson(items)
        if required or request.required_appearance or set(request.formats) == {"geojson"}:
            raise ValueError(f"{', '.join(required)}: {exc}" if required else str(exc)) from exc
        return None, [DeliveryOmission(format="geojson", reason=str(exc))]
    omissions = []
    for layer_id, reason in area.outside.items():
        selection = next(i.selection for i in items if i.selection.id == layer_id)
        if selection.required or request.required_appearance:
            raise ValueError(f"{layer_id}: {reason}")
        omissions.append(DeliveryOmission(format="geojson", layer_id=layer_id, reason=reason))
    return area, omissions


def _recorded_geojson_omissions(
    items: Sequence[DeliveryItem],
    request: DeliveryRequest,
    recorded: Sequence[DeliveryOmission],
) -> list[DeliveryOmission]:
    """Accept recorded area-of-use omissions only where a publish could have made them."""
    whole = [
        o
        for o in recorded
        if o.format == "geojson"
        and o.layer_id is None
        and o.reason.startswith(_GEOJSON_UNAVAILABLE)
    ]
    layers = [o for o in recorded if o.format == "geojson" and o.reason == _OUTSIDE_AREA]
    if whole:
        if len(whole) > 1 or layers:
            raise ValueError("Recorded GeoJSON omissions are inconsistent")
        if (
            _required_geojson(items)
            or request.required_appearance
            or set(request.formats) == {"geojson"}
        ):
            raise ValueError("Recorded GeoJSON omission contradicts required layers or appearance")
        return whole
    by_id = {i.selection.id: i for i in items}
    seen: set[str] = set()
    for omission in layers:
        item = by_id.get(omission.layer_id) if omission.layer_id else None
        if (
            item is None
            or item.selection.id in seen
            or not _geojson_context(item)
            or item.selection.required
            or request.required_appearance
        ):
            raise ValueError("Recorded GeoJSON area-of-use omission contradicts the request")
        seen.add(item.selection.id)
    return layers


def _geojson_area(
    items: Iterable[DeliveryItem], scene: PlotScene, *, tolerance_m: float | None = None
) -> _GeoJSONArea:
    """Select the GeoJSON operation like the web map and classify context by area of use.

    Deed calculations choose the operation (shared ``operation_extent``). Context
    vectors and derived corridor/PLSS sources are checked individually against it
    (a corridor by the constructed polygon vertices GeoJSON exports at
    ``tolerance_m``); returns the projection and ``{layer_id: reason}`` for layers
    it does not cover. Raises ``_GeoJSONUnavailable`` when no operation serves it.
    """
    from mp_models.webmap import WebMapOptions
    from mp_verify.webmap import bounds_of

    from . import webmap
    from . import webmap_projection as projections
    from .delivery_sources import corridor_export_ring

    primary: list[XY] = []
    context: list[tuple[DeliveryItem, tuple[float, float, float, float] | None]] = []
    for item in items:
        if not item.selection.visible:
            continue
        if item.plot and item.placement:
            points = webmap.displayed_calculation_points(
                item.plot.geometry.primitives,
                [item.placement],
                item.plot.request.foot_definition,
                scene.units,
            )
            if item.selection.kind == "calculation":
                primary.extend(points)
            else:
                context.append((item, bounds_of(points)))
        elif item.vector:
            context.append((item, webmap.vector_extent(item.vector)))
    try:
        projection = projections.build_web_map_projection(
            scene, extent=webmap.operation_extent(primary, (extent for _, extent in context))
        )
    except projections.WebMapUnavailable as exc:
        if exc.code not in _UNAVAILABLE_CODES:
            raise
        raise _GeoJSONUnavailable(
            f"{_GEOJSON_UNAVAILABLE}{exc} Scene-coordinate formats and the snapshot "
            "retain the selected geometry"
        ) from exc
    options = WebMapOptions() if tolerance_m is None else WebMapOptions(tolerance_m=tolerance_m)
    outside: dict[str, str] = {}
    rings: dict[str, list[XY]] = {}
    for item, extent in context:
        try:
            if item.selection.kind == "corridor":
                # The exported polygon, not coarse primitive samples, must be covered;
                # keep the sampled ring so export does not sample it again.
                ring, extent = corridor_export_ring(item, scene, options, projection)
                rings[item.selection.id] = ring
            webmap.require_area(projection, extent)
        except projections.WebMapUnavailable as exc:
            if exc.code not in {"outside_area_of_use", "projection_domain"}:
                raise
            outside[item.selection.id] = _OUTSIDE_AREA
    return _GeoJSONArea(projection, outside, rings)


def _geojson_omitted(snapshot: DeliverySnapshot) -> bool:
    return any(
        o.format == "geojson" and o.layer_id is None and o.reason.startswith(_GEOJSON_UNAVAILABLE)
        for o in snapshot.omissions
    )


def _geojson(
    bundle: DashboardBundle, snapshot: DeliverySnapshot, area: _GeoJSONArea | None = None
) -> dict[str, Any]:
    """Reuse the shared geographic sampler/projection, with original placement evidence.

    ``area`` is the projection/classification computed while preparing this
    snapshot in the same publish, or on replay the operation recorded in the
    package's GeoJSON with the recorded omissions (``_recorded_area``).
    """
    from mp_models.webmap import WebMapOptions

    from .webmap import _Budget, _deed_features, _vector_feature

    scene = next(
        s for s in (*bundle.scenes, *snapshot.request.scenes) if s.id == snapshot.request.scene_id
    )
    if area is None:
        raise ValueError("GeoJSON rendering requires a coordinate operation")
    projection, outside, rings = area
    # delivery-1 packages were published without an area-of-use check, so they
    # record no layer omissions and replay with ``outside == {}``.
    recorded = {
        o.layer_id: o.reason
        for o in snapshot.omissions
        if o.format == "geojson" and o.reason == _OUTSIDE_AREA
    }
    if recorded != outside:
        raise ValueError("GeoJSON area-of-use omissions differ from the frozen snapshot")
    options = WebMapOptions(tolerance_m=snapshot.request.geo_tolerance_m)
    budget = _Budget(options.max_vertices)
    features = []
    for item in snapshot.items:
        if not item.selection.visible or item.selection.id in outside:
            continue
        values: list[Any] = []
        if item.selection.kind in {"corridor", "plss_reference"}:
            from .delivery_sources import delivery_source_features

            source_record = next(
                (
                    record
                    for record in snapshot.derived_sources
                    if record.get("layer_id") == item.selection.id
                ),
                None,
            )
            if source_record is None:
                # Non-required layer whose preparation failed: an omission is already
                # recorded and the item carries no geometry.
                continue
            values = delivery_source_features(
                item,
                source_record,
                snapshot.request,
                scene,
                options,
                budget,
                projection,
                ring=rings.get(item.selection.id),
            )
        elif item.plot and item.placement:
            values = _deed_features(
                item.plot.geometry,
                item.placement,
                item.plot.request.foot_definition,
                scene.units,
                projection,
                options,
                budget,
            )
        elif item.vector:
            values = [_vector_feature(item.vector, projection, options, budget)]
        for value in values:
            feature = value if isinstance(value, dict) else value.model_dump(mode="json")
            feature["properties"].update(
                revision_id=snapshot.request.revision_id,
                revision_sha256=snapshot.revision_sha256,
                geometry_kind=snapshot.request.geometry,
                delivery_layer_id=item.selection.id,
                opacity=item.selection.opacity,
                canonical_verification="not_requested",
                curve_linearization_tolerance_m=options.tolerance_m,
            )
            primitive = next(
                (p for p in item.primitives if p.call_id == feature["properties"].get("call_id")),
                None,
            )
            if primitive:
                feature["properties"].update(
                    input_status=primitive.input_status,
                    original_recorded_bearing_deg=primitive.recorded_bearing_deg,
                    original_recorded_distance_ft=primitive.recorded_distance_ft,
                    selected_bearing_deg=primitive.selected_bearing_deg,
                    selected_distance_ft=primitive.selected_distance_ft,
                )
                if primitive.calculated_chord_azimuth_deg is not None:
                    feature["properties"]["calculated_chord_azimuth_deg"] = (
                        primitive.calculated_chord_azimuth_deg
                    )
                if primitive.input_status == "hypothetical":
                    feature["properties"]["kind"] = "scenario_course"
            if snapshot.exporter_version != "delivery-1":  # delivery-1 replay keeps raw order
                _orient_rfc7946(feature["geometry"])
            features.append(feature)
    return {
        "type": "FeatureCollection",
        "features": features,
        "metesparser": {
            "request_sha256": snapshot.request_sha256,
            "revision_id": snapshot.request.revision_id,
            "curve_linearization_tolerance_m": options.tolerance_m,
            "projection": {
                "source_crs_wkt": projection.source_crs_wkt,
                "pipeline": projection.pipeline,
                "accuracy_m": projection.accuracy,
                "versions": projection.versions,
            },
        },
    }


# Cross-platform libm/PROJ transcendental rounding (e.g., macOS arm64 vs Linux x86_64)
# can shift full-precision IEEE-754 degree outputs by ~1 ULP (~1e-14 deg). Compare
# coordinates within 1e-12 deg (~0.1 nm at the equator) while keeping manifest SHA-256
# for byte-level tamper detection and requiring exact equality on all non-coordinate data.
_GEOJSON_COORD_TOL_DEG = 1e-12


def _coords_close(rendered: Any, recorded: Any, *, tol: float = _GEOJSON_COORD_TOL_DEG) -> bool:
    if isinstance(rendered, list) and isinstance(recorded, list):
        return len(rendered) == len(recorded) and all(
            _coords_close(a, b, tol=tol) for a, b in zip(rendered, recorded, strict=True)
        )
    if (
        isinstance(rendered, int | float)
        and not isinstance(rendered, bool)
        and isinstance(recorded, int | float)
        and not isinstance(recorded, bool)
    ):
        try:
            rf, df = float(rendered), float(recorded)
        except OverflowError:
            return False
        return math.isfinite(rf) and math.isfinite(df) and abs(rf - df) <= tol
    return False


def _rings_closed(geom_type: Any, coords: Any) -> bool:
    """Ensure Polygon and MultiPolygon rings preserve exact RFC 7946 closure (ring[0] == ring[-1])."""
    if geom_type == "Polygon":
        return isinstance(coords, list) and all(
            isinstance(ring, list) and len(ring) >= 4 and ring[0] == ring[-1] for ring in coords
        )
    if geom_type == "MultiPolygon":
        return isinstance(coords, list) and all(
            isinstance(poly, list)
            and all(
                isinstance(ring, list) and len(ring) >= 4 and ring[0] == ring[-1] for ring in poly
            )
            for poly in coords
        )
    return True


def _geojson_matches_within_tolerance(
    rendered_doc: dict[str, Any], recorded_geojson: bytes
) -> bool:
    """Return True when recorded GeoJSON is canonically formatted and differs only by <=1e-12 deg."""
    try:
        recorded_doc = parse_json(recorded_geojson)
    except (ValueError, InvalidInputJson):
        return False
    if not isinstance(recorded_doc, dict):
        return False
    if canonical_json(recorded_doc).encode("utf-8") != recorded_geojson:
        return False
    if set(rendered_doc.keys()) != set(recorded_doc.keys()):
        return False
    for key in rendered_doc:
        if key != "features" and canonical_json(rendered_doc[key]) != canonical_json(
            recorded_doc[key]
        ):
            return False
    r_features = rendered_doc.get("features")
    d_features = recorded_doc.get("features")
    if not isinstance(r_features, list) or not isinstance(d_features, list):
        return False
    if len(r_features) != len(d_features):
        return False
    for rf, df in zip(r_features, d_features, strict=True):
        if not isinstance(rf, dict) or not isinstance(df, dict):
            return False
        if set(rf.keys()) != set(df.keys()):
            return False
        for key in rf:
            if key != "geometry" and canonical_json(rf[key]) != canonical_json(df[key]):
                return False
        rg = rf.get("geometry")
        dg = df.get("geometry")
        if rg is None or dg is None:
            if rg != dg:
                return False
            continue
        if not isinstance(rg, dict) or not isinstance(dg, dict):
            return False
        if set(rg.keys()) != set(dg.keys()):
            return False
        for key in rg:
            if key != "coordinates" and canonical_json(rg[key]) != canonical_json(dg[key]):
                return False
        if "coordinates" in rg and (
            not _coords_close(rg["coordinates"], dg["coordinates"])
            or not _rings_closed(dg.get("type"), dg["coordinates"])
        ):
            return False
    return True


def _grids_installed(pyproj: Any, pipeline: str) -> bool:
    """Whether every grid the pipeline names is available offline on this host."""
    try:
        operation = pyproj.crs.CoordinateOperation.from_string(pipeline)
        return all(grid.available for grid in operation.grids)
    except Exception:  # an operation this host cannot inspect is not proven usable
        return False


def _recorded_area(
    bundle: DashboardBundle, snapshot: DeliverySnapshot, recorded: dict[str, Any]
) -> _GeoJSONArea | None:
    """The recorded GeoJSON operation and omissions, or ``None`` if not instantiable here.

    CRS WKT, accuracy and versions are publish-host evidence carried over verbatim
    (the CRS must still equal the scene CRS); coordinates come from executing the
    recorded ``pipeline``. Area of use is not consulted.
    """
    from . import webmap_projection as projections
    from .webmap_projection import WebMapUnavailable, _projection_dependencies

    accuracy = recorded.get("accuracy_m")
    versions = recorded.get("versions")
    wkt = recorded.get("source_crs_wkt")
    if (
        not isinstance(wkt, str)
        or not (
            accuracy is None
            or (isinstance(accuracy, float | int) and not isinstance(accuracy, bool))
        )
        or not isinstance(versions, list)
        or not all(
            isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v)
            for v in versions
        )
    ):
        raise ValueError("Recorded GeoJSON identity or coordinate operation mismatch")
    scene = next(
        s for s in (*bundle.scenes, *snapshot.request.scenes) if s.id == snapshot.request.scene_id
    )
    try:
        pyproj, _ = _projection_dependencies()
    except WebMapUnavailable:  # pyproj not installed on this replay host
        return None
    try:
        source = pyproj.CRS.from_user_input(scene.crs)
        same_crs = pyproj.CRS.from_wkt(wkt).equals(source)
    except Exception as exc:
        raise ValueError("Recorded GeoJSON coordinate operation mismatch") from exc
    if not same_crs:
        raise ValueError("Recorded GeoJSON coordinate operation differs from the scene CRS")
    axes = tuple(axis.direction for axis in source.axis_info)
    pyproj.network.set_network_enabled(False)
    try:
        projection = projections.projection_from_pipeline(
            pyproj,
            source_crs_wkt=wkt,
            axes=axes,
            pipeline=recorded["pipeline"],
            accuracy=accuracy,
            versions=tuple((v[0], v[1]) for v in versions),
        )
    except pyproj.exceptions.ProjError:
        return None
    outside = {
        o.layer_id: o.reason
        for o in snapshot.omissions
        if o.format == "geojson" and o.layer_id is not None and o.reason == _OUTSIDE_AREA
    }
    return _GeoJSONArea(projection, outside, {})


def _check_recorded_geojson(content: bytes, snapshot: DeliverySnapshot) -> dict[str, Any]:
    """Bind a hash-verified recorded GeoJSON artifact to the replayed snapshot.

    Checks identity, that a coordinate operation is recorded, and that exactly the
    snapshot's visible, non-omitted geographic layers are present; returns the
    recorded projection block.
    """
    try:
        data = parse_json(content)
    except (ValueError, InvalidInputJson) as exc:
        raise ValueError("Recorded GeoJSON artifact drawing.geojson is malformed") from exc
    meta = data.get("metesparser") if isinstance(data, dict) else None
    projection = meta.get("projection") if isinstance(meta, dict) else None
    features = data.get("features") if isinstance(data, dict) else None
    if (
        not isinstance(meta, dict)
        or data.get("type") != "FeatureCollection"
        or meta.get("request_sha256") != snapshot.request_sha256
        or meta.get("revision_id") != snapshot.request.revision_id
        or meta.get("curve_linearization_tolerance_m") != snapshot.request.geo_tolerance_m
        or not isinstance(projection, dict)
        or not isinstance(projection.get("pipeline"), str)
        or not projection["pipeline"]
        or not isinstance(features, list)
    ):
        raise ValueError("Recorded GeoJSON identity or coordinate operation mismatch")
    omitted = {
        o.layer_id
        for o in snapshot.omissions
        if o.format == "geojson" and o.reason == _OUTSIDE_AREA
    }
    sourced = {record.get("layer_id") for record in snapshot.derived_sources}
    expected = {
        item.selection.id
        for item in snapshot.items
        if item.selection.visible
        and item.selection.id not in omitted
        and ((item.plot and item.placement) or item.vector)
        and (
            item.selection.kind not in {"corridor", "plss_reference"}
            or item.selection.id in sourced
        )
    }
    present = set()
    for feature in features:
        properties = feature.get("properties") if isinstance(feature, dict) else None
        if (
            not isinstance(properties, dict)
            or properties.get("revision_sha256") != snapshot.revision_sha256
            or properties.get("revision_id") != snapshot.request.revision_id
        ):
            raise ValueError("Recorded GeoJSON feature identity mismatch")
        present.add(properties.get("delivery_layer_id"))
    if present != expected:
        raise ValueError("Recorded GeoJSON layers differ from the replayed snapshot omissions")
    return projection
