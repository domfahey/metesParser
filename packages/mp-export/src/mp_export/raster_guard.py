"""Shared render-time guard for raster layers saved before EXIF orientation was enforced."""

from __future__ import annotations

import base64

from mp_models.raster import RASTER_ORIENTATION_MESSAGE, RasterLayer, image_orientation

_CACHE_LIMIT = 16
# Holds only RasterLayer.sha256 digests and small orientation ints, never the payload itself.
_ORIENTATION_BY_DIGEST: dict[str, int | None] = {}


def _orientation_for(digest: str, data_base64: str) -> int | None:
    # Repeated renders of one raster decode it once; the payload is released after the miss.
    if digest not in _ORIENTATION_BY_DIGEST:
        if len(_ORIENTATION_BY_DIGEST) >= _CACHE_LIMIT:
            _ORIENTATION_BY_DIGEST.pop(next(iter(_ORIENTATION_BY_DIGEST)))
        _ORIENTATION_BY_DIGEST[digest] = image_orientation(base64.b64decode(data_base64))
    return _ORIENTATION_BY_DIGEST[digest]


def require_upright_raster(layer: RasterLayer) -> None:
    """Refuse to embed a raster whose EXIF Orientation would make browsers rotate it."""
    # RasterLayer validates sha256 against the decoded bytes, so it is a sound cache key.
    if _orientation_for(layer.sha256, layer.data_base64) not in (None, 1):
        raise ValueError(RASTER_ORIENTATION_MESSAGE)


# Same code prepare_web_map reports when it omits such a legacy raster.
RASTER_ORIENTATION_REASON = "raster_orientation"


def raster_orientation_omission(layer: RasterLayer) -> str | None:
    """Return the omission message for a legacy EXIF-rotated raster, else None."""
    try:
        require_upright_raster(layer)
    except ValueError as exc:
        return str(exc)
    return None


def validate_render_image(data: bytes) -> tuple[str, int, int]:
    """Decode an upright, single-frame image before embedding the original bytes."""
    import io

    from mp_models.raster import image_header

    if len(data) > 20 * 1024 * 1024:
        raise ValueError("Raster exceeds 20 MiB limit")
    mime, width, height = image_header(data)
    if not (0 < width <= 20000 and 0 < height <= 20000 and width * height <= 40_000_000):
        raise ValueError("Raster dimensions exceed import limit")
    if image_orientation(data) not in (None, 1):
        raise ValueError(RASTER_ORIENTATION_MESSAGE)
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("Install mp-export[delivery] for raster rendering") from exc

    formats = ("PNG", "JPEG", "WEBP")
    try:
        if mime == "image/png":
            with Image.open(io.BytesIO(data), formats=("PNG",)) as png:
                png.verify()
        with Image.open(io.BytesIO(data), formats=formats) as image:
            if image.size != (width, height) or getattr(image, "n_frames", 1) != 1:
                raise ValueError("Unexpected raster dimensions or animation")
            image.load()
            if image.getexif().get(274, 1) != 1:
                raise ValueError(RASTER_ORIENTATION_MESSAGE)
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid raster content") from exc
    return mime, width, height
