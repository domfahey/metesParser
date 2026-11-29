"""Warning collection, check assembly, curve block assembly, and audit recording."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from mp_models import (
    DESCRIPTION_ROLES_CHECK,
    NON_BOUNDARY_CHECK,
    AuditContext,
    CheckResult,
    ClosureResult,
    DeedCall,
    Point,
    SkippedCourse,
    VerificationAudit,
    invalid_stated_area_notes,
    unapplied_exceptions,
)

from .checks import (
    block_curve_consistency,
    build_verification_checks,
    check_bearing_reversals,
    check_boundary_intersections,
    check_curve_consistency,
    check_distance_reasonableness,
    check_interior_angles,
    check_parallelism,
    chord_only_delta_detail,
    compare_double_entry,
    evaluate_description_roles,
    evaluate_non_boundary_marks,
)
from .closure_metrics import _TraverseMetrics
from .confidence import calculate_confidence_score
from .tangents import has_determined_direction, is_spiral
from .traverse import CourseAnalysis

# The role checks ``verify_tract`` derives from a tract; each only ever blocks.
_ROLE_CHECK_NAMES = frozenset({NON_BOUNDARY_CHECK, DESCRIPTION_ROLES_CHECK})


@dataclass(frozen=True)
class _PreparedSingleInputs:
    stated_area_sq_ft: float
    tolerance: float
    role_checks: list[CheckResult]
    skipped: list[SkippedCourse]
    main_calls: list[DeedCall]
    exception_calls: list[DeedCall]


@dataclass(frozen=True)
class _CourseRecordSummary:
    positioned: list[bool]
    bad_chords: list[CourseAnalysis]
    unpositioned: list[CourseAnalysis]
    downstream_courses: list[int | str]
    chord_only: list[CourseAnalysis]
    tangent_issues: dict[int, str | None]
    inconsistent_chord_indices: set[int]
    inconsistent_chord_courses: list[int | str]
    delta_not_stated_courses: list[tuple[int, bool]]
    has_computable_traverse: bool
    arc_undetermined: list[CourseAnalysis]


def _merge_skips(*groups: list[SkippedCourse]) -> list[SkippedCourse]:
    """Combine skip records from every source once, preserving order."""
    merged: list[SkippedCourse] = []
    for group in groups:
        merged.extend(skip for skip in group if skip not in merged)
    return merged


def _block_skipped_closure(
    checks: list[CheckResult], skipped: list[SkippedCourse]
) -> list[CheckResult]:
    """Block traverse closure: the extracted calls omit courses the deed states."""
    detail = "Traverse closure not determined: extraction skipped course(s) " + ", ".join(
        str(skip.course) for skip in skipped
    )
    return [
        CheckResult(
            name="traverse_closure",
            status="blocked",
            reason="skipped_courses",
            detail=detail,
            inputs={"skipped_course_count": len(skipped)},
        )
        if check.name == "traverse_closure"
        else check
        for check in checks
    ]


def _prepare_single_inputs(
    calls: list[DeedCall],
    *,
    stated_area_sq_ft: float,
    tolerance: float,
    audit_context: AuditContext | None,
    skipped_courses: list[SkippedCourse] | None,
    role_checks: Sequence[CheckResult],
    treat_exceptions_as_boundary: bool,
) -> _PreparedSingleInputs:
    if any(c.name not in _ROLE_CHECK_NAMES or c.status != "blocked" for c in role_checks):
        raise ValueError(
            "role_checks must be blocked non_boundary_tract or description_roles_inferred checks"
        )
    present = {c.name for c in role_checks}
    derived = (
        evaluate_non_boundary_marks(calls) if NON_BOUNDARY_CHECK not in present else None,
        evaluate_description_roles((), calls) if DESCRIPTION_ROLES_CHECK not in present else None,
    )
    merged_roles = [*role_checks, *(check for check in derived if check is not None)]
    skipped = _merge_skips(
        skipped_courses or [], audit_context.skipped_courses if audit_context else []
    )
    main_calls = [
        c for c in calls if (treat_exceptions_as_boundary or not c.is_exception) and not c.is_tie_in
    ]
    exception_calls = [] if treat_exceptions_as_boundary else [c for c in calls if c.is_exception]
    return _PreparedSingleInputs(
        stated_area_sq_ft=stated_area_sq_ft,
        tolerance=tolerance,
        role_checks=merged_roles,
        skipped=skipped,
        main_calls=main_calls,
        exception_calls=exception_calls,
    )


def _collect_course_warnings(
    calls: list[DeedCall],
    skipped: list[SkippedCourse],
    summary: _CourseRecordSummary,
) -> list[str]:
    warnings: list[str] = [
        f"Course {skip.course}: skipped malformed course {skip.source_excerpt.strip()!r} "
        f"({skip.error_type}); closure, area and perimeter are not determined"
        for skip in skipped
    ]
    warnings.extend(
        f"Course {call.course}: stated exception {wording!r} is not applied; closure, "
        "area and perimeter describe the boundary before the exception, not the "
        "deed's net parcel"
        for call in calls
        for wording in unapplied_exceptions(call.notes)
    )
    warnings.extend(
        f"Course {call.course}: invalid stated area ({detail}); requires source review"
        for call in calls
        for detail in invalid_stated_area_notes(call.notes)
    )
    for record in summary.bad_chords:
        warnings.append(
            f"Course {record.call.course}: unparseable chord bearing {record.call.chord_bearing!r}; "
            "curve geometry blocked"
        )
    for record in summary.unpositioned:
        if is_spiral(record.call) and not record.bad_chord:
            warnings.append(
                f"Course {record.call.course}: spiral cannot be positioned (no stated chord "
                "bearing and length; never treated as a circular arc or straight line); "
                "closure, area and perimeter are not determined"
            )
        elif not record.bad_chord and not record.feasible_chord:
            warnings.append(
                f"Course {record.call.course}: curve cannot be positioned (chord length "
                "exceeds twice the radius); closure, area and perimeter are not determined"
            )
        elif record.bad_chord:
            warnings.append(
                f"Course {record.call.course}: curve cannot be positioned (unparseable "
                "chord bearing); closure, area and perimeter are not determined"
            )
        else:
            warnings.append(
                f"Course {record.call.course}: course cannot be positioned (no usable "
                "bearing or endpoint); closure, area and perimeter are not determined"
            )
    if summary.downstream_courses:
        warnings.append(
            f"Course(s) {', '.join(str(c) for c in summary.downstream_courses)} follow an unpositioned "
            "course; absolute positions and misclosure are not determined"
        )
    if not summary.has_computable_traverse:
        warnings.append(
            "No computable traverse \u2014 all calls lack bearings (cardinal-only or empty)"
        )
    for record in summary.chord_only:
        reason = (
            "stated tangent, chord and radius are inconsistent"
            if record.index in summary.inconsistent_chord_indices
            else "curve delta/arc not stated"
        )
        warnings.append(
            f"Course {record.call.course}: {reason} - positioned by chord only; "
            "arc, area and perimeter are not determined"
        )
    for record in summary.arc_undetermined:
        warnings.append(
            f"Course {record.call.course}: spiral positioned by its stated chord only - "
            "arc shape, area and perimeter are not determined"
        )
    return warnings


def _collect_advisory_warnings(
    *,
    calls: list[DeedCall],
    main_calls: list[DeedCall],
    exception_calls: list[DeedCall],
    records: list[CourseAnalysis],
    warnings: list[str],
    stated_area_sq_ft: float,
    area_sq_ft: float,
    area_available: bool,
    double_entry_calls: list[DeedCall] | None,
    double_entry_override_errors: list[str] | None,
) -> tuple[bool, list[str]]:
    meander_calls = [c for c in main_calls if c.is_meander]
    if meander_calls:
        course_nums = ", ".join(str(c.course) for c in meander_calls)
        warnings.append(
            f"{len(meander_calls)} meander/water boundary call(s) "
            f"(courses {course_nums}) may affect closure accuracy"
        )
    indefinite_calls = [record.call for record in records if record.indefinite]
    if indefinite_calls:
        course_nums = ", ".join(str(c.course) for c in indefinite_calls)
        warnings.append(
            f"{len(indefinite_calls)} indefinite call(s) "
            f"(courses {course_nums}) have vague direction without precise bearing"
        )

    discrepancies: list[str] = []
    double_entry_performed = False
    if double_entry_override_errors is not None:
        double_entry_performed = True
        discrepancies = list(double_entry_override_errors)
        warnings.extend(f"Double-entry discrepancy: {d}" for d in discrepancies)
    elif double_entry_calls is not None:
        double_entry_performed = True
        discrepancies = compare_double_entry(calls, double_entry_calls)
        warnings.extend(f"Double-entry discrepancy: {d}" for d in discrepancies)

    if stated_area_sq_ft > 0 and area_available:
        area_diff_pct = abs(area_sq_ft - stated_area_sq_ft) / stated_area_sq_ft * 100
        if area_diff_pct > 5.0:
            warnings.append(
                f"Computed area differs from stated by {area_diff_pct:.1f}% "
                f"(computed: {area_sq_ft:.1f} sq ft, stated: {stated_area_sq_ft:.1f} sq ft)"
            )

    incomplete = [r for r in records if not r.determined_direction and not r.positioned]
    if incomplete:
        warnings.append(
            f"{len(incomplete)} call(s) have incomplete bearings (cardinal-only or meanders)"
        )
    if exception_calls:
        exception_incomplete = [c for c in exception_calls if not has_determined_direction(c)]
        if exception_incomplete:
            warnings.append(
                f"Exception tract has {len(exception_incomplete)} incomplete bearing(s)"
            )
    return double_entry_performed, discrepancies


def _build_curve_blocks(
    records: list[CourseAnalysis], summary: _CourseRecordSummary
) -> list[tuple[str, str]]:
    curve_blocks: list[tuple[str, str]] = []
    if summary.inconsistent_chord_courses:
        curve_blocks.append(
            (
                "curve_tangent_chord_inconsistent",
                "Stated tangent, chord and radius are inconsistent; "
                "positioned by chord only on course(s) "
                + ", ".join(str(c) for c in summary.inconsistent_chord_courses),
            )
        )
    if summary.delta_not_stated_courses:
        curve_blocks.append(
            ("curve_delta_not_stated", chord_only_delta_detail(summary.delta_not_stated_courses))
        )
    if summary.bad_chords:
        curve_blocks.append(
            (
                "invalid_chord_bearing",
                "Unparseable chord bearing on course(s) "
                + ", ".join(str(record.call.course) for record in summary.bad_chords),
            )
        )
    spiral_courses = [record.call.course for record in records if is_spiral(record.call)]
    if spiral_courses:
        # Circular L = R*delta and chord formulas do not apply to a spiral: never
        # passed or failed by them, its geometry is reported as unverified.
        curve_blocks.append(
            (
                "spiral_geometry_unverified",
                "Spiral geometry is not verified (circular curve formulas do not apply) "
                "on course(s) " + ", ".join(str(c) for c in spiral_courses),
            )
        )
    return curve_blocks


def _assemble_check_results(
    *,
    calls: list[DeedCall],
    inputs: _PreparedSingleInputs,
    points: list[Point],
    records: list[CourseAnalysis],
    summary: _CourseRecordSummary,
    metrics: _TraverseMetrics,
    warnings: list[str],
    double_entry_calls: list[DeedCall] | None,
    double_entry_override_errors: list[str] | None,
) -> tuple[list[CheckResult], bool, bool]:
    angle_check_passed = check_interior_angles(inputs.main_calls, points)
    curve_consistency_passed, curve_warnings = check_curve_consistency(
        inputs.main_calls, tangent_issues=summary.tangent_issues
    )
    warnings.extend(curve_warnings)
    parallel_warnings = check_parallelism(inputs.main_calls)
    warnings.extend(parallel_warnings)
    intersection_warnings = check_boundary_intersections(
        inputs.main_calls, points, closure_tolerance_ft=inputs.tolerance
    )
    warnings.extend(intersection_warnings)
    reversal_warnings = check_bearing_reversals(inputs.main_calls)
    warnings.extend(reversal_warnings)
    distance_warnings = check_distance_reasonableness(inputs.main_calls)
    warnings.extend(distance_warnings)

    double_entry_performed, discrepancies = _collect_advisory_warnings(
        calls=calls,
        main_calls=inputs.main_calls,
        exception_calls=inputs.exception_calls,
        records=records,
        warnings=warnings,
        stated_area_sq_ft=inputs.stated_area_sq_ft,
        area_sq_ft=metrics.area_sq_ft,
        area_available=metrics.area_available,
        double_entry_calls=double_entry_calls,
        double_entry_override_errors=double_entry_override_errors,
    )
    check_results = build_verification_checks(
        inputs.main_calls,
        closure_passed=metrics.closure_passed,
        misclosure=metrics.misclosure,
        tolerance=inputs.tolerance,
        curve_consistency_passed=curve_consistency_passed,
        parallel_warnings=parallel_warnings,
        intersection_warnings=intersection_warnings,
        reversal_warnings=reversal_warnings,
        distance_warnings=distance_warnings,
        stated_area_sq_ft=inputs.stated_area_sq_ft,
        area_sq_ft=metrics.area_sq_ft,
        area_available=metrics.area_available,
        misclosure_available=metrics.misclosure_available,
        positioned=summary.positioned,
        double_entry_performed=double_entry_performed,
        discrepancies=discrepancies,
        curve_issues=curve_warnings,
    )
    curve_blocks = _build_curve_blocks(records, summary)
    if curve_blocks:
        check_results = block_curve_consistency(check_results, curve_blocks)
        curve_consistency_passed = False
    if inputs.skipped:
        check_results = _block_skipped_closure(check_results, inputs.skipped)
    for role_check in inputs.role_checks:
        check_results = [*check_results, role_check]
        warnings.append(role_check.detail)
    return check_results, angle_check_passed, curve_consistency_passed


def _record_verification_audit(
    audit_context: AuditContext | None,
    closure_result: ClosureResult,
    check_results: list[CheckResult],
    *,
    misclosure: float,
    misclosure_available: bool,
    area_sq_ft: float,
    area_acres: float,
    area_available: bool,
    perimeter: float,
    perimeter_available: bool,
    confidence: float,
) -> None:
    if audit_context is None:
        return
    # Reflect only the latest single-tract run: drop any multi-tract audits.
    audit_context.tract_verification_audits = []
    if perimeter and (misclosure / perimeter) > 1e-10:
        precision_ratio_str = f"1:{round(1.0 / (misclosure / perimeter))}"
    else:
        precision_ratio_str = "N/A"
    audit_context.verification_audit = VerificationAudit(
        checks=check_results,
        closure_summary={
            "misclosure_ft": misclosure if misclosure_available else "not determined",
            "precision_ratio": precision_ratio_str,
            "area_sq_ft": area_sq_ft if area_available else "not determined",
            "area_acres": area_acres if area_available else "not determined",
            "perimeter_ft": perimeter if perimeter_available else "not determined",
            "confidence_score": confidence,
            "status": closure_result.get_closure_status(),
            "geometry_verified": closure_result.geometry_verified,
            "source_review_status": closure_result.source_review_status,
        },
    )


def _finalize_closure_result(
    *,
    calls: list[DeedCall],
    points: list[Point],
    records: list[CourseAnalysis],
    summary: _CourseRecordSummary,
    metrics: _TraverseMetrics,
    check_results: list[CheckResult],
    angle_check_passed: bool,
    curve_consistency_passed: bool,
    warnings: list[str],
    audit_context: AuditContext | None,
    analyze_fn: Callable[[list[DeedCall]], tuple[list[Point], list[CourseAnalysis]]],
) -> ClosureResult:
    closure_result = ClosureResult(
        misclosure_x_ft=metrics.misclosure_x,
        misclosure_y_ft=metrics.misclosure_y,
        misclosure_ft=metrics.misclosure,
        misclosure_available=metrics.misclosure_available,
        area_sq_ft=metrics.area_sq_ft,
        area_acres=metrics.area_acres,
        perimeter_ft=metrics.perimeter,
        perimeter_available=metrics.perimeter_available,
        area_available=metrics.area_available,
        closure_passed=metrics.closure_passed,
        angle_check_passed=angle_check_passed,
        curve_consistency_passed=curve_consistency_passed,
        checks=check_results,
        warnings=warnings,
        points=points,
        precision_ratio=metrics.misclosure / metrics.perimeter if metrics.perimeter else None,
    )
    analysis = {id(record.call): record for record in records}
    others = [c for c in calls if id(c) not in analysis]
    if others:
        analysis.update({id(record.call): record for record in analyze_fn(others)[1]})
    confidence = calculate_confidence_score(
        closure_result,
        calls,
        [analysis[id(c)].chord_positioned for c in calls],
        [analysis[id(c)].indefinite for c in calls],
        summary.positioned,
    )
    closure_result = closure_result.model_copy(update={"confidence_score": confidence})
    _record_verification_audit(
        audit_context,
        closure_result,
        check_results,
        misclosure=metrics.misclosure,
        misclosure_available=metrics.misclosure_available,
        area_sq_ft=metrics.area_sq_ft,
        area_acres=metrics.area_acres,
        area_available=metrics.area_available,
        perimeter=metrics.perimeter,
        perimeter_available=metrics.perimeter_available,
        confidence=confidence,
    )
    return closure_result
