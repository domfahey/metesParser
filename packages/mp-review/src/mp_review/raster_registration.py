"""Deterministic affine calibration transforms the supplied scan, never deed calls."""

from __future__ import annotations

import base64
import hashlib
import math
import warnings
import zlib
from collections.abc import Sequence
from io import BytesIO
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PIL.Image import Image as PILImage

from mp_models.plot import XY, MapSource, PlotScene
from mp_models.raster import (
    RASTER_ORIENTATION_MESSAGE,
    RasterControl,
    RasterLayer,
    RasterRegistration,
    image_orientation,
)

# Restrict Pillow decoders so disallowed plugins (e.g., EPS/TIFF) are never invoked.
SUPPORTED_RASTER_FORMATS: tuple[str, ...] = ("PNG", "JPEG", "WEBP")


def transform_pixel(registration: RasterRegistration, pixel: XY) -> XY:
    a, b, c, d, e, f = registration.matrix
    u, v = pixel
    result = (a * u + b * v + c, d * u + e * v + f)
    if not all(math.isfinite(p) for p in result):
        raise ValueError("Nonfinite transformed raster coordinates")
    return result


def outer_corners(registration: RasterRegistration, width: int, height: int) -> tuple[XY, ...]:
    return tuple(
        transform_pixel(registration, p)
        for p in (
            (-0.5, -0.5),
            (width - 0.5, -0.5),
            (width - 0.5, height - 0.5),
            (-0.5, height - 0.5),
        )
    )


def _solve(matrix: list[list[float]], rhs: list[float]) -> tuple[float, ...]:
    augmented = [list(row) + [value] for row, value in zip(matrix, rhs, strict=False)]
    scale = max(abs(v) for row in matrix for v in row)
    for column in range(3):
        pivot = max(range(column, 3), key=lambda i: abs(augmented[i][column]))
        if abs(augmented[pivot][column]) <= scale * 1e-12:
            raise ValueError("Control points are collinear or ill-conditioned")
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        factor = augmented[column][column]
        augmented[column] = [v / factor for v in augmented[column]]
        for row in range(3):
            if row != column:
                factor = augmented[row][column]
                augmented[row] = [
                    v - factor * w for v, w in zip(augmented[row], augmented[column], strict=False)
                ]
    return tuple(row[3] for row in augmented)


def supplied_affine(
    matrix: Sequence[float], controls: tuple[RasterControl, ...] = ()
) -> RasterRegistration:
    return RasterRegistration.model_validate(
        {"matrix": matrix, "method": "supplied_affine", "controls": controls}
    )


def fit_affine(controls: tuple[RasterControl, ...]) -> RasterRegistration:
    """Least squares fit; checkpoints never participate in the fit."""
    fit = [p for p in controls if p.role == "fit"]
    if (
        len(fit) < 3
        or len({p.id for p in controls}) != len(controls)
        or len({p.pixel for p in fit}) != len(fit)
    ):
        raise ValueError("At least three distinct named fit controls are required")
    # Center/normalize both domains to preserve precision at large scene offsets.
    n = len(fit)
    u = sum(p.pixel[0] for p in fit) / n
    v = sum(p.pixel[1] for p in fit) / n
    x = sum(p.scene[0] for p in fit) / n
    y = sum(p.scene[1] for p in fit) / n
    span = max(max(abs(p.pixel[0] - u), abs(p.pixel[1] - v)) for p in fit)
    if not span:
        raise ValueError("Duplicate fit pixels")
    rows = [((p.pixel[0] - u) / span, (p.pixel[1] - v) / span, 1) for p in fit]
    normal = [[sum(row[i] * row[j] for row in rows) for j in range(3)] for i in range(3)]
    sx = _solve(
        normal,
        [
            sum(row[i] * (p.scene[0] - x) for row, p in zip(rows, fit, strict=False))
            for i in range(3)
        ],
    )
    sy = _solve(
        normal,
        [
            sum(row[i] * (p.scene[1] - y) for row, p in zip(rows, fit, strict=False))
            for i in range(3)
        ],
    )
    a, b = sx[0] / span, sx[1] / span
    d, e = sy[0] / span, sy[1] / span
    initial = RasterRegistration(
        matrix=(a, b, x + sx[2] - a * u - b * v, d, e, y + sy[2] - d * u - e * v),
        method="affine_least_squares",
        controls=controls,
    )
    return initial


def _verify_png_chunks(data: bytes) -> None:
    """Verify PNG chunk CRCs and IEND termination without reopening Pillow."""
    offset = 8
    total = len(data)
    while offset + 12 <= total:
        length = int.from_bytes(data[offset : offset + 4], "big")
        end = offset + 8 + length
        if end + 4 > total:
            raise ValueError("truncated PNG file")
        chunk_type = data[offset + 4 : offset + 8]
        expected_crc = int.from_bytes(data[end : end + 4], "big")
        if (zlib.crc32(data[offset + 4 : end]) & 0xFFFFFFFF) != expected_crc:
            raise ValueError(f"broken PNG file (bad checksum in {chunk_type!r})")
        offset = end + 4
        if chunk_type == b"IEND":
            return
    raise ValueError("truncated PNG file")


def _decode_checked_raster(
    data: bytes,
    *,
    scene: PlotScene,
    allow_legacy_orientation: bool = False,
) -> tuple[str, int, int, str, PILImage]:
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("Raster exceeds 20 MiB limit")
    if scene.units == "unknown_ft":
        raise ValueError("Raster registration requires explicit scene linear units")
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as exc:
        raise ValueError("Install mp-review[geo] for raster image validation") from exc
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data), formats=SUPPORTED_RASTER_FORMATS) as image:
                if image.format not in SUPPORTED_RASTER_FORMATS:
                    raise ValueError("Only PNG/JPEG/WebP images are supported")
                if getattr(image, "n_frames", 1) != 1:
                    raise ValueError("Animated images are unsupported")
                width, height = image.size
                if width > 20000 or height > 20000 or width * height > 40_000_000:
                    raise ValueError("Raster dimensions exceed import limit")
                if not allow_legacy_orientation and image_orientation(data) not in (None, 1):
                    raise ValueError(RASTER_ORIENTATION_MESSAGE)
                if image.format == "PNG":
                    _verify_png_chunks(data)
                image.load()
                mime = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}[
                    image.format
                ]
                loaded = image.copy()
    except UnidentifiedImageError as exc:
        raise ValueError(
            f"Invalid raster content: {exc}; only PNG/JPEG/WebP images are supported"
        ) from exc
    except Exception as exc:
        raise ValueError(f"Invalid raster content: {exc}") from exc
    return mime, width, height, hashlib.sha256(data).hexdigest(), loaded


def image_layer(
    data: bytes,
    *,
    scene: PlotScene,
    registration: RasterRegistration,
    filename: str,
    allow_legacy_orientation: bool = False,
) -> tuple[RasterLayer, MapSource]:
    mime, width, height, digest, loaded = _decode_checked_raster(
        data, scene=scene, allow_legacy_orientation=allow_legacy_orientation
    )
    loaded.close()
    source_id = f"map-{digest[:16]}"
    encoded_data = base64.b64encode(data).decode()
    layer = RasterLayer.model_validate(
        {
            "id": f"raster-{digest[:16]}",
            "label": filename,
            "source_id": source_id,
            "scene_id": scene.id,
            "mime_type": mime,
            "width": width,
            "height": height,
            "sha256": digest,
            "data_base64": encoded_data,
            "registration": registration,
        }
    )
    source = MapSource(
        id=source_id,
        label=filename,
        filename=filename,
        sha256=digest,
        native_units="pixel",
        data_base64=encoded_data,
        processing_history=(
            "Supplied scan; integer pixel centers; affine calibration is approximate, not survey accuracy.",
        ),
    )
    return layer, source


def validate_raster_layer(
    layer: RasterLayer,
    scene: PlotScene,
    *,
    allow_legacy_orientation: bool = False,
    return_image: bool = False,
) -> PILImage | None:
    """Freshly decode a supplied layer and validate its derived registration outputs.

    ``allow_legacy_orientation`` lets renderers that omit EXIF-rotated rasters (saved before
    import-time enforcement) report an omission instead of failing the whole stage.
    When ``return_image`` is True, returns the decoded, loaded Pillow image (caller must
    close it); otherwise closes the decoded image and returns ``None``.
    """
    if layer.scene_id != scene.id:
        raise ValueError("Raster scene reference mismatch")
    registration = (
        fit_affine(layer.registration.controls)
        if layer.registration.method == "affine_least_squares"
        else supplied_affine(layer.registration.matrix, layer.registration.controls)
    )
    for actual, expected in zip(layer.registration.matrix, registration.matrix, strict=True):
        if not math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-9):
            raise ValueError("Raster registration matrix does not match controls")
    if (
        layer.registration.residuals != registration.residuals
        or layer.registration.fit_rms != registration.fit_rms
        or layer.registration.checkpoint_rms != registration.checkpoint_rms
    ):
        raise ValueError("Raster registration residuals do not match controls")
    raw = base64.b64decode(layer.data_base64, validate=True)
    mime, width, height, digest, loaded = _decode_checked_raster(
        raw, scene=scene, allow_legacy_orientation=allow_legacy_orientation
    )
    kept = False
    try:
        if (width, height, mime, digest) != (
            layer.width,
            layer.height,
            layer.mime_type,
            layer.sha256,
        ):
            raise ValueError("Raster declared dimensions/MIME/hash do not match decoded content")
        if return_image:
            kept = True
            return loaded
        return None
    finally:
        if not kept:
            loaded.close()
