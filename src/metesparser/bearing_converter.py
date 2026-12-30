"""Bearing conversion utilities for metes and bounds parsing (``mp_bearing`` facade).

Converts between quadrant bearings (e.g., N 56°40' E) and azimuths (degrees from North, clockwise).
Also handles curve calculations and coordinate deltas by delegating to ``mp_bearing``.
"""

from __future__ import annotations

import mp_bearing.azimuth as package_azimuth
import mp_bearing.curves as package_curves
import mp_bearing.deltas as package_deltas
import mp_models
from mp_models import UNACCOUNTED_BEARING_NOTE_PREFIX, split_notes

from .models import DeedCall, Point

_INCOMPLETE_BEARING_NOTES: frozenset[str] = frozenset(
    {
        "incomplete bearing",
        "incomplete bearing - cardinal only",
        "incomplete bearing - ambiguous decimal degrees",
    }
)


def _without_incomplete_bearing_note(notes: str) -> str | None:
    """Return ``notes`` without incomplete-bearing tokens, preserving all other notes."""
    parts = [part for part in split_notes(notes) if part and part not in _INCOMPLETE_BEARING_NOTES]
    return "; ".join(parts) or None


class BearingConverter:
    """Convert bearings and calculate coordinate deltas (package facade)."""

    QUADRANT_PATTERN = package_azimuth.QUADRANT_PATTERN
    COMPASS_POINTS: dict[str, float] = package_azimuth.COMPASS_POINTS
    _DUE_CARDINAL_RE = package_azimuth._DUE_CARDINAL_RE
    _DUE_CARDINAL_MAP: dict[str, float] = package_azimuth._DUE_CARDINAL_MAP

    @classmethod
    def compass_point_to_azimuth(cls, compass_point: str) -> float | None:
        """Convert a 32-point compass direction to azimuth."""
        return package_azimuth.compass_point_to_azimuth(compass_point)

    @classmethod
    def parse_packed_dms(cls, value: float) -> float:
        """Convert packed DMS value (degrees.MMSS) to decimal degrees."""
        return package_azimuth.parse_packed_dms(value)

    @classmethod
    def degree_of_curvature_to_radius(cls, degree_of_curve: float) -> float:
        """Convert degree of curvature to radius using arc definition."""
        return package_azimuth.degree_of_curvature_to_radius(degree_of_curve)

    @classmethod
    def parse_quadrant_bearing(cls, bearing_text: str) -> tuple[str, float, str] | None:
        """Parse a quadrant bearing string into ``(cardinal1, decimal_degrees, cardinal2)``."""
        return package_azimuth.parse_quadrant_bearing(bearing_text)

    @classmethod
    def quadrant_to_azimuth(cls, cardinal1: str, degrees: float, cardinal2: str) -> float:
        """Convert quadrant bearing to azimuth (degrees clockwise from North)."""
        return package_azimuth.quadrant_to_azimuth(cardinal1, degrees, cardinal2)

    @classmethod
    def due_cardinal_to_azimuth(cls, direction: str) -> float | None:
        """Convert a 'due {cardinal}' direction to azimuth."""
        return package_azimuth.due_cardinal_to_azimuth(direction)

    @classmethod
    def bearing_to_azimuth(cls, bearing_text: str) -> float | None:
        """Convert a bearing string to azimuth."""
        return package_azimuth.bearing_to_azimuth(bearing_text)

    @classmethod
    def azimuth_to_quadrant(cls, azimuth: float) -> str:
        """Convert azimuth to quadrant bearing string."""
        return package_azimuth.azimuth_to_quadrant(azimuth)

    @classmethod
    def calculate_deltas(cls, azimuth: float, distance_ft: float) -> tuple[float, float]:
        """Calculate dx, dy deltas from azimuth and distance."""
        return package_deltas.calculate_deltas(azimuth, distance_ft)

    @classmethod
    def calculate_curve_properties(
        cls,
        radius_ft: float,
        delta_deg: float | None = None,
        arc_length_ft: float | None = None,
    ) -> dict[str, float]:
        """Calculate curve properties from radius and either delta or arc length."""
        return package_curves.calculate_curve_properties(
            radius_ft, delta_deg=delta_deg, arc_length_ft=arc_length_ft
        )

    @classmethod
    def calculate_chord_bearing(
        cls,
        tangent_azimuth: float,
        delta_deg: float,
        curve_dir: str,
    ) -> float:
        """Calculate chord bearing from tangent bearing and curve properties."""
        return package_curves.calculate_chord_bearing(tangent_azimuth, delta_deg, curve_dir)

    @classmethod
    def compute_curve_endpoint(
        cls,
        start_point: Point,
        tangent_azimuth: float,
        radius_ft: float,
        delta_deg: float,
        curve_dir: str,
    ) -> Point:
        """Compute the endpoint of a curve given start point and curve parameters."""
        end = package_curves.compute_curve_endpoint(
            mp_models.Point(x=start_point.x, y=start_point.y),
            tangent_azimuth,
            radius_ft,
            delta_deg,
            curve_dir,
        )
        return Point(x=end.x, y=end.y)

    @classmethod
    def calculate_missing_curve_elements(
        cls,
        radius_ft: float | None = None,
        delta_deg: float | None = None,
        arc_length_ft: float | None = None,
        chord_length_ft: float | None = None,
        degree_of_curvature: float | None = None,
    ) -> dict[str, float]:
        """Calculate missing curve elements from provided values."""
        return package_curves.calculate_missing_curve_elements(
            radius_ft=radius_ft,
            delta_deg=delta_deg,
            arc_length_ft=arc_length_ft,
            chord_length_ft=chord_length_ft,
            degree_of_curvature=degree_of_curvature,
        )

    @classmethod
    def enrich_call_with_azimuth(cls, call: DeedCall) -> DeedCall:
        """Add azimuth to a DeedCall if bearing_quadrant or 'due {cardinal}' is present."""
        if call.bearing_quadrant and call.bearing_azimuth_deg_from_north is None:
            azimuth = cls.bearing_to_azimuth(call.bearing_quadrant)
            if azimuth is not None:
                return call.model_copy(update={"bearing_azimuth_deg_from_north": azimuth})
        elif call.bearing_azimuth_deg_from_north is None and call.direction_text:
            due_az = cls.due_cardinal_to_azimuth(call.direction_text)
            removed = any(
                note.startswith(UNACCOUNTED_BEARING_NOTE_PREFIX) for note in split_notes(call.notes)
            )
            if due_az is not None and not removed:  # only a reviewer supplies a removed bearing
                updates: dict[str, object] = {
                    "bearing_azimuth_deg_from_north": due_az,
                }
                if call.notes:
                    updates["notes"] = _without_incomplete_bearing_note(call.notes)
                return call.model_copy(update=updates)

        return call
