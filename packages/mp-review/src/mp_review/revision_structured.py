"""Structured call parsing, orientation serialization, and tangent stepping for revisions."""

from __future__ import annotations

import math
import re
from decimal import Decimal
from typing import Any, Literal, cast

from mp_bearing.azimuth import (
    azimuth_to_quadrant,
    bearing_to_azimuth,
    parse_packed_dms,
    parse_quadrant_bearing,
    quadrant_to_azimuth,
)
from mp_bearing.curves import (
    arc_length_tolerance_ft,
    calculate_curve_properties,
    chord_length_tolerance_ft,
)
from mp_bearing.deltas import calculate_deltas
from mp_models.dashboard import DashboardBundle
from mp_models.deed_call import DeedCall
from mp_models.plot import LinearUnit
from mp_models.revisions import (
    DashboardRevision,
    RevisionError,
    RevisionGeometry,
    RevisionPreparedCall,
)
from mp_verify.checks import radial_chord_issue, radial_tangent_issue, tangent_chord_issue
from mp_verify.plot import unit_factor
from mp_verify.tangents import is_spiral, line_distance, start_tangent, stated_sweep_with_error
from mp_verify.traverse import effective_indefinite


def _number(raw: str, field: str) -> float:
    text = raw.strip()
    if field == "bearing_azimuth_deg_from_north" and not re.fullmatch(
        r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", text
    ):
        # Full-string admission prevents a valid substring hiding unresolved text.
        if not re.fullmatch(
            r"(?:North|South|N|S)\s*\d+(?:\.\d+)?\s*(?:°|deg)?\s*(?:\d+(?:\.\d+)?\s*[\'′]\s*)?"
            r"(?:\d+(?:\.\d+)?\s*[\"″]\s*)?(?:East|West|E|W)",
            text,
            re.I,
        ):
            raise ValueError("Enter a complete quadrant bearing or decimal azimuth")
        parsed = parse_quadrant_bearing(text)
        if parsed is None or not 0 <= parsed[1] <= 90:
            raise ValueError("Invalid quadrant bearing")
        value = quadrant_to_azimuth(*parsed)
    else:
        if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", text):
            raise ValueError("Enter a complete decimal number")
        value = float(text)
    if not math.isfinite(value):
        raise ValueError("Value must be finite")
    if field == "distance_ft" and value <= 0:
        raise ValueError("Distance must be positive")
    if field == "bearing_azimuth_deg_from_north" and not 0 <= value < 360:
        raise ValueError("Azimuth must be at least 0 and below 360")
    if field == "interior_angle_deg" and not 0 < value < 360:
        raise ValueError("Interior angle must be above 0 and below 360")
    return float(value)


def _angle(raw: dict[str, str], prefix: str = "bearing") -> float:
    value = raw.get(f"{prefix}_value", "")
    format = raw.get(f"{prefix}_format", "")
    if format == "decimal_azimuth":
        return _number(value, "bearing_azimuth_deg_from_north")
    if format == "quadrant_dms":
        if not re.fullmatch(r"(?:North|South|N|S)\s*.+(?:East|West|E|W)", value.strip(), re.I):
            raise ValueError("Quadrant DMS requires N/S and E/W")
        return _number(value, "bearing_azimuth_deg_from_north")
    if format in ("packed_dms_azimuth", "quadrant_packed_dms"):
        packed = _number(value, "packed_dms")
        angle = parse_packed_dms(packed)
        if format == "quadrant_packed_dms":
            quadrant_prefix = prefix.removesuffix("_bearing") + "_" if prefix != "bearing" else ""
            ns_field, ew_field = quadrant_prefix + "quadrant_ns", quadrant_prefix + "quadrant_ew"
            # Older drafts used one selector pair. An explicit partial/new pair
            # stays unresolved instead of borrowing the other cardinal value.
            if quadrant_prefix and ns_field not in raw and ew_field not in raw:
                ns_field, ew_field = "quadrant_ns", "quadrant_ew"
            ns, ew = raw.get(ns_field), raw.get(ew_field)
            if ns not in ("N", "S") or ew not in ("E", "W") or not 0 <= angle <= 90:
                raise ValueError("Packed quadrant requires N/S, E/W and angle within 90 degrees")
            return float(quadrant_to_azimuth(ns, angle, ew))
        if not 0 <= angle < 360:
            raise ValueError("Packed azimuth must be below 360 degrees")
        return float(angle)
    raise ValueError(f"Unsupported or missing {prefix} angle format")


def _quadrant_text(azimuth: float) -> str:
    """Serialize derived orientation for the shared quadrant-only string field.

    The shared formatter chooses cardinal labels; unrounded fractional seconds
    avoid its presentation-only DMS rounding changing redundant evidence.
    """
    azimuth %= 360.0
    label = azimuth_to_quadrant(azimuth)
    ns, ew = label[0], label[-1]
    angle = (
        (azimuth if ew == "E" else 360 - azimuth)
        if ns == "N"
        else (180 - azimuth if ew == "E" else azimuth - 180)
    )
    exact = Decimal(str(angle))
    degrees = int(exact)
    minute_value = (exact - degrees) * 60
    minutes = int(minute_value)
    seconds = (minute_value - minutes) * 60
    return f"{ns} {degrees}°{minutes}'{format(seconds, 'f')}\" {ew}"


def _distance(raw: str, unit: str, foot_definition: LinearUnit) -> float:
    value = _number(raw, "distance_ft")
    if unit == "feet":
        return value  # Native distance field: no foot-definition conversion.
    source_units: dict[str, LinearUnit] = {
        "meters": "m",
        "international_ft": "international_ft",
        "us_survey_ft": "us_survey_ft",
        "us_survey_feet": "us_survey_ft",
    }
    if unit in source_units:
        return value * unit_factor(source_units[unit], foot_definition)
    raise ValueError("Unsupported or unknown distance unit; retain raw draft")


def _structured_call(
    raw: dict[str, str], course: int, foot_definition: LinearUnit, inherited: float | None
) -> tuple[DeedCall | None, Literal["boundary", "tie_in", "reference", "omitted"]]:
    supported = {
        "geometry_type",
        "role",
        "orientation",
        "bearing_format",
        "bearing_value",
        "quadrant_ns",
        "quadrant_ew",
        "chord_quadrant_ns",
        "chord_quadrant_ew",
        "radial_quadrant_ns",
        "radial_quadrant_ew",
        "distance_value",
        "distance_unit",
        "curve_dir",
        "radius_value",
        "delta_value",
        "delta_format",
        "arc_length_value",
        "chord_length_value",
        "chord_bearing_value",
        "chord_bearing_format",
        "radial_bearing_value",
        "radial_bearing_format",
        "along",
        "to",
        "notes",
        "direction_text",
        "is_exception",
        "is_meander",
        "is_indefinite",
        "non_tangent",
        "curve_type",
        "monument_type",
        "monument_status",
        "quality",
        "is_tie_in",
    }
    if set(raw) - supported:
        raise ValueError(
            "Unsupported structured fields: " + ", ".join(sorted(set(raw) - supported))
        )
    role = raw.get("role", "")
    if role not in ("boundary", "tie_in", "reference", "omitted"):
        raise ValueError("Explicit supported course role required")
    if raw.get("radial_bearing_value", "").strip():
        raise ValueError(
            "Radial-bearing curve orientation is unsupported by this editor; retain source evidence"
        )
    kind = raw.get("geometry_type", "")
    if kind == "annotation":
        if role not in ("reference", "omitted"):
            raise ValueError("Annotation must be reference or intentionally omitted")
        if any(
            raw.get(k, "").strip()
            for k in (
                "bearing_value",
                "distance_value",
                "radius_value",
                "delta_value",
                "arc_length_value",
                "chord_length_value",
            )
        ):
            raise ValueError("Annotation cannot silently discard geometric input")
        return None, cast(Literal["boundary", "tie_in", "reference", "omitted"], role)
    if kind not in ("line", "circular_arc"):
        raise ValueError("Unsupported geometry type")
    bearing: float | None
    orientation = raw.get("orientation", "")
    if orientation == "inherited_tangent":
        if inherited is None or raw.get("bearing_value", "").strip():
            raise ValueError(
                "Inherited tangent requires adjacent supported geometry and no supplied bearing"
            )
        bearing = inherited
    elif orientation == "supplied":
        bearing = _angle(raw) if raw.get("bearing_value", "").strip() else None
        if bearing is None and kind == "line":
            raise ValueError("Line requires complete supplied bearing")
    else:
        raise ValueError("Explicit supplied or inherited_tangent orientation required")
    unit = raw.get("distance_unit", "")
    data: dict[str, Any] = {
        "course": course,
        "direction_text": raw.get("direction_text")
        or ("Structured line" if kind == "line" else "Structured circular arc"),
        "bearing_azimuth_deg_from_north": bearing,
        "is_tie_in": role == "tie_in",
    }
    for field in (
        "along",
        "to",
        "notes",
        "curve_type",
        "monument_type",
        "monument_status",
        "quality",
    ):
        if field in raw:
            data[field] = raw[field]
    for field in ("is_exception", "is_meander", "is_indefinite", "non_tangent", "is_tie_in"):
        if field in raw:
            if raw[field] not in ("true", "false"):
                raise ValueError(f"{field} requires explicit true or false")
            data[field] = raw[field] == "true"
    if data["is_tie_in"] != (role == "tie_in"):
        raise ValueError("Tie-in flag conflicts with explicit course role")
    if kind == "line":
        if any(
            raw.get(k, "").strip()
            for k in (
                "radius_value",
                "delta_value",
                "arc_length_value",
                "chord_length_value",
                "chord_bearing_value",
                "radial_bearing_value",
                "curve_dir",
            )
        ):
            raise ValueError("Line input cannot silently discard curve evidence")
        data["distance_ft"] = _distance(raw.get("distance_value", ""), unit, foot_definition)
    else:
        if raw.get("curve_dir") not in ("left", "right"):
            raise ValueError("Circular arc requires explicit left/right direction")
        radius = _distance(raw.get("radius_value", ""), unit, foot_definition)
        sweep = None
        if raw.get("delta_value", "").strip():
            if raw.get("delta_format") == "decimal_degrees":
                sweep = _number(raw["delta_value"], "delta_deg")
            elif raw.get("delta_format") == "packed_dms":
                sweep = parse_packed_dms(_number(raw["delta_value"], "delta_deg"))
            else:
                raise ValueError("Explicit supported central-angle format required")
            if not 0 < sweep < 360:
                raise ValueError("Full circles and multiple revolutions unsupported in call editor")
        arc = (
            _distance(raw["arc_length_value"], unit, foot_definition)
            if raw.get("arc_length_value", "").strip()
            else None
        )
        if sweep is None and arc is None:
            if not (
                raw.get("chord_bearing_value", "").strip()
                and raw.get("chord_length_value", "").strip()
            ):
                raise ValueError(
                    "Circular arc requires complete radius and sweep or arc length, "
                    "or a chord bearing and chord length"
                )
            # Chord-only curve: kept as stated and positioned by its chord; no delta,
            # arc or tangent is derived (minor/major arc is ambiguous).
            chord_length = _distance(raw["chord_length_value"], unit, foot_definition)
            if raw.get("distance_value", "").strip() and not math.isclose(
                _distance(raw["distance_value"], unit, foot_definition),
                chord_length,
                rel_tol=1e-6,
                abs_tol=0.01,
            ):
                raise ValueError("Curve distance conflicts with supplied chord length")
            data.update(
                radius_ft=radius,
                curve_dir=raw["curve_dir"],
                chord_length_ft=chord_length,
                chord_bearing=_quadrant_text(_angle(raw, "chord_bearing")),
                distance_ft=chord_length,
            )
            chord_call = DeedCall.model_validate(data)
            # A supplied start tangent must agree with the chord bearing, radius and
            # chord length (shared rounding-aware rule); never store a contradiction.
            issue = tangent_chord_issue(chord_call)
            if issue is not None:
                raise ValueError(issue)
            return chord_call, cast(Literal["boundary", "tie_in", "reference", "omitted"], role)
        properties = calculate_curve_properties(radius, delta_deg=sweep, arc_length_ft=arc)
        if not 0 < properties["delta_deg"] < 360:
            raise ValueError("Full circles and multiple revolutions unsupported in call editor")
        data.update(
            radius_ft=radius,
            curve_dir=raw["curve_dir"],
            delta_deg=sweep,
            arc_length_ft=arc,
            distance_ft=properties["arc_length_ft"],
        )
        if raw.get("distance_value", "").strip():
            distance = _distance(raw["distance_value"], unit, foot_definition)
            if not math.isclose(distance, properties["arc_length_ft"], rel_tol=1e-6, abs_tol=0.01):
                raise ValueError("Curve distance conflicts with supplied circular arc length")
            data["distance_ft"] = distance
        if raw.get("chord_length_value", "").strip():
            data["chord_length_ft"] = _distance(raw["chord_length_value"], unit, foot_definition)
        for field in ("chord_bearing", "radial_bearing"):
            if raw.get(field + "_value", "").strip():
                data[field] = _quadrant_text(_angle(raw, field))
    return DeedCall.model_validate(data), cast(
        Literal["boundary", "tie_in", "reference", "omitted"], role
    )


def _supported_geometry(geometry: RevisionGeometry) -> bool:
    """Complete geometry, or every course positioned with only chord-positioned courses undrawn."""
    plot = geometry.plot.geometry
    return plot.completeness == "complete" or (
        bool(plot.primitives) and all(u.positioned for u in plot.unresolved)
    )


def _step_tangent(
    call: DeedCall, current: tuple[float, float]
) -> tuple[tuple[float, float], float] | Literal["skip"] | None:
    """Advance one boundary call from ``current`` and return (end, exit_tangent_deg)."""
    if call.is_tie_in:
        return "skip"
    if is_spiral(call) or call.is_chord_only_curve() or call.is_exception or call.is_meander:
        return None
    if effective_indefinite(call):
        return None
    try:
        if call.is_curve():
            if call.radius_ft is None or call.curve_dir is None:
                return None
            props = calculate_curve_properties(
                call.radius_ft, delta_deg=call.delta_deg, arc_length_ft=call.arc_length_ft
            )
            sweep = props["delta_deg"]
            arc_ft = props["arc_length_ft"]
            chord_ft = props["chord_length_ft"]
            if sweep is None or arc_ft is None or chord_ft is None or sweep <= 0 or sweep > 360:
                return None
            _, delta_error = stated_sweep_with_error(call)
            if (
                call.delta_deg is not None
                and call.arc_length_ft is not None
                and abs(call.arc_length_ft - arc_ft)
                > arc_length_tolerance_ft(call.radius_ft, sweep)
            ):
                return None
            if call.chord_length_ft is not None and abs(
                call.chord_length_ft - chord_ft
            ) > chord_length_tolerance_ft(call.radius_ft, sweep, delta_error):
                return None
            sign = 1 if call.curve_dir == "right" else -1
            if (
                tangent_chord_issue(call) is not None
                or radial_chord_issue(call) is not None
                or radial_tangent_issue(call) is not None
            ):
                return None
            if call.chord_bearing is not None:
                chord = bearing_to_azimuth(call.chord_bearing)
                if chord is None:
                    return None
                tangent = (chord - sign * sweep / 2) % 360
            else:
                orientation = start_tangent(call, sweep, None)
                if orientation is None:
                    return None
                tangent = orientation
            cx, cy = calculate_deltas(tangent + sign * 90, call.radius_ft)
            if not (math.isfinite(current[0] + cx) and math.isfinite(current[1] + cy)):
                return None
            dx, dy = calculate_deltas(tangent + sign * sweep / 2, chord_ft)
            end = (current[0] + dx, current[1] + dy)
            if not (math.isfinite(end[0]) and math.isfinite(end[1])):
                return None
            expected = 2 * call.radius_ft * abs(math.sin(math.radians(sweep) / 2))
            actual = math.hypot(end[0] - current[0], end[1] - current[1])
            if abs(actual - expected) > min(1e-6, arc_ft * 1e-6):
                return None
            return end, (tangent + sign * sweep) % 360
        bearing = call.bearing_azimuth_deg_from_north
        if bearing is None:
            return None
        distance = line_distance(call)
        dx, dy = calculate_deltas(bearing, distance)
        end = (current[0] + dx, current[1] + dy)
        if not (math.isfinite(end[0]) and math.isfinite(end[1])):
            return None
        actual = math.hypot(end[0] - current[0], end[1] - current[1])
        if abs(actual - distance) > min(1e-6, distance * 1e-6):
            return None
        return end, math.degrees(math.atan2(end[0] - current[0], end[1] - current[1])) % 360
    except (ValueError, OverflowError):
        return None


def _prepare_calls(
    bundle: DashboardBundle,
    revision: DashboardRevision,
    values: dict[str, dict[str, Any]],
    errors: list[RevisionError],
) -> tuple[RevisionPreparedCall, ...]:
    records = {c.id: c for c in bundle.calls}
    edits = {e.call_id: e for e in revision.edits}
    pages = {p.id: p for p in bundle.pages}
    output = []
    for tract in revision.tracts:
        previous: list[RevisionPreparedCall] = []
        chain_valid = True
        running_tangent: float | None = None
        running_point: tuple[float, float] = (0.0, 0.0)
        source_order = [c.id for c in bundle.calls if c.occurrence_id == tract.occurrence_id]
        source_index_by_id = {cid: idx for idx, cid in enumerate(source_order)}
        calculations = [c for c in bundle.calculations if c.occurrence_id == tract.occurrence_id]
        definitions = {c.frame.foot_definition for c in calculations}
        foot = next(iter(definitions)) if len(definitions) == 1 else "unknown_ft"
        removed = [
            e.call_id
            for e in revision.edits
            if e.occurrence_id == tract.occurrence_id and e.action == "remove"
        ]
        for index, cid in enumerate((*tract.call_order, *removed), 1):
            original = records.get(cid)
            edit = edits.get(cid)
            refs = edit.source_refs if edit else ()
            status: Literal["recorded", "hypothetical", "source_correction"] = (
                "source_correction"
                if edit and revision.kind == "source_correction"
                else ("hypothetical" if edit else "recorded")
            )
            quote = (
                "\n".join(r.quote for r in refs) if refs else (original.quote if original else None)
            )
            page = (
                refs[0].page_id
                if refs
                else (
                    edit.page_id
                    if edit and edit.page_id
                    else (original.page_id if original else None)
                )
            )
            call = original.call if original else None
            role: Literal["boundary", "tie_in", "reference", "omitted"] = (
                "tie_in" if call and call.is_tie_in else "boundary"
            )
            if edit and edit.structured_input is not None and edit.action != "remove":
                try:
                    inherited: float | None = None
                    # The tangent comes from the course directly before this one, so a
                    # tie-in there leaves nothing to inherit.
                    if (
                        edit.structured_input.get("orientation") == "inherited_tangent"
                        and previous
                        and previous[-1].role == "boundary"
                    ):
                        if original is not None:
                            source_index = source_index_by_id[cid]
                            if (
                                source_index > 0
                                and previous[-1].id == source_order[source_index - 1]
                            ):
                                inherited = running_tangent if chain_valid else None
                        else:
                            inherited = running_tangent if chain_valid else None
                    call, role = _structured_call(edit.structured_input, index, foot, inherited)
                except ValueError as exc:
                    call = None
                    errors.append(
                        RevisionError(call_id=cid, field="structured_input", message=str(exc))
                    )
            elif call is not None:
                data = call.model_dump(mode="json")
                data.update(
                    {k: v for k, v in values.get(cid, {}).items() if k != "interior_angle_deg"}
                )
                data["course"] = index
                call = DeedCall.model_validate(data)
            elif values.get(cid):
                errors.append(
                    RevisionError(
                        call_id=cid,
                        field="call",
                        message="Unresolved source call cannot accept numerical patches",
                    )
                )
            if edit is not None:
                document_id = edit.document_id
            else:
                assert original is not None
                document_id = pages[original.page_id].document_id
            prepared = RevisionPreparedCall(
                id=cid,
                occurrence_id=tract.occurrence_id,
                tract_id=tract.id,
                document_id=document_id,
                page_id=page,
                call=call,
                role=role,
                removed=cid in removed or tract.action == "remove",
                quote=quote,
                source_refs=refs,
                source_status=status,
                original_source=original.model_dump(mode="json") if original else None,
                raw_input=edit.structured_input
                if edit and edit.structured_input is not None
                else (edit.raw_fields if edit else None),
            )
            output.append(prepared)
            if not prepared.removed:
                previous.append(prepared)
                # A tie-in is off the boundary chain: skipped, not a break.
                if chain_valid and prepared.role != "tie_in":
                    if prepared.role != "boundary" or prepared.call is None:
                        chain_valid = False
                        running_tangent = None
                    else:
                        step = _step_tangent(prepared.call, running_point)
                        if step is None:
                            chain_valid = False
                            running_tangent = None
                        elif step != "skip":
                            running_point, running_tangent = step
    return tuple(output)
