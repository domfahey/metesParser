"""Curve consistency, chord/tangent/radial cross-checks, and curve block helpers."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping

from mp_bearing import (
    arc_length_tolerance_ft,
    bearing_difference_uncertainty_rad,
    chord_length_tolerance_ft,
    deflection_chord_tolerance_ft,
    tangent_chord_deflection,
    tangent_chord_tolerance_deg,
)
from mp_models import CheckResult, DeedCall

from .tangents import (
    chord_is_feasible,
    curve_sweep,
    is_spiral,
    parse_chord,
    radial_implied_tangent,
    radial_tangent_in,
    stated_sweep_with_error,
)


def chord_only_delta_detail(courses: list[tuple[int, bool]]) -> str:
    """Describe chord-only curves whose delta/arc is not stated.

    Each entry is (course, tangent_stated). Without a tangent, radius and chord
    alone leave the minor or major arc ambiguous. With a stated tangent the arc is
    determined, but its delta/arc is not stated and verification does not derive it.
    """
    without_tangent = [str(course) for course, tangent in courses if not tangent]
    with_tangent = [str(course) for course, tangent in courses if tangent]
    parts = []
    if without_tangent:
        parts.append(
            "Curve delta/arc not stated (minor or major arc ambiguous); "
            "positioned by chord only on course(s) " + ", ".join(without_tangent)
        )
    if with_tangent:
        parts.append(
            "Curve delta/arc not stated and not derived from the stated tangent and chord; "
            "positioned by chord only on course(s) " + ", ".join(with_tangent)
        )
    return "; ".join(parts)


def block_curve_consistency(
    checks: list[CheckResult],
    blocks: list[tuple[str, str]],
) -> list[CheckResult]:
    """Downgrade curve_consistency to blocked for every applicable (reason, detail) block.

    A failed curve check stays failed: a detected inconsistency is stronger than a
    missing input. Otherwise all supplied reasons and details are combined, so no
    block silently overwrites another.
    """
    if not blocks:
        return checks
    return [
        CheckResult(
            name="curve_consistency",
            status="blocked",
            reason=",".join(reason for reason, _ in blocks),
            detail="; ".join(detail for _, detail in blocks),
        )
        if check.name == "curve_consistency" and check.status != "failed"
        else check
        for check in checks
    ]


def tangent_chord_issue(call: DeedCall) -> str | None:
    """Return why a curve's stated tangent, chord bearing and radius disagree, if they do.

    Applies when the call states a tangent azimuth (not non-tangent), a parseable
    chord bearing and a curve direction. The chord deflects from the tangent by
    half the delta toward the curve, so the deflection must be on the curve's side,
    the stated chord must equal 2R*sin(deflection), and a stated delta (or the one
    implied by arc / radius) must be twice the deflection.
    """
    if (
        is_spiral(call)
        or call.non_tangent
        or call.curve_dir not in ("left", "right")
        or call.bearing_azimuth_deg_from_north is None
        or call.chord_bearing is None
    ):
        return None
    chord_az = parse_chord(call)
    if chord_az is None:
        return None
    deflection = tangent_chord_deflection(
        call.bearing_azimuth_deg_from_north, chord_az, call.curve_dir
    )
    prefix = f"Course {call.course}: stated tangent, chord and radius are inconsistent"
    defl_error = bearing_difference_uncertainty_rad(call.bearing_azimuth_deg_from_north, chord_az)
    if deflection <= 0.0:
        return f"{prefix} (chord bearing is not on the {call.curve_dir} side of the tangent)"
    radius = call.radius_ft
    if radius is not None and radius > 0.0 and call.chord_length_ft is not None:
        expected_chord = 2.0 * radius * math.sin(math.radians(deflection))
        if abs(call.chord_length_ft - expected_chord) > deflection_chord_tolerance_ft(
            radius, deflection, defl_error
        ):
            return (
                f"{prefix} (chord: {call.chord_length_ft:.2f}, expected from tangent-to-chord "
                f"deflection {deflection:.6f}\u00b0 and radius: {expected_chord:.2f})"
            )
    delta, delta_error = stated_sweep_with_error(call)
    if delta is not None and abs(deflection - delta / 2.0) > tangent_chord_tolerance_deg(
        delta_error, defl_error
    ):
        return (
            f"{prefix} (delta {delta:.6f}\u00b0 is not twice the tangent-to-chord "
            f"deflection {deflection:.6f}\u00b0)"
        )
    return None


def radial_chord_issue(call: DeedCall) -> str | None:
    """Return why a non-tangent curve's radial and chord bearings disagree, if they do.

    Both fix the starting tangent (radial -/+ 90 and chord -/+ delta/2); they must
    agree within the rounding-aware angular tolerance.
    """
    radial_in = radial_tangent_in(call)
    sweep = curve_sweep(call)
    if radial_in is None or sweep is None or call.chord_bearing is None:
        return None
    chord_az = parse_chord(call)
    if chord_az is None:
        return None
    sign = 1.0 if call.curve_dir == "right" else -1.0
    chord_in = (chord_az - sign * sweep / 2.0) % 360.0
    diff = abs(radial_in - chord_in) % 360.0
    diff = min(diff, 360.0 - diff)
    _, delta_error = stated_sweep_with_error(call)
    err = bearing_difference_uncertainty_rad(radial_in, chord_in)
    if diff > tangent_chord_tolerance_deg(delta_error, err):
        return (
            f"Course {call.course}: stated radial and chord bearings are inconsistent "
            f"(tangent {radial_in:.4f}\u00b0 from radial, {chord_in:.4f}\u00b0 from chord "
            "and sweep)"
        )
    return None


def radial_tangent_issue(call: DeedCall) -> str | None:
    """Return why a tangent curve's stated tangent and radial bearings disagree, if they do."""
    if (
        is_spiral(call)
        or call.non_tangent
        or call.bearing_azimuth_deg_from_north is None
        or call.curve_dir not in ("left", "right")
    ):
        return None
    implied = radial_implied_tangent(call)
    if implied is None:
        return None
    stated = call.bearing_azimuth_deg_from_north
    diff = abs(implied - stated) % 360.0
    diff = min(diff, 360.0 - diff)
    _, delta_error = stated_sweep_with_error(call)
    err = bearing_difference_uncertainty_rad(implied, stated)
    if diff > tangent_chord_tolerance_deg(delta_error, err):
        return (
            f"Course {call.course}: stated tangent and radial bearings are inconsistent "
            f"(tangent {stated:.4f}\u00b0 stated, {implied:.4f}\u00b0 from radial)"
        )
    return None


def _check_single_curve_consistency(
    index: int,
    call: DeedCall,
    tangent_issues: Mapping[int, str | None] | None,
    tangent_chord_fn: Callable[[DeedCall], str | None],
) -> list[str]:
    """Validate circular curve element consistency for a single course."""
    if not call.is_curve() or is_spiral(call) or call.radius_ft is None:
        return []

    def _tangent_issue() -> str | None:
        if tangent_issues is not None and index in tangent_issues:
            return tangent_issues[index]
        return tangent_chord_fn(call)

    delta_deg, delta_error_rad = stated_sweep_with_error(call)
    warnings: list[str] = []

    if call.delta_deg is None:
        if delta_deg is not None:
            if delta_deg > 360.0:
                return [f"Course {call.course}: arc length exceeds full circle"]
        else:
            if not chord_is_feasible(call):
                assert call.chord_length_ft is not None
                warnings.append(
                    f"Course {call.course}: chord length exceeds twice the radius "
                    f"(chord: {call.chord_length_ft:.2f}, radius: {call.radius_ft:.2f})"
                )
            for issue in (_tangent_issue(), radial_tangent_issue(call)):
                if issue:
                    warnings.append(issue)
            return warnings

    assert delta_deg is not None
    delta_rad = math.radians(delta_deg)
    expected_arc = call.radius_ft * delta_rad

    if call.arc_length_ft is not None and call.delta_deg is not None:
        arc_diff = abs(call.arc_length_ft - expected_arc)
        if arc_diff > arc_length_tolerance_ft(call.radius_ft, delta_deg):
            warnings.append(
                f"Course {call.course}: arc length inconsistency "
                f"(given: {call.arc_length_ft:.2f}, expected: {expected_arc:.2f})"
            )

    expected_chord = 2 * call.radius_ft * math.sin(delta_rad / 2)
    if call.chord_length_ft is not None:
        chord_diff = abs(call.chord_length_ft - expected_chord)
        if chord_diff > chord_length_tolerance_ft(call.radius_ft, delta_deg, delta_error_rad):
            warnings.append(
                f"Course {call.course}: chord length inconsistency "
                f"(given: {call.chord_length_ft:.2f}, expected: {expected_chord:.2f})"
            )

    for issue in (_tangent_issue(), radial_chord_issue(call), radial_tangent_issue(call)):
        if issue:
            warnings.append(issue)

    return warnings


def check_curve_consistency(
    calls: list[DeedCall],
    tangent_issues: Mapping[int, str | None] | None = None,
    *,
    tangent_chord_fn: Callable[[DeedCall], str | None] | None = None,
) -> tuple[bool, list[str]]:
    """Check curve math consistency: L ~ R*delta, chord ~ 2R*sin(delta/2).

    When delta_deg is not provided but both radius_ft and arc_length_ft
    are present, the implied delta is derived from arc/radius and used
    for consistency checks (including chord validation). A stated tangent
    azimuth with a chord bearing is cross-checked by ``tangent_chord_issue``.
    Elements agree within the rounding of the stated values propagated through
    the curve formulas (``mp_bearing`` tolerance helpers, shared with the plot
    builder so verification and plotting accept the same curves).

    Args:
        calls: List of DeedCall objects.
        tangent_issues: Optional ``tangent_chord_issue`` results already computed
            by the caller, keyed by index into ``calls``; avoids recomputation.

    Returns:
        Tuple of (passed, warnings).
    """
    issue_fn = tangent_chord_fn or tangent_chord_issue
    warnings: list[str] = []
    for index, call in enumerate(calls):
        warnings.extend(_check_single_curve_consistency(index, call, tangent_issues, issue_fn))
    return len(warnings) == 0, warnings
