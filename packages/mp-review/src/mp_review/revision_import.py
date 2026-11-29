"""Revision envelope validation, identity/corridor checks, and deterministic import."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mp_models.comparison import ComparisonDescription, ComparisonRequest
from mp_models.corridor import CorridorRequest
from mp_models.dashboard import DashboardBundle, DashboardEdit
from mp_models.plot_request import PlotCall, PlotRequest, PreparedPlot
from mp_models.relative import RelativeDescription
from mp_models.revisions import (
    DashboardRevision,
    PreparedRevision,
    PreparedRevisionCorridor,
    RevisionComparison,
    RevisionError,
    RevisionGeometry,
    RevisionPreparedCall,
    RevisionSourceChange,
    bind_baseline,
)
from mp_verify.comparison import compare_descriptions
from mp_verify.plot import prepare_plot, validate_prepared_plot

from .json_input import parse_json
from .relative import _invalid_number, _unique_object
from .revision_structured import _number, _prepare_calls, _supported_geometry


def _validate_identities(bundle: DashboardBundle, revision: DashboardRevision) -> None:
    if bind_baseline(bundle, revision.baseline.id) != revision.baseline:
        raise ValueError("Revision baseline hash mismatch")
    occurrences = {o.id: o for o in bundle.occurrences}
    calls = {c.id: c for c in bundle.calls}
    pages = {p.id: p for p in bundle.pages}
    evidence = {e.id: e for e in bundle.evidence}
    if {t.occurrence_id for t in revision.tracts} != set(occurrences):
        raise ValueError("Complete tract inventory required; use explicit remove")
    if revision.schema_version == "1.0" and any(
        e.structured_input is not None or e.action == "add" for e in revision.edits
    ):
        raise ValueError("Structured call editing requires revision schema 1.1")
    removed = {e.call_id for e in revision.edits if e.action == "remove"}
    for tract in revision.tracts:
        occurrence = occurrences[tract.occurrence_id]
        docs = {pages[p].document_id for p in occurrence.page_ids}
        own_calls = {c.id for c in bundle.calls if c.occurrence_id == occurrence.id}
        added_calls = {
            e.call_id
            for e in revision.edits
            if e.occurrence_id == occurrence.id and e.action == "add"
        }
        if revision.kind == "source_correction" and tract.action == "remove":
            raise ValueError(
                "Source correction tract removal requires separately supported source selection"
            )
        if tract.id != occurrence.parcel_id or set(tract.document_ids) != docs:
            raise ValueError("Tract document/parcel identity mismatch")
        # Removal is explicit even when an entire tract is removed.
        if set(tract.call_order) != (own_calls | added_calls) - removed:
            raise ValueError("Call identity mismatch; use explicit remove instead of missing input")
    tracts = {t.occurrence_id: t for t in revision.tracts}
    for edit in revision.edits:
        call = calls.get(edit.call_id)
        tombstone = edit.action == "remove" and call is None and edit.structured_input is not None
        if edit.action == "add" or tombstone:
            known_ids = {
                item.id
                for name in type(bundle).model_fields
                for item in (
                    getattr(bundle, name) if isinstance(getattr(bundle, name), tuple) else ()
                )
                if hasattr(item, "id")
            }
            if revision.schema_version not in ("1.1", "1.2") or edit.call_id in known_ids:
                raise ValueError(
                    "Added call/tombstone requires schema 1.1 or 1.2 and a distinct stable identity"
                )
            added_occurrence = occurrences.get(edit.occurrence_id)
            if (
                added_occurrence is None
                or added_occurrence.parcel_id != edit.tract_id
                or edit.document_id not in tracts[edit.occurrence_id].document_ids
            ):
                raise ValueError("Added call document/tract/occurrence identity mismatch")
        elif (
            call is None
            or call.occurrence_id != edit.occurrence_id
            or occurrences[edit.occurrence_id].parcel_id != edit.tract_id
            or pages[call.page_id].document_id != edit.document_id
        ):
            raise ValueError("Edited call document/tract/occurrence identity mismatch")
        if edit.page_id is not None and (
            edit.page_id not in occurrences[edit.occurrence_id].page_ids
            or pages[edit.page_id].document_id != edit.document_id
        ):
            raise ValueError("Unknown or cross-document source page")
        if tracts[edit.occurrence_id].action == "remove":
            raise ValueError("Removed tract cannot also contain call edits")
        for eid in edit.evidence_ids:
            ev = evidence.get(eid)
            if (
                ev is None
                or ev.occurrence_id != edit.occurrence_id
                or ev.call_id not in (None, edit.call_id)
            ):
                raise ValueError("Unknown or cross-call source evidence")
        for ref in edit.source_refs:
            if (
                ref.page_id not in occurrences[edit.occurrence_id].page_ids
                or pages[ref.page_id].document_id != edit.document_id
            ):
                raise ValueError("Unknown or cross-occurrence source page")
        if revision.kind == "source_correction" and (
            not edit.source_refs or not edit.rationale.strip()
        ):
            raise ValueError("Source corrections require page/quote source evidence and rationale")


def _parse_corridor_request(raw_request_json: str) -> CorridorRequest:
    payload = parse_json(
        raw_request_json, object_pairs_hook=_unique_object, parse_constant=_invalid_number
    )
    return CorridorRequest.model_validate(payload)


def _corridor_identity(request: CorridorRequest) -> tuple[Any, ...]:
    centerline = request.centerline

    def source_identity(reference: Any) -> tuple[Any, ...]:
        return (
            reference.source_id,
            reference.source_sha256,
            reference.occurrence_id,
            reference.page,
            reference.page_id,
            reference.crop_id,
            reference.span_id,
        )

    return (
        request.id,
        centerline.calculation_id,
        tuple(
            sorted(
                (call.id, call.occurrence_id, call.page_id, call.source_reference)
                for call in centerline.calls
            )
        ),
        tuple(sorted(width.id for width in request.widths)),
        tuple(
            sorted(
                (
                    width.id,
                    tuple(sorted(source_identity(ref) for ref in width.source_refs)),
                )
                for width in request.widths
            )
        ),
        tuple(sorted(source_identity(ref) for ref in request.construction_source_refs)),
    )


def _validate_corridor_inventory(
    revision: DashboardRevision, parent: PreparedRevision | None
) -> None:
    current = {corridor.id: corridor for corridor in revision.corridors}
    for corridor in revision.corridors:
        if corridor.action == "retain":
            try:
                request = _parse_corridor_request(corridor.raw_request_json)
            except (ValueError, TypeError, KeyError):
                continue
            if request.id != corridor.id:
                raise ValueError("Corridor request ID must match its stable revision ID")
    if parent is None:
        if revision.parent_revision_id is None and any(
            corridor.action == "remove" for corridor in revision.corridors
        ):
            raise ValueError("Corridor removal requires a parent corridor definition")
        return
    previous = {corridor.id: corridor for corridor in parent.revision.corridors}
    if not previous:
        if any(corridor.action == "remove" for corridor in revision.corridors):
            raise ValueError("Corridor removal requires a parent corridor definition")
        return
    if revision.schema_version != "1.2":
        raise ValueError("Parent corridor inventory requires revision schema 1.2")
    missing = set(previous) - set(current)
    if missing:
        raise ValueError("Revision corridor inventory is incomplete; use explicit remove")
    for corridor_id, old in previous.items():
        new = current[corridor_id]
        if new.action == "remove":
            if new.raw_request_json != old.raw_request_json:
                raise ValueError("Corridor removal tombstone must retain the original definition")
            continue
        if old.action == "remove":
            raise ValueError("Removed corridor identity cannot be reused")
        try:
            old_request = _parse_corridor_request(old.raw_request_json)
            new_request = _parse_corridor_request(new.raw_request_json)
        except (ValueError, TypeError, KeyError):
            # An incomplete edit remains an isolated draft; it cannot be delivered.
            continue
        if new_request.id != new.id or _corridor_identity(old_request) != _corridor_identity(
            new_request
        ):
            raise ValueError("Corridor identity or centerline provenance cannot be rebound")


def _prepare_corridors(revision: DashboardRevision) -> tuple[PreparedRevisionCorridor, ...]:
    from mp_verify.corridor import analyze_corridor, validate_corridor_result

    output = []
    for entry in revision.corridors:
        if entry.action == "remove":
            continue
        try:
            request = _parse_corridor_request(entry.raw_request_json)
            if request.id != entry.id:
                raise ValueError("Corridor request ID must match its stable revision ID")
            result = validate_corridor_result(analyze_corridor(request))
            supported = result.availability == "supported"
            output.append(
                PreparedRevisionCorridor(
                    id=entry.id,
                    state="computed" if supported else "draft",
                    request=request,
                    result=result,
                    reasons=() if supported else result.limitations[-1:],
                )
            )
        except (ValueError, TypeError, KeyError) as exc:
            output.append(
                PreparedRevisionCorridor(
                    id=entry.id,
                    state="draft",
                    reasons=(str(exc),),
                )
            )
    return tuple(output)


def _plots(
    bundle: DashboardBundle,
    revision: DashboardRevision | None,
    values: dict[str, dict[str, Any]],
    prepared_calls: tuple[RevisionPreparedCall, ...] = (),
    *,
    prepare_plot_fn: Callable[[PlotRequest], PreparedPlot] | None = None,
) -> tuple[RevisionGeometry, ...]:
    plot_fn = prepare_plot_fn or prepare_plot
    tracts = {t.occurrence_id: t for t in revision.tracts} if revision else {}
    records = {c.id: c for c in bundle.calls}
    output = []
    for calculation in bundle.calculations:
        tract = tracts.get(calculation.occurrence_id)
        if tract and tract.action == "remove":
            continue
        order = (
            tract.call_order
            if tract
            else tuple(c.id for c in bundle.calls if c.occurrence_id == calculation.occurrence_id)
        )
        if not order:
            raise ValueError("No calls remain for retained tract")
        plot_calls = []
        prepared_by_id = {c.id: c for c in prepared_calls}
        for cid in order:
            if cid in prepared_by_id:
                item = prepared_by_id[cid]
                if item.removed or item.role in ("reference", "omitted"):
                    continue
                plot_calls.append(
                    PlotCall(
                        id=cid,
                        call=item.call,
                        occurrence_id=item.occurrence_id,
                        page_id=item.page_id,
                        quote=item.quote or "",
                    )
                )
            else:
                record = records[cid]
                plot_calls.append(
                    PlotCall(
                        id=cid,
                        call=record.call,
                        occurrence_id=record.occurrence_id,
                        page_id=record.page_id,
                        quote=record.quote,
                    )
                )
        relative = calculation.relative
        if relative is not None:
            data = relative.model_dump(mode="json")
            if order != tuple(c.course_id for c in relative.courses) or (
                revision
                and any(
                    e.structured_input is not None
                    for e in revision.edits
                    if e.occurrence_id == calculation.occurrence_id
                )
            ):
                raise ValueError("Relative call remove/reorder requires fresh explicit constraints")
            for course in data["courses"]:
                edits = values.get(course["course_id"], {})
                if "bearing_azimuth_deg_from_north" in edits:
                    raise ValueError(
                        "Recorded-bearing edit cannot replace a relative angular constraint"
                    )
                if "distance_ft" in edits:
                    course["distance_ft"] = edits["distance_ft"]
                if "interior_angle_deg" in edits:
                    matches = [
                        c
                        for c in data["constraints"]
                        if c["kind"] == "interior" and c["to_course"] == course["course_id"]
                    ]
                    if len(matches) != 1:
                        raise ValueError("Angle edit requires one explicit interior constraint")
                    matches[0]["angle_deg"] = edits["interior_angle_deg"]
            relative = RelativeDescription.model_validate(data)
        elif any("interior_angle_deg" in values.get(cid, {}) for cid in order):
            raise ValueError("Angle edit requires an explicit relative interior constraint")
        plot = plot_fn(
            PlotRequest(
                title=revision.label if revision else bundle.title,
                calculation_id=calculation.id,
                calls=tuple(plot_calls),
                foot_definition=calculation.frame.foot_definition,
                relative=relative,
            )
        )
        output.append(
            RevisionGeometry(
                revision_id=revision.id if revision else "baseline",
                calculation_id=calculation.id,
                plot=plot,
            )
        )
    return tuple(output)


def _comparisons(
    bundle: DashboardBundle, revision: DashboardRevision, geometry: tuple[RevisionGeometry, ...]
) -> tuple[RevisionComparison, ...]:
    plots = {g.calculation_id: g.plot for g in geometry}
    output = []
    for spec in bundle.description_comparison_specs:
        try:
            if spec.left_placement_id or spec.right_placement_id or spec.scene_id:
                raise ValueError(
                    "Revised geometry invalidates placement-dependent comparison; fresh placement required"
                )
            if spec.left_calculation_id not in plots or spec.right_calculation_id not in plots:
                raise ValueError(
                    "Current draft or removed tract has no current geometry to compare"
                )
            request = ComparisonRequest(
                left=ComparisonDescription(
                    id=spec.left_calculation_id,
                    plot=plots[spec.left_calculation_id].request,
                    bearing_basis=spec.left_bearing_basis,
                ),
                right=ComparisonDescription(
                    id=spec.right_calculation_id,
                    plot=plots[spec.right_calculation_id].request,
                    bearing_basis=spec.right_bearing_basis,
                ),
                pairs=spec.pairs,
                tolerances=spec.tolerances,
                right_to_left_transform=spec.right_to_left_transform,
            )
            output.append(
                RevisionComparison(
                    id=spec.id, revision_id=revision.id, comparison=compare_descriptions(request)
                )
            )
        except ValueError as exc:
            output.append(
                RevisionComparison(id=spec.id, revision_id=revision.id, unavailable_reason=str(exc))
            )
    return tuple(output)


def _parse_revision_envelope(
    bundle: DashboardBundle,
    payload: DashboardRevision | dict[str, Any] | str | bytes,
    *,
    expected_revision_id: str | None = None,
    expected_generation: int | None = None,
) -> DashboardRevision:
    if isinstance(payload, (str, bytes)):
        payload = parse_json(
            payload, object_pairs_hook=_unique_object, parse_constant=_invalid_number
        )
    if isinstance(payload, DashboardRevision):
        payload = payload.model_dump(mode="json")
    revision = DashboardRevision.model_validate(payload)
    if expected_revision_id is not None and revision.id != expected_revision_id:
        raise ValueError("Save revision identity is stale or mismatched")
    if expected_generation is not None and revision.generation != expected_generation:
        raise ValueError("Save generation is stale or mismatched")
    _validate_identities(bundle, revision)
    return revision


def import_revision(
    bundle: DashboardBundle,
    payload: DashboardRevision | dict[str, Any] | str | bytes,
    *,
    expected_revision_id: str | None = None,
    expected_generation: int | None = None,
    last_valid: PreparedRevision | None = None,
    prepare_plot_fn: Callable[[PlotRequest], PreparedPlot] | None = None,
) -> PreparedRevision:
    """Validate an envelope; domain-invalid form values remain an exact recoverable draft."""
    revision = _parse_revision_envelope(
        bundle,
        payload,
        expected_revision_id=expected_revision_id,
        expected_generation=expected_generation,
    )
    values: dict[str, dict[str, Any]] = {}
    errors = []
    parsed = []
    source_changes = []
    records = {c.id: c for c in bundle.calls}
    for edit in revision.edits:
        if edit.action == "remove" or edit.structured_input is not None:
            continue
        numeric: dict[str, Any] = {}
        for field, raw in edit.raw_fields.items():
            if field == "notes":
                numeric[field] = raw
                continue
            try:
                numeric[field] = _number(raw, field)
            except ValueError as exc:
                errors.append(RevisionError(call_id=edit.call_id, field=field, message=str(exc)))
        values[edit.call_id] = numeric
        geometry_edits = {k: v for k, v in numeric.items() if k != "notes"}
        if geometry_edits:
            parsed.append(
                DashboardEdit(
                    call_id=edit.call_id,
                    rationale=edit.rationale or "Unresolved draft rationale",
                    evidence_ids=edit.evidence_ids,
                    **geometry_edits,
                )
            )
    prepared_calls = _prepare_calls(bundle, revision, values, errors)
    if revision.kind == "source_correction":
        prepared_by_id = {c.id: c for c in prepared_calls}
        for edit in revision.edits:
            old = records.get(edit.call_id)
            current_call = prepared_by_id[edit.call_id]
            source_changes.append(
                RevisionSourceChange(
                    call_id=edit.call_id,
                    previous_quote=old.quote if old else "",
                    revised_quote="\n".join(ref.quote for ref in edit.source_refs),
                    previous_call=old.call if old else None,
                    revised_call=None if edit.action == "remove" else current_call.call,
                    source_refs=edit.source_refs,
                )
            )
    fallback: tuple[RevisionGeometry, ...] = ()
    if last_valid is not None:
        if (
            last_valid.revision.baseline != revision.baseline
            or revision.parent_revision_id != last_valid.revision.id
        ):
            raise ValueError("Last-valid geometry must belong to the explicit parent revision")
    _validate_corridor_inventory(revision, last_valid)
    corridor_results = _prepare_corridors(revision)
    if last_valid is not None:
        candidates = last_valid.current_geometry or last_valid.last_valid_geometry
        for geometry in candidates:
            validate_prepared_plot(geometry.plot)
        fallback = candidates
    else:
        try:
            fallback = tuple(
                g.model_copy(update={"revision_id": revision.baseline.id})
                for g in _plots(bundle, None, {}, prepare_plot_fn=prepare_plot_fn)
                if _supported_geometry(g)
            )
        except ValueError:
            pass  # Baseline itself can have unresolved geometry.
    current: tuple[RevisionGeometry, ...] = ()
    if not errors:
        try:
            current = _plots(
                bundle, revision, values, prepared_calls, prepare_plot_fn=prepare_plot_fn
            )
            if not all(_supported_geometry(g) for g in current):
                raise ValueError("Current revision geometry is incomplete or unsupported")
        except ValueError as exc:
            errors.append(RevisionError(field="geometry", message=str(exc)))
    return PreparedRevision(
        revision=revision,
        state="draft" if errors else "parsed",
        errors=tuple(errors),
        parsed_edits=tuple(parsed),
        prepared_calls=prepared_calls,
        current_geometry=current if not errors else (),
        last_valid_geometry=fallback,
        source_changes=tuple(source_changes),
        comparisons=_comparisons(bundle, revision, current if not errors else ()),
        corridor_results=corridor_results,
    )
