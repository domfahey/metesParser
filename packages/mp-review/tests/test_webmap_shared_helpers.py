"""Web map and delivery share raster-corner and displayed-point rules (PR #60 review)."""

import importlib.util
import math
from pathlib import Path

import mp_review.webmap as webmap
import pytest


def _load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


layer_for = _load("test_webmap_raster").layer_for


@pytest.mark.parametrize(
    ("matrix", "bounds"),
    [
        ((2, 0.5, 100, 0.25, -3, 900), (98.75, 892.375, 104.25, 901.875)),
        ((0, -1, 100, 1, 0, 200), (97.5, 199.5, 100.5, 201.5)),
    ],
)
def test_raster_extent_includes_half_pixel_edges_after_shear_or_rotation(matrix, bounds):
    # Pixel centers span (0, 0) to (1, 2). The footprint reaches half a pixel farther.
    raster = layer_for([[0, 1], [2, 3], [4, 5]], matrix=matrix)
    assert webmap._raster_extent(raster) == pytest.approx(bounds)


def test_raster_extent_uses_transform_pixel_nonfinite_handling():
    raster = layer_for([[0, 1], [2, 3]])
    bad = raster.model_copy(
        update={
            "registration": raster.registration.model_copy(
                update={"matrix": (math.inf, 0, 0, 0, 1, 0)}
            )
        }
    )
    with pytest.raises(ValueError, match="Nonfinite"):
        webmap._raster_extent(bad)


def test_unplaced_deed_uses_only_context_bounds_for_operation(monkeypatch):
    partial = _load("test_webmap_partial_area")
    data = partial._bundle()
    x, y = partial._origin(74, 34)
    partial._vector_data(data, [("west", x - 100, y, 25), ("east", x + 200, y, 50)])
    data["placements"][0].update(status="unplaced", translation=[x + partial.FAR, y])
    seen = []
    real = webmap.build_web_map_projection

    def record(scene, extent=None):
        seen.append(extent)
        return real(scene, extent=extent)

    monkeypatch.setattr(webmap, "build_web_map_projection", record)
    _, artifact = partial._run(data)
    assert artifact.availability == "partial"
    assert {f.properties.layer_id for f in artifact.features} == {"west", "east"}
    assert [(i.item_id, i.code) for i in artifact.unavailable] == [("calc-one", "unplaced")]
    assert seen
    for extent in seen:
        assert extent == pytest.approx((x - 125, y - 50, x + 250, y + 50), abs=1e-7)
