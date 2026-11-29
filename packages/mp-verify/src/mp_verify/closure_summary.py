"""Human-readable formatting for closure verification summaries."""

from __future__ import annotations

from mp_models import ClosureResult, DeedCall

from .confidence import score_call_quality

_CHECK_LABELS = {
    "traverse_closure": "Closure",
    "interior_angles": "Angles",
    "curve_consistency": "Curves",
}

_CHECK_STATUSES = {
    "passed": "PASS",
    "failed": "FAIL",
    "not_applicable": "NOT APPLICABLE",
    "blocked": "BLOCKED",
}


def _append_misclosure_lines(summary: list[str], result: ClosureResult) -> None:
    if result.misclosure_available:
        summary.append(f"Misclosure: {result.misclosure_ft:.4f} ft ({result.get_closure_status()})")
        summary.append(f"  X: {result.misclosure_x_ft:.4f} ft")
        summary.append(f"  Y: {result.misclosure_y_ft:.4f} ft")
    else:
        summary.append(f"Misclosure: not determined ({result.get_closure_status()})")

    if result.precision_ratio is not None and result.precision_ratio > 1e-10:
        ratio_inv = round(1.0 / result.precision_ratio)
        summary.append(f"  Precision: 1:{ratio_inv:,}")


def _append_checks_lines(summary: list[str], result: ClosureResult) -> None:
    summary.append("Verification Checks:")
    if result.checks:
        for check in result.checks:
            summary.append(
                f"  {_CHECK_LABELS.get(check.name, check.name)}: "
                f"{_CHECK_STATUSES[check.status]} \u2014 {check.detail}"
            )
    else:
        summary.append(f"  Closure: {'PASS' if result.closure_passed else 'FAIL'}")
        summary.append(f"  Angles: {'PASS' if result.angle_check_passed else 'FAIL'}")
        summary.append(f"  Curves: {'PASS' if result.curve_consistency_passed else 'FAIL'}")
    summary.append(f"Source review: {result.source_review_status} (independent of geometry checks)")


def _append_warnings_lines(summary: list[str], result: ClosureResult) -> None:
    if result.warnings:
        summary.append(f"Warnings ({len(result.warnings)}):")
        for warning in result.warnings:
            summary.append(f"  - {warning}")
    else:
        summary.append("No warnings.")


def _append_quality_lines(summary: list[str], calls: list[DeedCall]) -> None:
    quality_counts = {"high": 0, "medium": 0, "low": 0}
    for call in calls:
        q = call.quality or score_call_quality(call)
        quality_counts[q] += 1
    summary.append("")
    summary.append("Quality Breakdown:")
    for level in ("high", "medium", "low"):
        count = quality_counts[level]
        if count > 0:
            summary.append(f"  {level}: {count} call(s)")


def get_closure_summary(
    result: ClosureResult,
    calls: list[DeedCall] | None = None,
) -> str:
    """Generate a human-readable closure summary.

    Args:
        result: ClosureResult object.
        calls: Optional list of DeedCall objects for per-call quality breakdown.

    Returns:
        Formatted summary string.
    """
    summary: list[str] = []
    summary.append("=" * 60)
    summary.append("CLOSURE VERIFICATION SUMMARY")
    summary.append("=" * 60)
    _append_misclosure_lines(summary, result)

    summary.append("")
    summary.append(
        f"Area: {result.area_sq_ft:,.2f} sq ft ({result.area_acres:.4f} acres)"
        if result.area_available
        else "Area: not determined"
    )
    summary.append(
        f"Perimeter: {result.perimeter_ft:,.2f} ft"
        if result.perimeter_available
        else "Perimeter: not determined"
    )

    if result.confidence_score is not None:
        summary.append(f"Confidence: {result.confidence_score:.2f}")

    summary.append("")
    _append_checks_lines(summary, result)
    summary.append("")
    _append_warnings_lines(summary, result)

    if calls:
        _append_quality_lines(summary, calls)

    summary.append("")
    checkmark = "\u2713"
    status = f"FULLY VERIFIED {checkmark}" if result.is_fully_verified() else "NEEDS REVIEW"
    summary.append(f"Status: {status}")
    summary.append("=" * 60)

    return "\n".join(summary)
