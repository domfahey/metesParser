"""Deterministic dashboard stages; reading attestations remain separate from math."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from mp_models import canonical_json, canonical_sha256
from mp_models.comparison import ComparisonDescription, ComparisonRequest
from mp_models.dashboard import (
    DashboardBundle,
    DashboardCalculation,
    DashboardCourseGeometry,
    DashboardDescriptionComparison,
    DashboardDescriptionComparisonSpec,
    DashboardDiagnosis,
    DashboardManifest,
    DashboardResult,
    PreparedDashboard,
)
from mp_models.diagnostics import (
    ClosureDiagnosticRequest,
    DiagnosticCall,
    DiagnosticFrame,
    DiagnosticSourceRef,
    diagnostic_input_hash,
)
from mp_models.plot import DashboardPlots
from mp_models.plot_request import PlotCall, PlotRequest

from mp_verify import analyze_relative, verify_closure
from mp_verify.closing_curve import place_closing_curve
from mp_verify.comparison import COMPARISON_VERSION, compare_descriptions
from mp_verify.diagnostics import diagnose_closure
from mp_verify.plot import build_dashboard_plots, prepare_plot
from mp_verify.scene import validate_scene
from mp_verify.tangents import entry_azimuth, has_determined_direction
from mp_verify.traverse import chord_positioned_flags

CALCULATOR_VERSION = "dashboard-1.2.0"
DIAGNOSTICS_VERSION = "closure-diagnostics-2"


_json = canonical_json
_hash = canonical_sha256


def source_data(bundle: DashboardBundle) -> dict[str, Any]:
    data = bundle.model_dump(mode="json")
    return {
        key: data[key]
        for key in (
            "schema_version",
            "documents",
            "pages",
            "parcels",
            "occurrences",
            "calls",
            "evidence",
        )
    }


_source_data = source_data


def _source_complete(bundle: DashboardBundle) -> bool:
    return (
        all(
            o.source_review_status == "reviewed" and o.reading_status == "read"
            for o in bundle.occurrences
        )
        and all(any(c.occurrence_id == o.id for c in bundle.calls) for o in bundle.occurrences)
        and all(c.reading_status == "certain" for c in bundle.calls)
        and all(p.reading_status == "read" for p in bundle.pages)
        and all(
            {p.number for p in bundle.pages if p.document_id == doc.id}
            == set(range(1, doc.expected_page_count + 1))
            for doc in bundle.documents
        )
    )


def map_stage(bundle: DashboardBundle) -> dict[str, Any]:
    """Keep map evidence outside the deed reading ledger and calculation hashes."""
    return {
        name: [item.model_dump(mode="json") for item in getattr(bundle, name, ())]
        for name in ("scenes", "map_sources", "vector_layers", "raster_layers")
    }


def _calculate(bundle: DashboardBundle, spec: DashboardCalculation) -> DashboardResult:
    records = tuple(c for c in bundle.calls if c.occurrence_id == spec.occurrence_id)
    occurrence = next(o for o in bundle.occurrences if o.id == spec.occurrence_id)
    complete = (
        occurrence.source_review_status == "reviewed"
        and occurrence.reading_status == "read"
        and bool(records)
        and all(c.reading_status == "certain" for c in records)
        and all(
            next(p for p in bundle.pages if p.id == page).reading_status == "read"
            for page in occurrence.page_ids
        )
    )
    base: dict[str, Any] = {
        "id": spec.id,
        "occurrence_id": spec.occurrence_id,
        "method": spec.method,
        "engine_status": "needs_review",
        "engine_verified": False,
        "verified_export_eligible": False,
        "source_review_complete": complete,
    }
    if spec.relative is not None:
        analysis = analyze_relative(spec.relative)
        result = analysis.model_dump(mode="json")
        fields = {
            key: result[key]
            for key in (
                "misclosure_ft",
                "misclosure_x_ft",
                "misclosure_y_ft",
                "area_sq_ft",
                "perimeter_ft",
                "precision_denominator",
                "stated_angle_sum_deg",
                "expected_angle_sum_deg",
                "computed_closing_angle_deg",
            )
        }
        return DashboardResult(
            **base,
            **fields,
            geometry_status=analysis.status,
            points=tuple(analysis.points),
            courses=tuple(
                DashboardCourseGeometry(
                    call_id=c.course_id,
                    local_azimuth_deg=c.local_azimuth_deg,
                    delta_x_ft=c.delta_x_ft,
                    delta_y_ft=c.delta_y_ft,
                )
                for c in analysis.courses
            ),
            warnings=tuple(issue.message for issue in analysis.issues)
            + (
                "Local geometry does not establish recorded bearings or authorize verified export.",
                "Area uses an implicit closing segment; open-traverse area is provisional.",
            ),
        )
    if not records or any(c.call is None for c in records):
        return DashboardResult(
            **base,
            geometry_status="blocked",
            warnings=("Unknown source calls block canonical calculation.",),
        )
    calls = [r.call for r in records if r.call is not None]
    verification = verify_closure(calls, stated_area_sq_ft=spec.stated_area_sq_ft or 0.0)
    # The existing engine can compute partial traverses. Never plot them as a full boundary.
    boundary = [
        r
        for r in records
        if r.call is not None and not r.call.is_tie_in and not r.call.is_exception
    ]
    boundary_calls = [r.call for r in boundary if r.call is not None]
    closing = place_closing_curve(boundary_calls)
    if closing is not None:
        boundary_calls[closing.index] = closing.placed
    # Same direction rule as verification: stated or curve-element-fixed, never stored.
    # A course positioned only by its stated chord (chord-only curve or spiral) has no
    # known tangent but is not a missing bearing: it is drawn as its chord, arc not drawn.
    chord_flags = chord_positioned_flags(boundary_calls)
    known = bool(boundary_calls) and all(
        has_determined_direction(c) or chord
        for c, chord in zip(boundary_calls, chord_flags, strict=True)
    )
    chord_courses = [r.id for r, chord in zip(boundary, chord_flags, strict=True) if chord]
    engine_verified = verification.is_fully_verified()
    base.update(
        engine_status="checks_passed" if engine_verified else "needs_review",
        engine_verified=engine_verified,
        verified_export_eligible=engine_verified and complete and _source_complete(bundle),
        checks=tuple(verification.checks),
    )
    warnings = tuple(verification.warnings)
    if closing is not None:
        warnings += (f"{boundary[closing.index].id}: {closing.drawing_note()}.",)
    if known and chord_courses:
        warnings += (
            "Arc not determined; positioned by chord only (drawn as its stated chord) for "
            + ", ".join(chord_courses)
            + ".",
        )
    if not complete:
        warnings += (
            "Source review incomplete or readings uncertain; numerical results remain conditional.",
        )
    if not known:
        return DashboardResult(
            **base,
            geometry_status="blocked",
            warnings=warnings + ("Incomplete recorded bearings block full boundary geometry.",),
        )
    if not verification.misclosure_available or len(verification.points) != len(boundary) + 1:
        # A broken chain yields fewer vertices than courses; never zip misaligned lists.
        return DashboardResult(
            **base,
            geometry_status="unresolved",
            warnings=warnings
            + ("A course could not be positioned; full boundary geometry is not determined.",),
        )
    geometry = []
    for record, call, chord, a, b in zip(
        boundary,
        boundary_calls,
        chord_flags,
        verification.points,
        verification.points[1:],
        strict=False,
    ):
        # The verification rule: tangent-in for a curve, else the stated bearing; a
        # course positioned only by its stated chord is drawn as that chord.
        azimuth = entry_azimuth(call, chord_positioned=chord)
        if azimuth is None:
            return DashboardResult(
                **base,
                geometry_status="unresolved",
                warnings=warnings
                + ("A course direction could not be determined; geometry is not determined.",),
            )
        geometry.append(
            DashboardCourseGeometry(
                call_id=record.id,
                local_azimuth_deg=azimuth,
                delta_x_ft=b.x - a.x,
                delta_y_ft=b.y - a.y,
            )
        )
    courses = tuple(geometry)
    perimeter_ft = verification.perimeter_ft if verification.perimeter_available else None
    denominator = (
        perimeter_ft / verification.misclosure_ft
        if perimeter_ft is not None and verification.misclosure_ft > 0
        else None
    )
    if denominator is not None and not math.isfinite(denominator):
        denominator = None
    area_available = all(
        check.inputs.get("area_available") is not False
        for check in verification.checks
        if check.name == "area_reasonableness"
    )
    return DashboardResult(
        **base,
        geometry_status="analyzed",
        points=tuple(verification.points),
        courses=courses,
        misclosure_ft=verification.misclosure_ft,
        misclosure_x_ft=verification.misclosure_x_ft,
        misclosure_y_ft=verification.misclosure_y_ft,
        area_sq_ft=verification.area_sq_ft if area_available else None,
        perimeter_ft=perimeter_ft,
        precision_denominator=denominator,
        warnings=warnings,
    )


def diagnostic_request_from_dashboard(
    bundle: DashboardBundle, spec: DashboardCalculation
) -> ClosureDiagnosticRequest | None:
    """Adapt exact canonical calls and source links for standalone-identical math.

    Unknown calls and relative constraints cannot become fabricated straight calls.
    """
    if spec.method != "canonical":
        return None
    records = tuple(c for c in bundle.calls if c.occurrence_id == spec.occurrence_id)
    if not records or any(c.call is None for c in records):
        return None
    calls = []
    for record in records:
        assert record.call is not None
        page = next(p for p in bundle.pages if p.id == record.page_id)
        document = next(d for d in bundle.documents if d.id == page.document_id)
        evidence = next((e for e in bundle.evidence if e.call_id == record.id), None)
        calls.append(
            DiagnosticCall(
                call_id=record.id,
                call=record.call,
                source_refs=(
                    DiagnosticSourceRef(
                        source_id=document.id,
                        source_sha256=document.sha256,
                        occurrence_id=record.occurrence_id,
                        page=page.number,
                        page_id=page.id,
                        crop_id=evidence.id if evidence is not None else None,
                        quote=record.quote,
                        uncertainty=record.reading_note
                        if record.reading_status != "certain"
                        else None,
                    ),
                ),
            )
        )
    return ClosureDiagnosticRequest(
        request_id=f"dashboard:{spec.id}",
        input_id=spec.id,
        input_sha256=diagnostic_input_hash(calls),
        calls=tuple(calls),
        frame=DiagnosticFrame.model_validate(spec.frame.model_dump(mode="json")),
    )


def _diagnose_dashboard(bundle: DashboardBundle, input_hash: str) -> tuple[DashboardDiagnosis, ...]:
    diagnoses = []
    for spec in bundle.calculations:
        request = diagnostic_request_from_dashboard(bundle, spec)
        baseline = diagnose_closure(request) if request is not None else None
        availability = (
            baseline.availability
            if baseline is not None
            else "unsupported"
            if spec.method == "relative"
            else "incomplete"
        )
        limitations = (
            baseline.limitations
            if baseline is not None
            else ("Relative constraints are unsupported by canonical straight-bearing diagnosis.",)
            if spec.method == "relative"
            else ("Unknown source calls block diagnosis; no partial residual was manufactured.",)
        )
        diagnoses.append(
            DashboardDiagnosis(
                calculation_id=spec.id,
                occurrence_id=spec.occurrence_id,
                calculation_input_hash=input_hash,
                availability=availability,
                baseline=baseline,
                limitations=limitations,
            )
        )
    return tuple(diagnoses)


def _comparison_request_from_dashboard(
    bundle: DashboardBundle,
    spec: DashboardDescriptionComparisonSpec,
    plots: DashboardPlots,
) -> tuple[ComparisonRequest, tuple[tuple[str, str, str], ...]]:
    """Adapt immutable source-owned calls, retaining validated placement lineage.

    Dashboard and standalone geometry have different provenance hash domains. A
    placement is rebound only after original validation and exact primitive/chain
    equality; both geometry identities remain explicit in placement_bindings.
    """
    calculations = {c.id: c for c in bundle.calculations}
    occurrences = {o.id: o for o in bundle.occurrences}
    pages = {p.id: p for p in bundle.pages}
    documents = {d.id: d for d in bundle.documents}
    geometries = {g.calculation_id: g for g in plots.geometries}
    placements = {p.id: p for p in plots.placements}
    descriptions = []
    bindings = []
    for calculation_id, basis, placement_id in (
        (spec.left_calculation_id, spec.left_bearing_basis, spec.left_placement_id),
        (spec.right_calculation_id, spec.right_bearing_basis, spec.right_placement_id),
    ):
        calculation = calculations[calculation_id]
        occurrence = occurrences[calculation.occurrence_id]
        records = tuple(c for c in bundle.calls if c.occurrence_id == occurrence.id)
        request = PlotRequest(
            title=occurrence.version_label or occurrence.id,
            calculation_id=calculation.id,
            foot_definition=calculation.frame.foot_definition,
            relative=calculation.relative,
            calls=tuple(
                PlotCall(
                    id=c.id,
                    call=c.call,
                    occurrence_id=c.occurrence_id,
                    page_id=c.page_id,
                    quote=c.quote,
                    source_reference=f"{documents[pages[c.page_id].document_id].source_name}: page {pages[c.page_id].number}; occurrence {occurrence.id}",
                )
                for c in records
            ),
        )
        placement = None
        if placement_id is not None:
            original = placements[placement_id]
            native = prepare_plot(request).geometry
            dashboard = geometries[calculation_id]
            if (native.primitives, native.chains, native.unresolved) != (
                dashboard.primitives,
                dashboard.chains,
                dashboard.unresolved,
            ):
                raise ValueError("dashboard and standalone comparison geometry differ")
            # Original binding was validated by build_dashboard_plots immediately
            # before this adapter. Rebind only the identical primitive geometry.
            placement = original.model_copy(update={"geometry_hash": native.geometry_hash})
            bindings.append((original.id, original.geometry_hash, native.geometry_hash))
        descriptions.append(
            ComparisonDescription(
                id=calculation.id, plot=request, bearing_basis=basis, placement=placement
            )
        )
    scene = next((scene for scene in bundle.scenes if scene.id == spec.scene_id), None)
    return ComparisonRequest(
        left=descriptions[0],
        right=descriptions[1],
        pairs=spec.pairs,
        tolerances=spec.tolerances,
        right_to_left_transform=spec.right_to_left_transform,
        scene=scene,
    ), tuple(bindings)


def _compare_dashboard(
    bundle: DashboardBundle, plots: DashboardPlots, input_hash: str
) -> tuple[DashboardDescriptionComparison, ...]:
    results = []
    for spec in bundle.description_comparison_specs:
        request, bindings = _comparison_request_from_dashboard(bundle, spec, plots)
        results.append(
            DashboardDescriptionComparison(
                id=spec.id,
                left_calculation_id=spec.left_calculation_id,
                right_calculation_id=spec.right_calculation_id,
                left_occurrence_id=next(
                    c.occurrence_id for c in bundle.calculations if c.id == spec.left_calculation_id
                ),
                right_occurrence_id=next(
                    c.occurrence_id
                    for c in bundle.calculations
                    if c.id == spec.right_calculation_id
                ),
                calculation_input_hash=input_hash,
                request=request,
                comparison=compare_descriptions(request),
                placement_bindings=bindings,
            )
        )
    return tuple(results)


def calculate_dashboard(bundle: DashboardBundle) -> PreparedDashboard:
    """Fresh deterministic calculation with no caller-supplied engine results."""
    bundle = DashboardBundle.model_validate(bundle.model_dump(mode="json"))
    for scene in bundle.scenes:
        validate_scene(scene)
    source = source_data(bundle)
    source_hash = canonical_sha256(source)
    input_hash = canonical_sha256(
        {
            "source_review_hash": source_hash,
            "calculations": [c.model_dump(mode="json") for c in bundle.calculations],
            "calculator_version": CALCULATOR_VERSION,
        }
    )
    calculations = tuple(_calculate(bundle, spec) for spec in bundle.calculations)
    diagnostics = _diagnose_dashboard(bundle, input_hash)
    plots = build_dashboard_plots(bundle, calculations)
    description_comparisons = _compare_dashboard(bundle, plots, input_hash)
    plot_data = [g.model_dump(mode="json") for g in plots.geometries]
    maps = map_stage(bundle)
    placement_data = {
        "placements": [p.model_dump(mode="json") for p in plots.placements],
        "comparisons": [c.model_dump(mode="json") for c in plots.comparisons],
    }
    plot_input_hash = canonical_sha256(
        {"calculation_input": input_hash, "builder": plots.builder_version}
    )
    plot_output_hash = canonical_sha256(plot_data)
    map_input_hash = canonical_sha256(maps)
    placement_input_hash = canonical_sha256(
        {
            "geometry": plot_output_hash,
            "maps": map_input_hash,
            "placements": [p.model_dump(mode="json") for p in bundle.placements],
            "comparison_specs": [s.model_dump(mode="json") for s in bundle.comparison_specs],
            "builder": plots.builder_version,
        }
    )
    placement_output_hash = canonical_sha256(placement_data)
    presentation_hash = canonical_sha256(
        {
            "title": bundle.title,
            "presentation": bundle.presentation.model_dump(mode="json"),
            "scenarios": [s.model_dump(mode="json") for s in bundle.scenarios],
            "plot_view": bundle.plot_view.model_dump(mode="json") if bundle.plot_view else None,
            "plot_output_hash": plot_output_hash,
            "map_output_hash": map_input_hash,
            "placement_output_hash": placement_output_hash,
            "description_comparisons": [c.model_dump(mode="json") for c in description_comparisons],
        }
    )
    manifest = DashboardManifest(
        description_comparisons_input_hash=canonical_sha256(
            {
                "calculation_input_hash": input_hash,
                "specs": [s.model_dump(mode="json") for s in bundle.description_comparison_specs],
                "requests": [c.request.model_dump(mode="json") for c in description_comparisons],
                "placement_bindings": [c.placement_bindings for c in description_comparisons],
                "algorithm": COMPARISON_VERSION,
            }
        ),
        description_comparisons_output_hash=canonical_sha256(
            [c.model_dump(mode="json") for c in description_comparisons]
        ),
        diagnostics_input_hash=canonical_sha256(
            {"calculation_input_hash": input_hash, "algorithm": DIAGNOSTICS_VERSION}
        ),
        diagnostics_output_hash=canonical_sha256([d.model_dump(mode="json") for d in diagnostics]),
        calculator_version=CALCULATOR_VERSION,
        source_review_hash=source_hash,
        calculation_input_hash=input_hash,
        calculation_output_hash=canonical_sha256([r.model_dump(mode="json") for r in calculations]),
        presentation_hash=presentation_hash,
        source_review_complete=_source_complete(bundle),
        cache_reused=False,
        plot_input_hash=plot_input_hash,
        plot_output_hash=plot_output_hash,
        map_input_hash=map_input_hash,
        map_output_hash=map_input_hash,
        placement_input_hash=placement_input_hash,
        placement_output_hash=placement_output_hash,
    )
    return PreparedDashboard(
        bundle=bundle,
        calculations=calculations,
        manifest=manifest,
        plots=plots,
        diagnostics=diagnostics,
        description_comparisons=description_comparisons,
    )


def validate_prepared_dashboard(prepared: PreparedDashboard) -> PreparedDashboard:
    """Fresh deterministic validation for untrusted prepared payloads."""
    expected = calculate_dashboard(prepared.bundle)
    if (
        prepared.plots != expected.plots
        or prepared.diagnostics != expected.diagnostics
        or prepared.description_comparisons != expected.description_comparisons
        or prepared.calculations != expected.calculations
        or prepared.manifest.model_dump(exclude={"cache_reused"})
        != expected.manifest.model_dump(exclude={"cache_reused"})
    ):
        raise ValueError("Prepared dashboard results or hashes do not match deterministic inputs")
    return prepared


_DASHBOARD_SEAL = object()


def _checks_inputs_digest(prepared: PreparedDashboard) -> str:
    return canonical_sha256([[c.inputs for c in r.checks] for r in prepared.calculations])


@dataclass(frozen=True)
class ValidatedDashboardToken:
    """Opaque seal attesting a PreparedDashboard passed deterministic validation."""

    _prepared: PreparedDashboard = field(repr=False, compare=False)
    _seal: object = field(repr=False, compare=False)
    _inputs_digest: str = field(default="", repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._seal is not _DASHBOARD_SEAL:
            raise ValueError("ValidatedDashboardToken can only be created by mp_verify.dashboard")


def calculate_dashboard_with_token(
    bundle: DashboardBundle,
) -> tuple[PreparedDashboard, ValidatedDashboardToken]:
    """Compute a fresh deterministic dashboard and return a sealed validation token."""
    fresh = calculate_dashboard(bundle)
    return fresh, ValidatedDashboardToken(fresh, _DASHBOARD_SEAL, _checks_inputs_digest(fresh))


def seal_prepared_dashboard(
    prepared: PreparedDashboard, calculated_token: ValidatedDashboardToken
) -> ValidatedDashboardToken:
    """Verify ``prepared`` against a fresh calculation token and seal it."""
    if (
        not isinstance(calculated_token, ValidatedDashboardToken)
        or calculated_token._seal is not _DASHBOARD_SEAL
    ):
        raise ValueError("ValidatedDashboardToken can only be created by mp_verify.dashboard")
    if not isinstance(prepared, PreparedDashboard):
        raise TypeError("prepared must be a PreparedDashboard")
    if not isinstance(prepared.manifest, DashboardManifest):
        raise ValueError("Prepared dashboard manifest is invalid")
    if not isinstance(prepared.manifest.cache_reused, bool) or not isinstance(
        prepared.manifest.source_review_complete, bool
    ):
        raise ValueError("Prepared dashboard manifest is invalid")
    manifest = DashboardManifest.model_validate(
        prepared.manifest.model_dump(mode="python"), strict=True
    )
    if manifest != prepared.manifest:
        raise ValueError("Prepared dashboard manifest is invalid")
    expected = calculated_token._prepared
    if (
        prepared.bundle != expected.bundle
        or prepared.plots != expected.plots
        or prepared.diagnostics != expected.diagnostics
        or prepared.description_comparisons != expected.description_comparisons
        or prepared.calculations != expected.calculations
        or manifest.model_dump(exclude={"cache_reused"})
        != expected.manifest.model_dump(exclude={"cache_reused"})
    ):
        raise ValueError("Prepared dashboard results or hashes do not match deterministic inputs")
    inputs_digest = _checks_inputs_digest(prepared)
    if calculated_token._inputs_digest != inputs_digest:
        raise ValueError("Validated dashboard token no longer matches dashboard checks")
    return ValidatedDashboardToken(prepared, _DASHBOARD_SEAL, inputs_digest)


def is_validated_dashboard(
    prepared: PreparedDashboard, token: ValidatedDashboardToken | None
) -> bool:
    """Return True iff ``token`` is a genuine seal bound to ``prepared``."""
    if token is None:
        return False
    if (
        not isinstance(token, ValidatedDashboardToken)
        or token._seal is not _DASHBOARD_SEAL
        or token._prepared is not prepared
    ):
        raise ValueError("Validated dashboard token does not match the supplied dashboard")
    try:
        current_digest = _checks_inputs_digest(prepared)
    except (TypeError, ValueError) as exc:
        raise ValueError("Validated dashboard token no longer matches dashboard checks") from exc
    if token._inputs_digest != current_digest:
        raise ValueError("Validated dashboard token no longer matches dashboard checks")
    return True
