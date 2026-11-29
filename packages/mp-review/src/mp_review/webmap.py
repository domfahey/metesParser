"""Fresh, deterministic geographic display of recorded baseline evidence only."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Literal, cast

from mp_models import canonical_sha256
from mp_models.plot import (
    XY,
    LinearUnit,
    PlotGeometry,
    PlotPlacement,
    PlotPrimitive,
    VectorLayer,
    plot_point_of_beginning,
)
from mp_models.raster import RasterLayer
from mp_models.webmap import (
    WebMapArtifact,
    WebMapFeature,
    WebMapLine,
    WebMapMultiPolygon,
    WebMapOptions,
    WebMapPoint,
    WebMapPolygon,
    WebMapProjectionRecord,
    WebMapProperties,
    WebMapRaster,
    WebMapUnavailableItem,
)
from mp_verify.plot import arc_point, transform_point
from mp_verify.webmap import (
    Extent,
    WebMapContext,
    WebMapInput,
    bounds_of,
    feature_vertices,
    has_closure_gap,
    normalize_web_map_context,
    verify_web_map_context,
)

from .webmap_projection import WebMapProjection, WebMapUnavailable, build_web_map_projection


@dataclass(frozen=True)
class PreparedWebMap:
    artifact: WebMapArtifact
    assets: tuple[tuple[str, bytes], ...] = ()
    context: WebMapContext | None = field(default=None, repr=False, compare=False)


@dataclass
class _Budget:
    remaining: int

    def take(self) -> None:
        if self.remaining <= 0:
            raise WebMapUnavailable("vertex_limit", "Scene vector vertex budget exceeded.")
        self.remaining -= 1


def _distance(point: XY, a: XY, b: XY) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    squared = dx * dx + dy * dy
    t = (
        max(0.0, min(1.0, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / squared))
        if squared
        else 0.0
    )
    return math.hypot(point[0] - a[0] - t * dx, point[1] - a[1] - t * dy)


def _dateline(a: XY, b: XY) -> None:
    if abs(a[0] - b[0]) > 180:
        raise WebMapUnavailable("antimeridian", "Antimeridian-spanning evidence is unsupported.")


def _sample(
    point: Callable[[float], XY],
    projection: WebMapProjection,
    options: WebMapOptions,
    budget: _Budget,
    *,
    count_start: bool = True,
) -> tuple[XY, ...]:
    """Bound chord deviations at quarter/mid/three-quarter positions, including lines."""
    start, end = projection.to_mercator(point(0)), projection.to_mercator(point(1))
    _dateline(projection.from_mercator(start), projection.from_mercator(end))
    if count_start:
        budget.take()
    result = [start]

    def refine(left: float, right: float, a: XY, b: XY, depth: int) -> None:
        fractions = tuple(left + (right - left) * ratio for ratio in (0.25, 0.5, 0.75))
        controls = tuple(projection.to_mercator(point(t)) for t in fractions)
        geographic = tuple(projection.from_mercator(p) for p in (a, *controls, b))
        for p, q in zip(geographic, geographic[1:], strict=False):
            _dateline(p, q)
        if max(_distance(p, a, b) for p in controls) <= options.tolerance_m:
            budget.take()
            result.append(b)
            return
        if depth >= options.max_depth:
            raise WebMapUnavailable(
                "sampling_limit", "Display tolerance exceeds subdivision limit."
            )
        middle = fractions[1]
        refine(left, middle, a, controls[1], depth + 1)
        refine(middle, right, controls[1], b, depth + 1)

    refine(0, 1, start, end, 0)
    return tuple(projection.from_mercator(p) for p in result)


def _line(a: XY, b: XY) -> Callable[[float], XY]:
    def point(t: float) -> XY:
        # Keep the exact canonical endpoints, even where floating arithmetic cancels.
        if t == 0:
            return a
        if t == 1:
            return b
        return a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])

    return point


def _primitive_point(primitive: PlotPrimitive, t: float) -> XY:
    if t == 0:
        return primitive.start
    if t == 1:
        return primitive.end
    return (
        arc_point(primitive, t)
        if primitive.kind == "arc"
        else _line(primitive.start, primitive.end)(t)
    )


def _deed_features(
    geometry: PlotGeometry,
    placement: PlotPlacement,
    native_units: LinearUnit,
    scene_units: LinearUnit,
    projection: WebMapProjection,
    options: WebMapOptions,
    budget: _Budget,
) -> list[WebMapFeature]:
    if native_units == "unknown_ft":
        raise WebMapUnavailable(
            "unknown_units", "Geographic display requires an explicit foot definition."
        )
    if not geometry.primitives:
        raise WebMapUnavailable(
            "unresolved_geometry", "No positioned recorded courses are available."
        )
    assert placement.status != "unplaced"

    def placed(p: XY) -> XY:
        return transform_point(p, placement, native_units=native_units, scene_units=scene_units)

    placement_hash = canonical_sha256(placement.model_dump(mode="json"))

    def properties(
        kind: Literal["recorded_course", "closure_gap", "pob"],
        *,
        call_id: str | None = None,
        page_id: str | None = None,
        occurrence_id: str | None = None,
        label: str = "",
    ) -> WebMapProperties:
        return WebMapProperties(
            kind=kind,
            calculation_id=geometry.calculation_id,
            occurrence_id=occurrence_id if kind == "recorded_course" else geometry.occurrence_id,
            geometry_hash=geometry.geometry_hash,
            placement_hash=placement_hash,
            placement_id=placement.id,
            placement_status=cast(Literal["approximate", "referenced"], placement.status),
            completeness=geometry.completeness,
            call_id=call_id,
            page_id=page_id,
            label=label,
        )

    features = []
    for primitive in geometry.primitives:
        # Each canonical primitive stays separate. Chains never acquire a bridging segment.
        def sample_point(t: float, p: PlotPrimitive = primitive) -> XY:
            return placed(_primitive_point(p, t))

        coordinates = _sample(sample_point, projection, options, budget)
        features.append(
            WebMapFeature(
                id="course:" + canonical_sha256([placement.id, primitive.call_id]),
                geometry=WebMapLine(coordinates=coordinates),
                properties=properties(
                    "recorded_course",
                    call_id=primitive.call_id,
                    page_id=primitive.page_id,
                    occurrence_id=primitive.occurrence_id,
                    label=primitive.call_id,
                ),
            )
        )
    budget.take()
    pob = plot_point_of_beginning(geometry)
    assert pob is not None
    first, last = pob, geometry.primitives[-1].end
    features.append(
        WebMapFeature(
            id=f"pob:{placement.id}",
            geometry=WebMapPoint(
                coordinates=projection.from_mercator(projection.to_mercator(placed(first)))
            ),
            properties=properties("pob", label="Point of beginning"),
        )
    )
    # Native numerical residue is not a meaningful closure annotation. A partial
    # prefix has no known full endpoint and must never acquire a closing segment.
    if geometry.completeness == "complete" and has_closure_gap(first, last):
        features.append(
            WebMapFeature(
                id=f"gap:{placement.id}",
                geometry=WebMapLine(
                    coordinates=_sample(
                        lambda t: placed(_line(last, first)(t)), projection, options, budget
                    )
                ),
                properties=properties("closure_gap", label="Closure gap; not a recorded course"),
            )
        )
    return features


def _vector_feature(
    layer: VectorLayer, projection: WebMapProjection, options: WebMapOptions, budget: _Budget
) -> WebMapFeature:
    polygons = (layer.coordinates,) if layer.geometry_type == "Polygon" else layer.coordinates
    converted = []
    for polygon in polygons:
        rings = []
        for ring in polygon:
            points: list[XY] = []
            for a, b in zip(ring, ring[1:], strict=False):
                edge = _sample(
                    _line(cast(XY, a), cast(XY, b)),
                    projection,
                    options,
                    budget,
                    count_start=not points,
                )
                points.extend(edge if not points else edge[1:])
            rings.append(tuple(points))
        converted.append(tuple(rings))
    geometry = (
        WebMapPolygon(coordinates=converted[0])
        if layer.geometry_type == "Polygon"
        else WebMapMultiPolygon(coordinates=tuple(converted))
    )
    return WebMapFeature(
        id=f"context:{layer.id}",
        geometry=geometry,
        properties=WebMapProperties(
            kind="parcel_context", source_id=layer.source_id, layer_id=layer.id, label=layer.label
        ),
    )


def vector_extent(layer: VectorLayer) -> Extent | None:
    """Scene-XY bounds of a context vector layer."""
    polygons = (layer.coordinates,) if layer.geometry_type == "Polygon" else layer.coordinates
    return bounds_of([cast(XY, p) for polygon in polygons for ring in polygon for p in ring])


def _raster_extent(raster: RasterLayer) -> Extent | None:
    from .raster_registration import outer_corners

    return bounds_of(outer_corners(raster.registration, raster.width, raster.height))


def placed_points(
    primitives: Iterable[PlotPrimitive],
    placement: PlotPlacement,
    native_units: LinearUnit,
    scene_units: LinearUnit,
) -> list[XY]:
    """Placed scene-XY samples of primitives (arcs at five parameters) for extents."""
    return [
        transform_point(
            _primitive_point(primitive, t),
            placement,
            native_units=native_units,
            scene_units=scene_units,
        )
        for primitive in primitives
        for t in (0, 0.25, 0.5, 0.75, 1)
    ]


def displayed_calculation_points(
    primitives: Iterable[PlotPrimitive],
    placements: Sequence[PlotPlacement],
    native_units: LinearUnit,
    scene_units: LinearUnit,
) -> list[XY]:
    """Placed samples of a calculation that the web map and delivery actually display.

    A calculation with no placement, or with any unplaced one, is omitted whole
    (``[]``); omitted geometry must not pick the coordinate operation.
    """
    if not placements or any(p.status == "unplaced" for p in placements):
        return []
    return [
        point
        for placement in placements
        for point in placed_points(primitives, placement, native_units, scene_units)
    ]


def operation_extent(
    primary_points: list[XY], context_extents: Iterable[Extent | None]
) -> Extent | None:
    """Extent that selects the coordinate operation (shared by web map and delivery).

    Deed (primary) evidence alone chooses the operation. Context evidence is
    checked against it later with :func:`require_area` and omitted individually
    if outside. Only with no displayable deed geometry do the context extents
    choose the operation.
    """
    deed = bounds_of(primary_points)
    if deed is not None:
        return deed
    extents = [e for e in context_extents if e is not None]
    return bounds_of([p for e in extents for p in ((e[0], e[1]), (e[2], e[3]))])


def _display_extent(
    context: WebMapContext, scene_id: str, scene_units: LinearUnit
) -> Extent | None:
    """Scene-XY operation-selection extent of the web-map context, or ``None``."""
    points: list[XY] = []
    foot = dict(context.foot_definitions)
    for geometry in context.geometries:
        native = foot.get(geometry.calculation_id)
        if native is None or native == "unknown_ft":
            continue
        placements = [
            p
            for p in context.placements
            if p.calculation_id == geometry.calculation_id and p.scene_id == scene_id
        ]
        points.extend(
            displayed_calculation_points(geometry.primitives, placements, native, scene_units)
        )
    return operation_extent(
        points,
        (
            *(vector_extent(v) for v in context.vector_layers if v.scene_id == scene_id),
            *(_raster_extent(r) for r in context.raster_layers if r.scene_id == scene_id),
        ),
    )


def require_area(projection: WebMapProjection, extent: Extent | None) -> None:
    """Omit context evidence that the deed-selected operation does not cover."""
    if projection.extent is not None and (extent is None or not projection.covers(extent)):
        raise WebMapUnavailable(
            "outside_area_of_use",
            "Item extent is outside the selected coordinate operation's area of use.",
        )


def prepare_web_map(
    prepared: WebMapInput,
    *,
    scene_id: str,
    options: WebMapOptions,
    context: WebMapContext | None = None,
) -> PreparedWebMap:
    """Prepare bounded display evidence after fresh canonical and raster validation.

    ``input_hashes`` binds the normalized upstream evidence and geometry. Dashboard
    manifest values retain their existing identity. Assets are ordered
    ``(relative PNG path, exact PNG bytes)`` pairs.
    """
    options = WebMapOptions.model_validate(options.model_dump(mode="json"))
    if context is None:
        context = normalize_web_map_context(prepared)
    elif not isinstance(context, WebMapContext):
        raise TypeError("context must be a WebMapContext")
    else:
        verify_web_map_context(prepared, context)
    scenes = {s.id: s for s in context.scenes}
    if scene_id not in scenes:
        raise ValueError("Requested web-map scene does not exist")
    # Validate ALL original rasters before classifying any supported omissions,
    # including when a scene is local or the selected operation is unavailable.
    if context.raster_layers:
        from .raster_registration import validate_raster_layer

        for original_raster in context.raster_layers:
            validate_raster_layer(
                original_raster,
                scenes[original_raster.scene_id],
                allow_legacy_orientation=True,
            )
    hashes = context.input_hashes
    features: list[WebMapFeature] = []
    rasters: list[WebMapRaster] = []
    assets: list[tuple[str, bytes]] = []
    unavailable: list[WebMapUnavailableItem] = []
    projection_record = None

    def omit(
        item_id: str,
        kind: Literal["calculation", "raster", "vector", "scene"],
        error: WebMapUnavailable,
    ) -> None:
        unavailable.append(
            WebMapUnavailableItem(item_id=item_id, kind=kind, code=error.code, reason=str(error))
        )

    try:
        projection = build_web_map_projection(
            scenes[scene_id], extent=_display_extent(context, scene_id, scenes[scene_id].units)
        )
    except WebMapUnavailable as exc:
        omit(scene_id, "scene", exc)
    else:
        scene = scenes[scene_id]
        projection_record = WebMapProjectionRecord(
            source_crs_wkt=projection.source_crs_wkt,
            pipeline=projection.pipeline,
            accuracy_m=projection.accuracy,
            versions=projection.versions,
        )
        budget = _Budget(options.max_vertices)
        foot_definitions = dict(context.foot_definitions)
        for geometry in sorted(context.geometries, key=lambda g: g.calculation_id):
            placements = sorted(
                (
                    p
                    for p in context.placements
                    if p.calculation_id == geometry.calculation_id and p.scene_id == scene_id
                ),
                key=lambda p: p.id,
            )
            if not placements:
                omit(
                    geometry.calculation_id,
                    "calculation",
                    WebMapUnavailable("missing_placement", "No placement in the selected scene."),
                )
                continue
            before = budget.remaining
            pending = []
            try:
                for placement in placements:
                    if placement.status == "unplaced":
                        raise WebMapUnavailable(
                            "unplaced", "Recorded geometry has no established placement."
                        )
                    pending.extend(
                        _deed_features(
                            geometry,
                            placement,
                            foot_definitions[geometry.calculation_id],
                            scene.units,
                            projection,
                            options,
                            budget,
                        )
                    )
            except WebMapUnavailable as exc:
                budget.remaining = before
                omit(geometry.calculation_id, "calculation", exc)
            else:
                features.extend(pending)
                if geometry.completeness != "complete":
                    omit(
                        geometry.calculation_id,
                        "calculation",
                        WebMapUnavailable(
                            "partial_geometry",
                            "Only positioned recorded courses are included; unresolved calls are omitted.",
                        ),
                    )
        for layer in sorted(context.vector_layers, key=lambda item: item.id):
            if layer.scene_id != scene_id:
                continue
            before = budget.remaining
            try:
                require_area(projection, vector_extent(layer))
                feature = _vector_feature(layer, projection, options, budget)
            except WebMapUnavailable as exc:
                budget.remaining = before
                omit(layer.id, "vector", exc)
            else:
                features.append(feature)
        raster_pixels = 0
        for raster in sorted(context.raster_layers, key=lambda item: item.id):
            if raster.scene_id != scene_id:
                continue
            from .webmap_raster import prepare_web_map_raster

            try:
                require_area(projection, _raster_extent(raster))
                remaining = options.max_raster_pixels - raster_pixels
                if remaining <= 0:
                    raise WebMapUnavailable(
                        "raster_pixel_limit", "Scene raster pixel budget exceeded."
                    )
                bounded = options.model_copy(update={"max_raster_pixels": remaining})
                derived = prepare_web_map_raster(
                    raster, scene, projection=projection, options=bounded
                )
                pixels = derived.record.width * derived.record.height
                if pixels > remaining:
                    raise WebMapUnavailable(
                        "raster_pixel_limit", "Scene raster pixel budget exceeded."
                    )
            except WebMapUnavailable as exc:
                omit(raster.id, "raster", exc)
            else:
                raster_pixels += pixels
                rasters.append(derived.record)
                assets.append((derived.record.path, derived.data))
    points = [p for feature in features for p in feature_vertices(feature)]
    points.extend(p for raster in rasters for p in raster.corners)
    bounds = bounds_of(points)
    if bounds is not None and bounds[2] - bounds[0] > 180:
        # Bounds spanning the dateline are unsupported even for disjoint evidence.
        features, rasters, assets, points, bounds = [], [], [], [], None
        omit(
            scene_id,
            "scene",
            WebMapUnavailable("antimeridian", "Scene evidence spans the unsupported antimeridian."),
        )
    return PreparedWebMap(
        artifact=WebMapArtifact(
            scene_id=scene_id,
            input_hashes=hashes,
            options=options,
            options_sha256=canonical_sha256(options.model_dump(mode="json")),
            projection=projection_record,
            features=tuple(features),
            rasters=tuple(rasters),
            unavailable=tuple(unavailable),
            availability="partial"
            if points and unavailable
            else "ready"
            if points
            else "unavailable",
            bounds=bounds,
        ),
        assets=tuple(assets),
        context=context,
    )
