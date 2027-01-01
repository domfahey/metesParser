"""Snapshot preparation, placement binding, and layer primitive assembly for delivery."""

from __future__ import annotations

import hashlib
import importlib.metadata
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from mp_models import canonical_sha256
from mp_models.dashboard import DashboardBundle
from mp_models.delivery import (
    DeliveryItem,
    DeliveryMetric,
    DeliveryOmission,
    DeliveryPrimitive,
    DeliveryRequest,
    DeliverySnapshot,
)
from mp_models.plot import XY, LinearUnit, PlotPlacement, PlotScene
from mp_models.plot_request import PlotCall, PlotRequest, PreparedPlot
from mp_verify.plot import prepare_plot, transform_point, unit_factor, validate_plot_placement
from mp_verify.scene import validate_scene

from .delivery_geojson import _geojson_omissions, _GeoJSONArea
from .revisions import load_revision


def _recorded_plots(bundle: DashboardBundle) -> dict[str, Any]:
    return {
        spec.id: prepare_plot(
            PlotRequest(
                title=bundle.title,
                calculation_id=spec.id,
                foot_definition=spec.frame.foot_definition,
                relative=spec.relative,
                calls=tuple(
                    PlotCall(
                        id=c.id,
                        call=c.call,
                        occurrence_id=c.occurrence_id,
                        page_id=c.page_id,
                        quote=c.quote,
                    )
                    for c in bundle.calls
                    if c.occurrence_id == spec.occurrence_id
                ),
            )
        )
        for spec in bundle.calculations
    }


def _scale(native: LinearUnit, target: LinearUnit) -> float:
    if native == target:
        return 1.0
    return float(unit_factor(native, target))


def _software_versions(
    request: DeliveryRequest, recorded: Sequence[Sequence[str]] | None
) -> tuple[tuple[str, str], ...]:
    names = (
        ("mp-export",)
        + (("reportlab",) if "pdf" in request.formats else ())
        + (("ezdxf",) if "dxf" in request.formats else ())
        + (("pyproj",) if "geojson" in request.formats else ())
    )
    if recorded is None:
        return tuple((name, importlib.metadata.version(name)) for name in names)
    versions = tuple(tuple(pair) for pair in recorded)
    if not all(
        len(pair) == 2 and all(isinstance(value, str) for value in pair) for pair in versions
    ) or [pair[0] for pair in versions] != list(names):
        raise ValueError("Delivery snapshot software versions mismatch")
    return versions  # type: ignore[return-value]


def _prepare(
    bundle: DashboardBundle,
    revision_dir: Path | str,
    request: DeliveryRequest | dict[str, Any],
    *,
    exporter_version: str = "delivery-2",
    recorded_omissions: Sequence[DeliveryOmission] | None = None,
    recorded_software_versions: Sequence[Sequence[str]] | None = None,
    load_revision_fn: Callable[..., Any] | None = None,
    geojson_omissions_fn: Callable[..., tuple[_GeoJSONArea | None, list[DeliveryOmission]]]
    | None = None,
) -> tuple[DeliverySnapshot, _GeoJSONArea | None]:
    """``prepare_delivery`` plus the GeoJSON projection/classification it computed.

    Returned so one publish builds the projection group once. Replay passes the
    package's ``recorded_omissions``: its GeoJSON area-of-use omissions are then
    accepted as recorded (validated against the request) instead of re-running the
    installation-dependent operation/area choice, and no projection is built. Replay
    also passes the package's ``recorded_software_versions``: they are publish-host
    evidence, carried over for the same packages, while every artifact must still
    re-render byte for byte.
    """
    if exporter_version not in ("delivery-1", "delivery-2"):
        raise ValueError("Unsupported delivery exporter version")
    legacy = exporter_version == "delivery-1"
    if isinstance(request, DeliveryRequest):
        request = request.model_dump(mode="json")
    request = DeliveryRequest.model_validate(request)
    revision_path = Path(revision_dir)
    revision = (load_revision_fn or load_revision)(bundle, revision_path)
    if revision.state != "parsed":
        raise ValueError("Unresolved published draft cannot export last-valid geometry")
    if (
        revision.revision.id != request.revision_id
        or revision.revision.generation != request.revision_generation
        or revision.revision.baseline != request.baseline
    ):
        raise ValueError("Delivery revision/baseline identity mismatch")
    revision_corridor_bindings = {
        binding.id: binding
        for binding in request.source_bindings
        if binding.revision_corridor_id is not None
    }
    revision_corridor_inputs: dict[str, tuple[Any, bytes]] = {}
    if revision_corridor_bindings:
        manifest_path = revision_path / "manifest.json"
        if manifest_path.is_symlink() or not manifest_path.is_file():
            raise ValueError("Revision corridor source requires its published manifest")
        manifest_sha256 = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        declarations = {item.id: item for item in revision.revision.corridors}
        prepared_corridors = {item.id: item for item in revision.corridor_results}
        for binding_id, binding in revision_corridor_bindings.items():
            if binding.manifest_sha256 != manifest_sha256:
                raise ValueError("Revision corridor manifest differs from explicit binding")
            corridor_id = binding.revision_corridor_id
            assert corridor_id is not None
            declaration = declarations.get(corridor_id)
            prepared_corridor = prepared_corridors.get(corridor_id)
            if declaration is None or declaration.action != "retain":
                raise ValueError("Selected revision corridor is missing or removed")
            if (
                prepared_corridor is None
                or prepared_corridor.state != "computed"
                or prepared_corridor.request is None
                or prepared_corridor.result is None
            ):
                raise ValueError("Selected revision corridor is unresolved or unsupported")
            result = prepared_corridor.result
            if (
                prepared_corridor.request.id != corridor_id
                or result.request.id != corridor_id
                or result.availability != "supported"
                or result.boundary is None
                or result.centerline is None
            ):
                raise ValueError("Selected revision corridor identity or geometry is unsupported")
            if (
                binding.input_sha256 != result.input_sha256
                or binding.geometry_sha256 != result.boundary.geometry.geometry_hash
            ):
                raise ValueError(
                    "Revision corridor input/geometry hash differs from explicit binding"
                )
            if binding.layer_id != result.boundary.request.calculation_id:
                raise ValueError("Revision corridor layer identity differs from selected boundary")
            declaration = declarations[corridor_id]
            revision_corridor_inputs[binding_id] = (
                result,
                declaration.raw_request_json.encode("utf-8"),
            )
    plots = {g.calculation_id: g.plot for g in revision.current_geometry}
    if request.geometry == "recorded" and revision.revision.kind == "scenario":
        plots = _recorded_plots(bundle)
    prepared_call_status = {record.id: record.source_status for record in revision.prepared_calls}
    drawing_recorded_inputs = (
        request.geometry == "recorded" and revision.revision.kind == "scenario"
    )
    original_calls = {c.id: c.call for c in bundle.calls}
    calculations = {c.id: c for c in bundle.calculations}
    vectors = {layer.id: layer for layer in bundle.vector_layers}
    rasters = {layer.id: layer for layer in bundle.raster_layers}
    placements = {p.id: p for p in bundle.placements}
    if len({p.id for p in request.placements}) != len(request.placements):
        raise ValueError("Duplicate supplied placement identity")
    placements.update({p.id: p for p in request.placements})
    scenes = {s.id: s for s in bundle.scenes}
    for supplied_scene in request.scenes:
        if supplied_scene.id in scenes and supplied_scene != scenes[supplied_scene.id]:
            raise ValueError("Supplied scene identity conflicts with baseline scene")
        scenes[supplied_scene.id] = supplied_scene
    scene = scenes.get(request.scene_id) if request.scene_id else None
    if request.coordinate_mode == "placed":
        if scene is None:
            raise ValueError("Unknown requested placement scene")
        # Validate the selected coordinate frame even for SVG/CAD and context-only
        # delivery; geographic export is not the first CRS/unit validation gate.
        validate_scene(scene)
    if "geojson" in request.formats and (
        scene is None or scene.kind != "projected" or request.coordinate_mode != "placed"
    ):
        raise ValueError(
            "Geographic GeoJSON requires an explicitly projected scene and placed coordinates"
        )
    items = []
    metrics = []
    omissions = []
    derived_sources = []
    if (
        request.required_appearance
        and request.labels
        and any(f in request.formats for f in ("dxf", "geojson"))
    ):
        raise ValueError(
            "Required drawn labels/appearance are unsupported in requested CAD/GIS format"
        )
    for fmt in request.formats:
        if fmt not in ("dxf", "geojson"):
            continue
        if legacy:
            # delivery-1 replay: labels-only omission with the original wording.
            if request.labels:
                omissions.append(
                    DeliveryOmission(
                        format=fmt,
                        reason="Drawn labels and presentation rotation are omitted; source values and identity remain in properties/sidecars",
                    )
                )
            continue
        # CAD/GIS carry real coordinates: never rotate them, but always disclose it.
        omitted = []
        if request.labels:
            omitted.append("Drawn labels")
        if request.presentation_rotation_deg != 0:
            omitted.append("Presentation rotation")
        if omitted:
            omissions.append(
                DeliveryOmission(
                    format=fmt,
                    reason=f"{' and '.join(omitted)} omitted (coordinates are not rotated); "
                    "source values and identity remain in properties/sidecars",
                )
            )
    for selection in request.layers:
        if not selection.visible:
            omissions.append(
                DeliveryOmission(
                    format="all",
                    layer_id=selection.id,
                    reason="Excluded by explicit frozen visible=false; membership remains recorded",
                )
            )
            items.append(DeliveryItem(selection=selection))
            continue
        try:
            if selection.kind in {"corridor", "plss_reference"}:
                from .delivery_sources import prepare_delivery_source

                binding = next(b for b in request.source_bindings if b.layer_id == selection.id)
                corridor_input = revision_corridor_inputs.get(binding.id)
                item, source_record, metric = prepare_delivery_source(
                    binding,
                    selection,
                    request,
                    bundle,
                    corridor_result=corridor_input[0] if corridor_input else None,
                    corridor_raw_request=corridor_input[1] if corridor_input else None,
                )
                items.append(item)
                derived_sources.append(source_record)
                if metric is not None:
                    metrics.append(metric)
            elif selection.kind == "calculation":
                if selection.id not in plots:
                    raise ValueError("Selected calculation has no current geometry")
                plot = plots[selection.id]
                if plot.geometry.completeness != "complete":
                    raise ValueError("Selected plot contains unresolved geometry")
                placement = None
                original_geometry_hash = None
                if request.coordinate_mode == "placed":
                    if selection.placement_id not in placements:
                        raise ValueError("Explicit fresh placement identity is required")
                    placement = placements[selection.placement_id]
                    if (
                        canonical_sha256(placement.model_dump(mode="json"))
                        != selection.placement_sha256
                    ):
                        raise ValueError("Placement hash mismatch")
                    if (
                        placement.calculation_id != selection.id
                        or placement.scene_id != request.scene_id
                        or placement.status == "unplaced"
                    ):
                        raise ValueError("Placement calculation/scene/status mismatch")
                    assert scene is not None
                    if placement.geometry_hash != plot.geometry.geometry_hash:
                        from mp_verify.plot import build_dashboard_geometry

                        spec = calculations[selection.id]
                        original = build_dashboard_geometry(bundle, spec, None)
                        native_original = _recorded_plots(bundle)[selection.id]
                        if (
                            spec.method != "canonical"
                            or (request.geometry == "scenario" and bool(revision.revision.edits))
                            or revision.revision.kind == "source_correction"
                            or placement.geometry_hash != original.geometry_hash
                            or plot.geometry.geometry_hash != native_original.geometry.geometry_hash
                            or (original.primitives, original.chains, original.unresolved)
                            != (
                                plot.geometry.primitives,
                                plot.geometry.chains,
                                plot.geometry.unresolved,
                            )
                        ):
                            raise ValueError(
                                "Stale placement: changed revision requires fresh placement"
                            )
                        validate_plot_placement(
                            original,
                            placement,
                            scene,
                            native_units=plot.request.foot_definition,
                            orientation_supported=True,
                        )
                        original_geometry_hash = placement.geometry_hash
                        placement = placement.model_copy(
                            update={"geometry_hash": plot.geometry.geometry_hash}
                        )
                    validate_plot_placement(
                        plot.geometry,
                        placement,
                        scene,
                        native_units=plot.request.foot_definition,
                        orientation_supported=calculations[selection.id].frame.basis
                        == "recorded_bearings",
                    )
                native = (
                    scene.units if placement is not None and scene else plot.request.foot_definition
                )
                factor = _scale(native, request.units)

                def point(
                    p: XY,
                    placement: PlotPlacement | None = placement,
                    plot: PreparedPlot = plot,
                    scene: PlotScene | None = scene,
                    factor: float = factor,
                ) -> XY:
                    value = (
                        transform_point(
                            p,
                            placement,
                            native_units=plot.request.foot_definition,
                            scene_units=scene.units,
                        )
                        if placement is not None and scene
                        else p
                    )
                    return value[0] * factor, value[1] * factor

                source = {c.id: c.call for c in plot.request.calls}
                primitives = []
                for primitive in plot.geometry.primitives:
                    call = source[primitive.call_id]
                    original_call = original_calls.get(primitive.call_id)
                    a, b = point(primitive.start), point(primitive.end)
                    center = point(primitive.center) if primitive.center else None
                    radius = (
                        ((a[0] - center[0]) ** 2 + (a[1] - center[1]) ** 2) ** 0.5
                        if center
                        else None
                    )
                    full_factor = _scale(plot.request.foot_definition, request.units)
                    primitives.append(
                        DeliveryPrimitive(
                            kind=primitive.kind,
                            call_id=primitive.call_id,
                            layer_id=selection.id,
                            start=a,
                            end=b,
                            center=center,
                            radius=radius,
                            sweep_deg=primitive.sweep_deg,
                            curve_dir=primitive.curve_dir,
                            calculated_chord_azimuth_deg=primitive.calculated_chord_azimuth_deg,
                            length=primitive.length_ft * full_factor,
                            recorded_bearing_deg=original_call.bearing_azimuth_deg_from_north
                            if original_call
                            else None,
                            recorded_distance_ft=original_call.distance_ft
                            if original_call
                            else None,
                            selected_bearing_deg=call.bearing_azimuth_deg_from_north
                            if call
                            else None,
                            selected_distance_ft=call.distance_ft if call else None,
                            input_status=(
                                "recorded"
                                if drawing_recorded_inputs
                                else prepared_call_status.get(primitive.call_id, "recorded")
                            ),
                        )
                    )
                items.append(
                    DeliveryItem(
                        selection=selection,
                        plot=plot,
                        placement=placement,
                        placement_original_geometry_hash=original_geometry_hash,
                        placement_binding_baseline_sha256=request.baseline.bundle_sha256
                        if original_geometry_hash
                        else None,
                        primitives=tuple(primitives),
                    )
                )
                geometry = plot.geometry
                area = (
                    geometry.area_sq_ft
                    if geometry.misclosure_ft is not None
                    and geometry.misclosure_ft < 0.01
                    and geometry.area_sq_ft is not None
                    and geometry.area_sq_ft > 0
                    else None
                )
                missing = [
                    name
                    for name in ("misclosure_ft", "area_sq_ft", "perimeter_ft")
                    if (area is None if name == "area_sq_ft" else getattr(geometry, name) is None)
                ]
                metrics.append(
                    DeliveryMetric(
                        calculation_id=selection.id,
                        misclosure_ft=geometry.misclosure_ft,
                        area_sq_ft=area,
                        perimeter_ft=geometry.perimeter_ft,
                        unavailable_reason="Unavailable from selected geometry: "
                        + ", ".join(missing)
                        if missing
                        else None,
                    )
                )
            else:
                if request.coordinate_mode != "placed" or scene is None:
                    raise ValueError("Context layers require explicit placed scene coordinates")
                if selection.placement_id:
                    raise ValueError(
                        "Context layers use their own registration, not deed placement"
                    )
                if selection.kind == "vector":
                    layer = vectors.get(selection.id)
                    if layer is None or layer.scene_id != scene.id:
                        raise ValueError("Unknown or cross-scene vector layer")
                    items.append(DeliveryItem(selection=selection, vector=layer))
                else:
                    raster = rasters.get(selection.id)
                    if raster is None or raster.scene_id != scene.id:
                        raise ValueError("Unknown or cross-scene raster layer")
                    from .raster_registration import validate_raster_layer

                    validate_raster_layer(raster, scene)
                    for fmt in request.formats:
                        if fmt in ("dxf", "geojson"):
                            if selection.required or request.required_appearance:
                                raise ValueError(f"Required raster cannot be represented in {fmt}")
                            omissions.append(
                                DeliveryOmission(
                                    format=fmt,
                                    layer_id=selection.id,
                                    reason="Raster embedding is outside CAD/GIS adapter; supplied raster is retained in snapshot",
                                )
                            )
                    items.append(DeliveryItem(selection=selection, raster=raster))
        except ValueError as exc:
            if selection.required or request.required_appearance:
                raise ValueError(f"{selection.id}: {exc}") from exc
            omissions.append(DeliveryOmission(format="all", layer_id=selection.id, reason=str(exc)))
            items.append(DeliveryItem(selection=selection))
    if not any(item.primitives or item.vector or item.raster for item in items):
        raise ValueError("Delivery has no selected representable content")
    geojson_area: _GeoJSONArea | None = None
    if "geojson" in request.formats and not legacy:
        geojson_area, area_omissions = (geojson_omissions_fn or _geojson_omissions)(
            items, scene, request, recorded=recorded_omissions
        )
        omissions.extend(area_omissions)
    references = []
    for item in items:
        if item.plot:
            for record in item.plot.request.calls:
                references.append(
                    {
                        "call_id": record.id,
                        "occurrence_id": record.occurrence_id,
                        "page_id": record.page_id,
                        "quote": record.quote,
                        "source_reference": record.source_reference,
                    }
                )
    snapshot = DeliverySnapshot(
        exporter_version=exporter_version,  # type: ignore[arg-type]
        request=request,
        request_sha256=canonical_sha256(request.model_dump(mode="json")),
        revision_sha256=canonical_sha256(revision.revision.model_dump(mode="json")),
        items=tuple(items),
        metrics=tuple(metrics),
        omissions=tuple(omissions),
        source_references=tuple(references),
        derived_sources=tuple(derived_sources),
        selected_revision_calls=tuple(
            record.model_dump(mode="json")
            for record in getattr(revision, "prepared_calls", ())
            if any(
                item.plot
                and any(c.occurrence_id == record.occurrence_id for c in item.plot.request.calls)
                for item in items
            )
        ),
        unresolved_findings=tuple(e.message for e in revision.errors)
        + tuple(
            f"{record.id}: {record.reading_note or record.reading_status}"
            for record in bundle.calls
            if record.reading_status != "certain"
            and any(
                item.plot and any(c.id == record.id for c in item.plot.request.calls)
                for item in items
            )
        )
        + (
            ("Supplied transcription corrections remain unreviewed source excerpts",)
            if revision.revision.kind == "source_correction"
            else ()
        ),
        software_versions=_software_versions(request, recorded_software_versions),
        crs=scene.crs if scene else None,
        scene_units=scene.units if scene else None,
    )
    return snapshot, geojson_area
