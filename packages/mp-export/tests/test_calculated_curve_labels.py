"""Every drawing of a curve placed by closure says its bearing is calculated."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest
from mp_export.dashboard_html import render_dashboard
from mp_export.delivery import render_delivery_dxf, render_delivery_pdf, render_delivery_svg
from mp_export.plot_html import render_plot
from mp_models.delivery import DeliveryPrimitive


def _load(path: str):
    source = Path(__file__).resolve().parents[2] / path
    spec = importlib.util.spec_from_file_location(source.stem + "_shared", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CURVE = _load("mp-verify/tests/test_calculated_curve_plot.py")
DELIVERY = _load("mp-export/tests/test_delivery_renderers.py")
MAP = _load("mp-export/tests/test_standalone_online_map.py")
BEARING = "N 90°00&#x27;00&quot; E"


def test_plot_page_labels_the_curve_and_its_row() -> None:
    page = render_plot(CURVE.plot(CURVE.lot()))
    assert len(re.findall(r'class="record-course calculated-course"', page)) == 1
    row = re.search(r'<tr data-call-row="c1".*?</tr>', page)
    assert row is not None
    assert f"Not stated; calculated chord {BEARING}" in row[0]
    assert "Drawn with a calculated bearing" in row[0]
    assert 'calculated-course" stroke-dasharray="7 4"' in page


def test_plot_page_of_stated_courses_has_no_calculated_label() -> None:
    page = render_plot(CURVE.plot(CURVE.lot()[1:]))
    assert "calculated chord" not in page and 'calculated-course"' not in page


def test_dashboard_labels_the_curve() -> None:
    page = render_dashboard(CURVE.dashboard(CURVE.lot()))
    assert 'class="record-course calculated-course"' in page
    assert f"calculated chord {BEARING}</text>" in page
    assert 'calculated-course" stroke-dasharray="7 4"' in page


@pytest.mark.parametrize(("calls", "explained"), [(CURVE.lot(), True), (CURVE.lot()[1:], False)])
def test_dashboard_legend_explains_the_dashed_curve_only_when_drawn(calls, explained) -> None:
    page = render_dashboard(CURVE.dashboard(calls))
    assert ("dashed teal: curve with a calculated bearing" in page) is explained


def _delivered(calculated: float | None):
    snapshot = DELIVERY.snapshot()
    item = snapshot.items[0]
    arc = item.primitives[0].model_copy(
        update={"recorded_bearing_deg": None, "calculated_chord_azimuth_deg": calculated}
    )
    return snapshot.model_copy(update={"items": (item.model_copy(update={"primitives": (arc,)}),)})


def test_delivery_drawings_label_the_curve() -> None:
    svg = render_delivery_svg(_delivered(90.0))
    assert "calculated chord 90.000000 deg" in svg
    assert "Calculated chord bearing (not stated in the deed): 90.000000 deg" in svg
    assert render_delivery_pdf(_delivered(90.0)) != render_delivery_pdf(_delivered(None))
    dxf = render_delivery_dxf(_delivered(90.0)).decode()
    assert "calculated_chord_azimuth_deg" in dxf
    assert "calculated_chord_azimuth_deg" not in render_delivery_dxf(_delivered(None)).decode()


def test_delivery_data_without_a_calculated_curve_is_unchanged() -> None:
    arc: DeliveryPrimitive = _delivered(None).items[0].primitives[0]
    assert "calculated_chord_azimuth_deg" not in arc.model_dump(mode="json")
    assert DeliveryPrimitive.model_validate(arc.model_dump(mode="json")) == arc


@pytest.mark.parametrize(("calls", "labelled"), [(CURVE.lot(), True), (CURVE.lot()[1:], False)])
def test_online_map_evidence_names_the_curve(calls, labelled: bool) -> None:
    from mp_export.online_map_html import render_online_map
    from mp_models.webmap import MapboxViewOptions

    value = MAP.supplied().model_copy(update={"plots": (CURVE.plot(calls),)})
    page = render_online_map(value, MAP.unavailable(value), view=MapboxViewOptions())
    assert ("drawn with a calculated chord bearing" in page) is labelled
