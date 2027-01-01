"""Core traverse computation and closure verification.

Implements the 8 verification guardrails:
A) Traverse closure
B) Interior angle validation
C) Parallelism checks
D) Curve consistency
E) Area reasonableness
F) Double-entry validation
G) Bearing reversal detection
H) Distance reasonableness

Quality and confidence scoring:
- Per-call quality rating (high/medium/low)
- Overall confidence score (0.0-1.0)
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import overload

import structlog
from mp_models import (
    AuditContext,
    CheckResult,
    ClosureResult,
    DeedCall,
    Point,
    SkippedCourse,
    Tract,
    TractType,
    is_boundary_tract,
    stated_areas_match,
    tract_kind,
)

from .checks import (
    block_curve_consistency as block_curve_consistency,
)
from .checks import (
    build_verification_checks as build_verification_checks,
)
from .checks import (
    check_bearing_reversals as check_bearing_reversals,
)
from .checks import (
    check_boundary_intersections as check_boundary_intersections,
)
from .checks import (
    check_curve_consistency as check_curve_consistency,
)
from .checks import (
    check_distance_reasonableness as check_distance_reasonableness,
)
from .checks import (
    check_interior_angles as check_interior_angles,
)
from .checks import (
    check_parallelism as check_parallelism,
)
from .checks import (
    chord_only_delta_detail as chord_only_delta_detail,
)
from .checks import (
    compare_double_entry as compare_double_entry,
)
from .checks import (
    evaluate_description_roles,
    evaluate_non_boundary_marks,
    evaluate_tract_role,
    tangent_chord_issue,
)
from .closing_curve import find_closing_curve
from .closure_audit import (
    _ROLE_CHECK_NAMES as _ROLE_CHECK_NAMES,
)
from .closure_audit import (
    _assemble_check_results,
    _collect_course_warnings,
    _CourseRecordSummary,
    _finalize_closure_result,
    _prepare_single_inputs,
)
from .closure_audit import (
    _block_skipped_closure as _block_skipped_closure,
)
from .closure_audit import (
    _merge_skips as _merge_skips,
)
from .closure_metrics import (
    _calculate_exception_area as _calculate_exception_area,
)
from .closure_metrics import (
    _compute_traverse_metrics,
)
from .closure_metrics import (
    calculate_area as calculate_area,
)
from .closure_metrics import (
    calculate_perimeter as calculate_perimeter,
)
from .closure_summary import get_closure_summary as get_closure_summary
from .confidence import (
    calculate_confidence_score as calculate_confidence_score,
)
from .confidence import (
    score_call_quality as score_call_quality,
)
from .tangents import stated_tangent
from .topology import CLOSURE_TOLERANCE_FT as CLOSURE_TOLERANCE_FT
from .traverse import CourseAnalysis, analyze_courses, traverse_positions

logger = structlog.get_logger(__name__)


def compute_traverse(
    calls: list[DeedCall],
    start_point: Point | None = None,
) -> list[Point]:
    """Compute the traverse path from calls (vertices only)."""
    return traverse_positions(calls, start_point)[0]


def _validate_non_negative_float(
    name: str, value: float | None, *, default: float | None = None
) -> float:
    """Validate a finite non-negative float, returning ``default`` when ``value`` is None."""
    if value is None and default is not None:
        return default
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        raise ValueError(f"{name} must be a finite non-negative number, got {value!r}")
    return float(value)


def skips_for_tract(
    tract: Tract, all_tracts: list[Tract], extra_skips: list[SkippedCourse]
) -> list[SkippedCourse]:
    """Every skip that applies to one tract of a multi-tract run.

    A tract's own skips apply, as do ``extra_skips`` labelled with it. A skip tied
    to no supplied tract cannot be placed, so it applies to every tract.
    """
    tract_labels = {t.label for t in all_tracts}
    unplaced = {skip.tract_label for skip in extra_skips} - tract_labels
    return _merge_skips(
        tract.skipped_courses,
        [skip for skip in extra_skips if skip.tract_label in (tract.label, *unplaced)],
    )


def _resolve_tract_stated_area(tract: Tract, stated_area_sq_ft: float) -> float:
    if tract.stated_area_sq_ft is None:
        return stated_area_sq_ft
    if stated_area_sq_ft > 0 and not stated_areas_match(stated_area_sq_ft, tract.stated_area_sq_ft):
        raise ValueError("stated_area_sq_ft conflicts with boundary tract stated_area_sq_ft.")
    return tract.stated_area_sq_ft


def verify_tract(
    calls: list[DeedCall],
    *,
    stated_area_sq_ft: float = 0.0,
    closure_tolerance_ft: float | None = None,
    double_entry_calls: list[DeedCall] | None = None,
    audit_context: AuditContext | None = None,
    skipped_courses: list[SkippedCourse] | None = None,
    tract: Tract | None = None,
) -> ClosureResult:
    """Check one independent tract using every standard verification guardrail.

    When ``tract`` is supplied, use its roles and stated area, and include its skipped
    courses alongside any explicitly supplied skips. An explicitly supplied positive
    area must agree with the tract's stated area.
    Without it, the calls' own marks block them: the role-review mark every call of a
    blocked deed carries, and the note every easement/exception tract's call carries.
    """
    stated_area_sq_ft = _validate_non_negative_float("stated_area_sq_ft", stated_area_sq_ft)
    tolerance = _validate_non_negative_float(
        "closure_tolerance_ft", closure_tolerance_ft, default=CLOSURE_TOLERANCE_FT
    )
    return _verify_tract(
        calls,
        stated_area_sq_ft=stated_area_sq_ft,
        closure_tolerance_ft=tolerance,
        double_entry_calls=double_entry_calls,
        audit_context=audit_context,
        skipped_courses=skipped_courses,
        tract=tract,
        deed_roles=evaluate_description_roles([tract]) if tract is not None else None,
    )


def _verify_tract(
    calls: list[DeedCall],
    *,
    stated_area_sq_ft: float,
    closure_tolerance_ft: float | None,
    double_entry_calls: list[DeedCall] | None = None,
    double_entry_override_errors: list[str] | None = None,
    audit_context: AuditContext | None,
    skipped_courses: list[SkippedCourse] | None,
    tract: Tract | None,
    deed_roles: CheckResult | None,
) -> ClosureResult:
    """``verify_tract`` with the deed-level role check computed over all its tracts."""
    role_checks = [
        check
        for check in (
            evaluate_tract_role(tract.label, tract.tract_type) if tract is not None else None,
            deed_roles,
        )
        if check is not None
    ]
    if tract is not None:
        stated_area_sq_ft = _resolve_tract_stated_area(tract, stated_area_sq_ft)
        skipped_courses = _merge_skips(tract.skipped_courses, skipped_courses or [])
        treat_exceptions_as_boundary = tract.tract_type == TractType.EXCEPTION
    else:
        non_tie = [c for c in calls if not c.is_tie_in]
        treat_exceptions_as_boundary = bool(non_tie) and all(c.is_exception for c in non_tie)
        if treat_exceptions_as_boundary and evaluate_non_boundary_marks(calls) is None:
            exc_role = evaluate_tract_role("exception", TractType.EXCEPTION)
            if exc_role is not None:
                role_checks.append(exc_role)
    return _verify_single(
        calls,
        stated_area_sq_ft=stated_area_sq_ft,
        closure_tolerance_ft=closure_tolerance_ft,
        double_entry_calls=double_entry_calls,
        double_entry_override_errors=double_entry_override_errors,
        audit_context=audit_context,
        skipped_courses=skipped_courses,
        role_checks=role_checks,
        treat_exceptions_as_boundary=treat_exceptions_as_boundary,
    )


def _verify_multi_tract(
    calls: list[DeedCall],
    tracts: list[Tract],
    *,
    stated_area_sq_ft: float,
    tolerance: float,
    double_entry_calls: list[DeedCall] | None,
    audit_context: AuditContext | None,
    skipped_courses: list[SkippedCourse] | None,
) -> list[ClosureResult]:
    """Verify every tract of a multi-tract deed and record per-tract audits."""
    boundary_tracts = [t for t in tracts if is_boundary_tract(t.tract_type)]
    has_exception = any(tract_kind(t.tract_type) == TractType.EXCEPTION.value for t in tracts)
    # Deed-level stated_area_sq_ft applies to a sole boundary tract only when no
    # EXCEPTION tract exists (with an exception, deed-level area is net, not gross).
    sole_boundary = boundary_tracts[0] if len(boundary_tracts) == 1 and not has_exception else None
    if sole_boundary is not None:
        # Reject conflicting input before changing the supplied audit context.
        _resolve_tract_stated_area(sole_boundary, stated_area_sq_ft)
    if audit_context is not None:
        # Reflect only the latest multi-tract run: drop the single-tract audit too.
        audit_context.verification_audit = None
        audit_context.tract_verification_audits = []
    labelled = _merge_skips(
        skipped_courses or [], audit_context.skipped_courses if audit_context else []
    )
    # Deed level: inferred roles among several descriptions (or the role-review
    # mark on the deed's calls) block every tract.
    deed_roles = evaluate_description_roles(tracts, calls)
    total_tract_calls = sum(len(t.calls) for t in tracts)
    deed_double_entry_mismatch: list[str] | None = None
    if double_entry_calls is not None and len(double_entry_calls) != total_tract_calls:
        deed_double_entry_mismatch = [
            f"Call count mismatch: {total_tract_calls} vs {len(double_entry_calls)} "
            "(multi-tract total)"
        ]
    results: list[ClosureResult] = []
    offset = 0
    for tract in tracts:
        tract_double_entry: list[DeedCall] | None = None
        if double_entry_calls is not None and deed_double_entry_mismatch is None:
            tract_double_entry = double_entry_calls[offset : offset + len(tract.calls)]
            offset += len(tract.calls)
        # Scratch context per tract so tracts never overwrite each other's audit.
        scratch = (
            audit_context.model_copy(update={"verification_audit": None, "skipped_courses": []})
            if audit_context is not None
            else None
        )
        result = _verify_tract(
            tract.calls,
            stated_area_sq_ft=stated_area_sq_ft if tract is sole_boundary else 0.0,
            closure_tolerance_ft=tolerance,
            double_entry_calls=tract_double_entry,
            double_entry_override_errors=deed_double_entry_mismatch,
            audit_context=scratch,
            skipped_courses=skips_for_tract(tract, tracts, labelled),
            tract=tract,
            deed_roles=deed_roles,
        )
        tract_audit = scratch.verification_audit if scratch is not None else None
        if audit_context is not None and tract_audit is not None:
            audit_context.tract_verification_audits.append(
                tract_audit.model_copy(update={"tract_label": tract.label})
            )
        results.append(result)
    return results


@overload
def verify_closure(
    calls: list[DeedCall],
    *,
    tracts: None = None,
    stated_area_sq_ft: float = ...,
    closure_tolerance_ft: float | None = ...,
    double_entry_calls: list[DeedCall] | None = ...,
    audit_context: AuditContext | None = ...,
    skipped_courses: list[SkippedCourse] | None = ...,
) -> ClosureResult: ...


@overload
def verify_closure(
    calls: list[DeedCall],
    *,
    tracts: list[Tract],
    stated_area_sq_ft: float = ...,
    closure_tolerance_ft: float | None = ...,
    double_entry_calls: list[DeedCall] | None = ...,
    audit_context: AuditContext | None = ...,
    skipped_courses: list[SkippedCourse] | None = ...,
) -> list[ClosureResult]: ...


def verify_closure(
    calls: list[DeedCall],
    *,
    tracts: list[Tract] | None = None,
    stated_area_sq_ft: float = 0.0,
    closure_tolerance_ft: float | None = None,
    double_entry_calls: list[DeedCall] | None = None,
    audit_context: AuditContext | None = None,
    skipped_courses: list[SkippedCourse] | None = None,
) -> ClosureResult | list[ClosureResult]:
    """Verify geometry and optionally check a matching independent entry's geometry."""
    stated_area_sq_ft = _validate_non_negative_float("stated_area_sq_ft", stated_area_sq_ft)
    tolerance = _validate_non_negative_float(
        "closure_tolerance_ft", closure_tolerance_ft, default=CLOSURE_TOLERANCE_FT
    )
    if tracts is not None:
        return _verify_multi_tract(
            calls,
            tracts,
            stated_area_sq_ft=stated_area_sq_ft,
            tolerance=tolerance,
            double_entry_calls=double_entry_calls,
            audit_context=audit_context,
            skipped_courses=skipped_courses,
        )
    return _verify_single(
        calls,
        stated_area_sq_ft=stated_area_sq_ft,
        closure_tolerance_ft=tolerance,
        double_entry_calls=double_entry_calls,
        audit_context=audit_context,
        skipped_courses=skipped_courses,
        role_checks=(),
    )


def _summarize_course_records(records: list[CourseAnalysis]) -> _CourseRecordSummary:
    positioned = [record.positioned for record in records]
    bad_chords = [record for record in records if record.bad_chord]
    unpositioned = [record for record in records if not record.positioned]
    downstream_courses: list[int | str] = (
        [record.call.course for record in records[unpositioned[0].index + 1 :]]
        if unpositioned
        else []
    )
    chord_only = [
        record
        for record in records
        if record.chord_only and not record.bad_chord and record.positioned
    ]
    # A chord-only curve whose stated tangent disagrees with its chord and radius
    # is reported as inconsistent, not merely as lacking a delta/arc.
    tangent_issues = {record.index: tangent_chord_issue(record.call) for record in chord_only}
    inconsistent_chord_indices = {i for i, issue in tangent_issues.items() if issue is not None}
    inconsistent_chord_courses: list[int | str] = [
        record.call.course for record in chord_only if record.index in inconsistent_chord_indices
    ]
    delta_not_stated_courses = [
        (record.call.course, stated_tangent(record.call) is not None)
        for record in chord_only
        if record.index not in inconsistent_chord_indices
    ]
    arc_undetermined = [r for r in records if r.arc_undetermined and not r.chord_only]
    return _CourseRecordSummary(
        positioned=positioned,
        bad_chords=bad_chords,
        unpositioned=unpositioned,
        downstream_courses=downstream_courses,
        chord_only=chord_only,
        tangent_issues=tangent_issues,
        inconsistent_chord_indices=inconsistent_chord_indices,
        inconsistent_chord_courses=inconsistent_chord_courses,
        delta_not_stated_courses=delta_not_stated_courses,
        has_computable_traverse=any(positioned),
        arc_undetermined=arc_undetermined,
    )


def _verify_single(
    calls: list[DeedCall],
    *,
    stated_area_sq_ft: float = 0.0,
    closure_tolerance_ft: float | None = None,
    double_entry_calls: list[DeedCall] | None = None,
    double_entry_override_errors: list[str] | None = None,
    audit_context: AuditContext | None = None,
    skipped_courses: list[SkippedCourse] | None = None,
    role_checks: Sequence[CheckResult] = (),
    treat_exceptions_as_boundary: bool = False,
) -> ClosureResult:
    """Single-tract verification; ``role_checks`` are internal (set by ``verify_tract``)."""
    stated_area = _validate_non_negative_float("stated_area_sq_ft", stated_area_sq_ft)
    tolerance = _validate_non_negative_float(
        "closure_tolerance_ft", closure_tolerance_ft, default=CLOSURE_TOLERANCE_FT
    )
    discrepancies = double_entry_override_errors
    if discrepancies is None and double_entry_calls is not None:
        discrepancies = compare_double_entry(calls, double_entry_calls)
        if not discrepancies:
            # Small accepted per-course differences can accumulate beyond closure tolerance.
            independent = _verify_single(
                double_entry_calls,
                stated_area_sq_ft=stated_area,
                closure_tolerance_ft=tolerance,
                audit_context=None,
                skipped_courses=None,
                treat_exceptions_as_boundary=treat_exceptions_as_boundary,
            )
            if not independent.is_fully_verified():
                details = [
                    f"{check.name}: {check.detail}"
                    for check in independent.checks
                    if check.status in {"failed", "blocked"}
                ]
                details.extend(
                    warning for warning in independent.warnings if warning not in details
                )
                discrepancies.append("Independent entry failed verification: " + "; ".join(details))
    inputs = _prepare_single_inputs(
        calls,
        stated_area_sq_ft=stated_area,
        tolerance=tolerance,
        audit_context=audit_context,
        skipped_courses=skipped_courses,
        role_checks=role_checks,
        treat_exceptions_as_boundary=treat_exceptions_as_boundary,
    )
    points, records = analyze_courses(inputs.main_calls)
    # A skipped course would change the gap, so nothing is placed by it.
    closing = None if inputs.skipped else find_closing_curve(records)
    if closing is not None and closing.ends_fit:
        inputs.main_calls[closing.index] = closing.placed
        points, records = analyze_courses(inputs.main_calls)
    summary = _summarize_course_records(records)
    warnings = _collect_course_warnings(calls, inputs.skipped, summary)
    if closing is not None and not closing.ends_fit:
        warnings.append(closing.suggestion())
    metrics = _compute_traverse_metrics(
        points,
        records,
        inputs.main_calls,
        inputs.exception_calls,
        has_chord_only=bool(summary.chord_only),
        has_arc_undetermined=bool(summary.arc_undetermined),
        has_unpositioned=bool(summary.unpositioned),
        has_computable_traverse=summary.has_computable_traverse,
        has_skipped=bool(inputs.skipped),
        tolerance=inputs.tolerance,
    )
    warnings.extend(metrics.warnings)

    check_results, angle_check_passed, curve_consistency_passed = _assemble_check_results(
        inputs=inputs,
        points=points,
        records=records,
        summary=summary,
        metrics=metrics,
        warnings=warnings,
        double_entry_discrepancies=discrepancies,
    )
    if closing is not None and closing.ends_fit:
        check_results = [*check_results, closing.check()]

    return _finalize_closure_result(
        calls=calls,
        points=points,
        records=records,
        summary=summary,
        metrics=metrics,
        check_results=check_results,
        angle_check_passed=angle_check_passed,
        curve_consistency_passed=curve_consistency_passed,
        warnings=warnings,
        audit_context=audit_context,
        analyze_fn=analyze_courses,
    )
