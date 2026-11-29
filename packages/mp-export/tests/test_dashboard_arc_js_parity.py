"""Python-to-JavaScript circular-arc parity and fail-closed tests for dashboard.js."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest
from mp_models import DeedCall
from mp_models.plot_request import PlotCall, PlotRequest
from mp_verify.closure import verify_closure
from mp_verify.plot import prepare_plot

ROOT = Path(__file__).resolve().parents[3]
DASHBOARD_JS = ROOT / "packages/mp-export/src/mp_export/dashboard_assets/dashboard.js"


def _node() -> str:
    node = shutil.which("node")
    assert node is not None, "Node execution is required for dashboard.js parity tests"
    return node


def _run_js(expression: str, payload: object) -> object:
    source = (
        "const math = require(process.argv[1]);"
        "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        f"process.stdout.write(JSON.stringify({expression}));"
    )
    proc = subprocess.run(
        [_node(), "-e", source, str(DASHBOARD_JS)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=True,
    )
    return json.loads(proc.stdout)


def _run_js_throws(expression: str, payload: object) -> bool:
    source = (
        "const math = require(process.argv[1]);"
        "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        f"try {{ {expression}; process.stdout.write('false'); }} "
        "catch (_) { process.stdout.write('true'); }"
    )
    proc = subprocess.run(
        [_node(), "-e", source, str(DASHBOARD_JS)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=True,
    )
    return proc.stdout == "true"


def _canonical_calculation() -> dict:
    return {
        "id": "calc-arc",
        "occurrence_id": "occ-arc",
        "method": "canonical",
        "frame": {
            "foot_definition": "international_ft",
            "units": "ft",
            "basis": "recorded_bearings",
            "name": "Recorded north; local origin, feet",
        },
    }


def _wrap_calls(deed_calls: list[DeedCall]) -> list[dict]:
    return [
        {
            "id": f"call-{i + 1}",
            "occurrence_id": "occ-arc",
            "page_id": "page-1",
            "quote": f"Course {c.course}",
            "reading_status": "certain",
            "call": c.model_dump(mode="json"),
        }
        for i, c in enumerate(deed_calls)
    ]


def _assert_parity(deed_calls: list[DeedCall]) -> dict:
    closure = verify_closure(deed_calls)
    plot = prepare_plot(
        PlotRequest(
            calculation_id="calc-arc",
            title="Arc parity test",
            calls=tuple(PlotCall(id=f"call-{i + 1}", call=c) for i, c in enumerate(deed_calls)),
        )
    )
    payload = {"calculation": _canonical_calculation(), "calls": _wrap_calls(deed_calls)}
    js = _run_js("math.calculateScenario(input.calculation, input.calls)", payload)
    assert isinstance(js, dict)

    expected_keys = {
        "points",
        "headings",
        "deltas",
        "misclosure_ft",
        "misclosure_x_ft",
        "misclosure_y_ft",
        "perimeter_ft",
        "area_sq_ft",
        "precision_denominator",
        "stated_angle_sum_deg",
        "expected_angle_sum_deg",
        "computed_closing_angle_deg",
        "segments",
    }
    assert expected_keys.issubset(js.keys())

    # Compare against verify_closure
    assert js["misclosure_ft"] == pytest.approx(closure.misclosure_ft, abs=1e-6)
    assert js["misclosure_x_ft"] == pytest.approx(closure.misclosure_x_ft, abs=1e-6)
    assert js["misclosure_y_ft"] == pytest.approx(closure.misclosure_y_ft, abs=1e-6)
    assert js["area_sq_ft"] == pytest.approx(closure.area_sq_ft, abs=1e-6)
    assert js["perimeter_ft"] == pytest.approx(closure.perimeter_ft, abs=1e-6)

    for js_pt, py_pt in zip(js["points"], closure.points, strict=True):
        assert js_pt == pytest.approx([py_pt.x, py_pt.y], abs=1e-6)

    # Compare against prepare_plot
    assert js["misclosure_ft"] == pytest.approx(plot.geometry.misclosure_ft, abs=1e-6)
    assert js["area_sq_ft"] == pytest.approx(plot.geometry.area_sq_ft, abs=1e-6)
    assert js["perimeter_ft"] == pytest.approx(plot.geometry.perimeter_ft, abs=1e-6)

    for seg, prim in zip(js["segments"], plot.geometry.primitives, strict=True):
        assert seg["kind"] == prim.kind
        assert seg["start"] == pytest.approx(list(prim.start), abs=1e-6)
        assert seg["end"] == pytest.approx(list(prim.end), abs=1e-6)
        assert seg["length_ft"] == pytest.approx(prim.length_ft, abs=1e-6)
        if prim.kind == "arc":
            assert (
                prim.center is not None
                and prim.radius_ft is not None
                and prim.sweep_deg is not None
            )
            assert seg["center"] == pytest.approx(list(prim.center), abs=1e-6)
            assert seg["radius_ft"] == pytest.approx(prim.radius_ft, abs=1e-6)
            assert seg["sweep_deg"] == pytest.approx(prim.sweep_deg, abs=1e-6)
            assert seg["curve_dir"] == prim.curve_dir
            assert seg["start_tangent_deg"] == pytest.approx(
                prim.start_tangent_deg % 360.0, abs=1e-6
            )
            assert seg["large_arc_flag"] == (1 if prim.sweep_deg > 180.0 else 0)
            assert seg["sweep_flag"] == (1 if prim.curve_dir == "right" else 0)

    return js


def test_cw_parcel_with_90_deg_right_tangent_arc() -> None:
    # CW closed parcel: N 0 E 100 -> 90 deg right arc R=50 (tangent 0 E -> ends (50, 150))
    # -> S 0 E 150 -> S 90 W 50
    radius = 50.0
    arc_len = radius * math.pi / 2.0
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="curve right",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=90.0,
        ),
        DeedCall(
            course=3,
            direction_text="S 0 E",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=150.0,
        ),
        DeedCall(
            course=4,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=50.0,
        ),
    ]
    js = _assert_parity(calls)
    assert js["misclosure_ft"] == pytest.approx(0.0, abs=1e-9)


def test_cw_parcel_with_90_deg_left_concave_arc() -> None:
    # CW closed parcel with an inward (left) quarter circle at the top-right:
    # (0,0) -> N 0 E 150 -> (0,150) -> N 90 E 50 -> (50,150) ->
    # curve left R=50 delta=90 tangent 180 (S) -> chord SE 50*sqrt(2) -> (100,100) ->
    # S 0 E 100 -> (100,0) -> S 90 W 100 -> (0,0)
    radius = 50.0
    arc_len = radius * math.pi / 2.0
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=150.0
        ),
        DeedCall(
            course=2, direction_text="N 90 E", bearing_azimuth_deg_from_north=90.0, distance_ft=50.0
        ),
        DeedCall(
            course=3,
            direction_text="curve left",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=arc_len,
            curve_dir="left",
            radius_ft=radius,
            delta_deg=90.0,
        ),
        DeedCall(
            course=4,
            direction_text="S 0 E",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=5,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=100.0,
        ),
    ]
    js = _assert_parity(calls)
    assert js["misclosure_ft"] == pytest.approx(0.0, abs=1e-9)
    # Verify concave segment subtracted from rectangle area (100*150 - (50*50 - pi*50^2/4)? Wait:
    # square 100x150 minus the 50x50 corner minus the quarter-circle... wait:
    # polygon has chord (50,150)->(100,100), so polygon area = 100*150 - 0.5*50*50 = 13750,
    # and left curve indents inward by segment (pi/2 - 1)*50^2/2 = 713.495 -> 13036.505)
    expected_area = 13750.0 - 0.5 * (radius**2) * (math.pi / 2.0 - 1.0)
    assert js["area_sq_ft"] == pytest.approx(expected_area, abs=1e-6)


def test_ccw_parcel_with_both_left_and_right_arcs() -> None:
    # CCW closed parcel containing BOTH a left (outward) arc and a right (inward) arc:
    # (0,0) -> E 100 -> (100,0)
    # -> tangent N (0), curve left R=50 delta=90 -> chord NW -> (50,50)
    # -> tangent W (270), curve right R=30 delta=90 -> chord NW -> (20,80)
    # -> W 20 -> (0,80) -> S 80 -> (0,0)
    r1 = 50.0
    r2 = 30.0
    calls = [
        DeedCall(
            course=1,
            direction_text="N 90 E",
            bearing_azimuth_deg_from_north=90.0,
            distance_ft=100.0,
        ),
        DeedCall(
            course=2,
            direction_text="curve left",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=r1 * math.pi / 2.0,
            curve_dir="left",
            radius_ft=r1,
            delta_deg=90.0,
        ),
        DeedCall(
            course=3,
            direction_text="curve right",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=r2 * math.pi / 2.0,
            curve_dir="right",
            radius_ft=r2,
            delta_deg=90.0,
        ),
        DeedCall(
            course=4,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=20.0,
        ),
        DeedCall(
            course=5, direction_text="S 0 E", bearing_azimuth_deg_from_north=180.0, distance_ft=80.0
        ),
    ]
    js = _assert_parity(calls)
    assert js["misclosure_ft"] == pytest.approx(0.0, abs=1e-9)


def test_two_course_closed_parcel_line_and_180_arc() -> None:
    radius = 50.0
    arc_len = radius * math.pi
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="curve right",
            bearing_azimuth_deg_from_north=90.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=180.0,
        ),
    ]
    js = _assert_parity(calls)
    assert js["misclosure_ft"] == pytest.approx(0.0, abs=1e-9)
    assert js["area_sq_ft"] == pytest.approx(0.5 * math.pi * radius**2, abs=1e-6)


def test_arc_specified_by_radius_and_arc_length_without_delta() -> None:
    radius = 80.0
    arc_len = radius * math.radians(60.0)
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="curve right",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            arc_length_ft=arc_len,
        ),
        DeedCall(
            course=3,
            direction_text="S 0 E",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=140.0,
        ),
        DeedCall(
            course=4,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=40.0,
        ),
    ]
    _assert_parity(calls)


def test_non_tangent_arc_via_chord_bearing_and_radial_bearing() -> None:
    radius = 60.0
    delta = 72.0
    arc_len = radius * math.radians(delta)
    # Non-tangent arc oriented by chord_bearing (even with misleading course bearing omitted)
    chord_calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="non-tangent curve right",
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=delta,
            non_tangent=True,
            chord_bearing="S 65°30'00\" E",
        ),
        DeedCall(
            course=3,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=64.0,
        ),
    ]
    _assert_parity(chord_calls)

    # Non-tangent arc oriented by radial_bearing (tangent_in = radial - sign*90)
    radial_calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="non-tangent curve left",
            distance_ft=arc_len,
            curve_dir="left",
            radius_ft=radius,
            delta_deg=delta,
            non_tangent=True,
            radial_bearing="N 15°00'00\" W",
        ),
        DeedCall(
            course=3, direction_text="S 0 E", bearing_azimuth_deg_from_north=180.0, distance_ft=90.0
        ),
    ]
    _assert_parity(radial_calls)

    # Non-tangent arc with a conflicting course bearing ignores course bearing (uses chord/radial)
    nt_with_course = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="non-tangent curve right",
            bearing_azimuth_deg_from_north=123.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=delta,
            non_tangent=True,
            chord_bearing="S 65°30'00\" E",
        ),
        DeedCall(
            course=3,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=64.0,
        ),
    ]
    _assert_parity(nt_with_course)


def test_curve_type_circular_and_simple_accepted() -> None:
    radius = 50.0
    arc_len = radius * math.pi / 2.0
    # Python DeedCall accepts "simple"
    simple_calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="curve right",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=90.0,
            curve_type="simple",
        ),
        DeedCall(
            course=3,
            direction_text="S 0 E",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=150.0,
        ),
        DeedCall(
            course=4,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=50.0,
        ),
    ]
    simple_js = _assert_parity(simple_calls)

    # Raw JS JSON with curve_type="circular" produces identical geometry
    raw_calls = _wrap_calls(simple_calls)
    raw_calls[1]["call"]["curve_type"] = "circular"
    circular_js = _run_js(
        "math.calculateScenario(input.calculation, input.calls)",
        {"calculation": _canonical_calculation(), "calls": raw_calls},
    )
    assert circular_js == simple_js


def test_large_arc_over_180_deg_parity_and_svg_path() -> None:
    radius = 50.0
    delta = 210.0
    arc_len = radius * math.radians(delta)
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="large curve right",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=delta,
        ),
        DeedCall(
            course=3,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=25.0,
        ),
    ]
    js = _assert_parity(calls)
    assert js["segments"][1]["large_arc_flag"] == 1
    assert js["segments"][1]["sweep_flag"] == 1

    # Verify SVG path generation helper / plot rendering format matches [x, -y] convention
    # Compare against mp_export.plot_svg.primitive_svg_path
    from mp_export.plot_svg import primitive_svg_path

    plot = prepare_plot(
        PlotRequest(
            calculation_id="calc-arc",
            title="Arc parity test",
            calls=tuple(PlotCall(id=f"call-{i + 1}", call=c) for i, c in enumerate(calls)),
        )
    )
    py_arc_d, _ = primitive_svg_path(plot.geometry.primitives[1])
    assert "A 50 50 0 1 1 " in py_arc_d


def test_svg_arc_rendering_in_dom_enhance_and_plot() -> None:
    """Execute dashboard.js DOM plot(result) & enhanceRecordPlot(result) in Node with minimal DOM shim."""
    from mp_export.plot_svg import primitive_svg_path
    from mp_models.plot import PlotPlacement
    from mp_verify.plot import transform_point

    radius = 50.0
    delta = 210.0
    arc_len = radius * math.radians(delta)
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="large curve right",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=delta,
        ),
        DeedCall(
            course=3,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=25.0,
        ),
    ]
    wrapped = _wrap_calls(calls)
    placement = PlotPlacement(
        id="placed",
        calculation_id="calc-arc",
        geometry_hash="a" * 64,
        scene_id="scene-1",
        rotation_deg=90.0,
        translation=(1000.0, 2000.0),
        rationale="Synthetic",
    )
    bundle = {
        "schema_version": "1.1",
        "title": "Arc SVG test",
        "documents": [
            {"id": "doc-1", "label": "Doc", "source_name": "s.txt", "expected_page_count": 1}
        ],
        "pages": [{"id": "page-1", "document_id": "doc-1", "number": 1, "reading_status": "read"}],
        "parcels": [{"id": "parcel-1", "label": "Parcel 1"}],
        "occurrences": [
            {
                "id": "occ-arc",
                "parcel_id": "parcel-1",
                "version_label": "v1",
                "page_ids": ["page-1"],
                "transcript": "test",
                "reading_status": "read",
                "source_review_status": "reviewed",
            }
        ],
        "calls": wrapped,
        "evidence": [],
        "calculations": [_canonical_calculation()],
        "scenarios": [],
        "scenes": [
            {"id": "scene-1", "name": "Scene", "kind": "local", "units": "international_ft"}
        ],
    }
    prepared_payload = {
        "bundle": bundle,
        "revision_template": {
            "id": "rev-1",
            "label": "",
            "rationale": "",
            "tracts": [
                {
                    "id": "parcel-1",
                    "occurrence_id": "occ-arc",
                    "document_ids": ["doc-1"],
                    "call_order": ["call-1", "call-2", "call-3"],
                }
            ],
            "edits": [],
        },
        "diagnostics": [],
        "plots": {
            "geometries": [{"calculation_id": "calc-arc", "geometry_hash": "a" * 64}],
            "placements": [placement.model_dump(mode="json")],
        },
    }

    node_script = """
    const fs = require('fs');
    const vm = require('vm');
    const code = fs.readFileSync(process.argv[1], 'utf8');
    const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
    function makeEl(tag) {
      const attrs = {};
      const children = [];
      const classes = new Set();
      const el = {
        tagName: tag,
        children,
        dataset: {},
        style: {},
        attrs,
        classList: {
          add: (...c) => c.forEach(x => classes.add(x)),
          toggle: (c, f) => (f ? classes.add(c) : classes.delete(c)),
          contains: c => classes.has(c),
        },
        setAttribute: (k, v) => { attrs[k] = String(v); },
        getAttribute: k => attrs[k] ?? null,
        toggleAttribute: () => {},
        addEventListener: () => {},
        append: (...nodes) => children.push(...nodes),
        replaceChildren: (...nodes) => { children.length = 0; children.push(...nodes); },
        querySelector: sel => {
          if (sel === '[data-scenario-layer]') return scenarioLayer;
          return null;
        },
        querySelectorAll: () => [],
        getBoundingClientRect: () => ({width: 400, height: 400}),
        viewBox: { baseVal: { x: 0, y: -200, width: 200, height: 200 } },
        parentElement: { querySelector: () => scaleLabel },
        get options() { return children; },
        get cells() { return children; },
      };
      if (tag === 'tbody') Object.defineProperty(el, 'rows', { get: () => children });
      return el;
    }
    const scaleLabel = makeEl('p');
    const scenarioLayer = makeEl('g');
    const recordPlot = makeEl('svg');
    recordPlot.dataset.baselinePlot = 'calc-arc';
    recordPlot.dataset.units = 'international_ft';
    const previewPlot = makeEl('svg');
    const dashboardData = makeEl('script');
    dashboardData.textContent = JSON.stringify(payload);
    const byIdMap = new Map([
      ['dashboard-data', dashboardData],
      ['calculation-select', Object.assign(makeEl('select'), { value: 'calc-arc' })],
      ['scenario-select', Object.assign(makeEl('select'), { value: '' })],
      ['parcel-select', Object.assign(makeEl('select'), { value: 'all' })],
      ['call-body', makeEl('tbody')],
      ['plot', previewPlot],
      ['scenario-metrics', makeEl('div')],
      ['closing-angle-detail', makeEl('div')],
      ['scenario-status', makeEl('p')],
      ['scenario-rationale', makeEl('p')],
      ['baseline-diagnostics', makeEl('div')],
      ['scenario-diagnostics', makeEl('div')],
      ['revision-status', makeEl('p')],
      ['revision-label', makeEl('input')],
      ['revision-rationale', makeEl('input')],
      ['revision-download', makeEl('button')],
      ['revision-import', makeEl('input')],
      ['structured-editor-fields', makeEl('div')],
      ['reset-record', makeEl('button')],
      ['source-viewer', makeEl('dialog')],
      ['viewer-prev', makeEl('button')],
      ['viewer-next', makeEl('button')],
      ['viewer-close', makeEl('button')],
      ['plot-zoom-in', makeEl('button')],
      ['plot-zoom-out', makeEl('button')],
      ['plot-fit', makeEl('button')],
      ['plot-reset', makeEl('button')],
      ['plot-labels', makeEl('input')],
      ['plot-bearings', makeEl('input')],
      ['plot-distances', makeEl('input')],
    ]);
    const doc = {
      getElementById: id => byIdMap.get(id) || makeEl('div'),
      createElement: tag => makeEl(tag),
      createElementNS: (_ns, tag) => makeEl(tag),
      createTextNode: t => ({ textContent: t }),
      querySelectorAll: sel => {
        if (sel === '[data-baseline-plot]') return [recordPlot];
        return [];
      },
    };
    const sandbox = {
      document: doc,
      window: { localStorage: { getItem: () => null, setItem: () => {} }, addEventListener: () => {} },
      MetesRevisionDrafts: {
        RevisionDraftStore: class {
          constructor(tmpl) { this.tmpl = tmpl; this.persisted = true; this.recovered = false; this.version = 0; }
          snapshot() { return this.tmpl; }
          raw() { return null; }
          setDescription() {}
        }
      },
      MetesStructuredEditor: { mount: () => ({ refresh: () => {} }) },
      Math, Number, String, Boolean, Array, Object, Map, Set, JSON, Error, RegExp, Date, URL, Blob,
      setTimeout, module: { exports: {} },
    };
    vm.runInNewContext(code, sandbox);
    const previewPath = previewPlot.children.find(c => c.tagName === 'path');
    const scenarioPath = scenarioLayer.children.find(c => c.tagName === 'path');
    process.stdout.write(JSON.stringify({
      previewD: previewPath ? previewPath.attrs.d : null,
      scenarioD: scenarioPath ? scenarioPath.attrs.d : null,
    }));
    """
    proc = subprocess.run(
        [_node(), "-e", node_script, str(DASHBOARD_JS)],
        input=json.dumps(prepared_payload),
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    rendered = json.loads(proc.stdout)
    assert rendered["previewD"] is not None and " A " in rendered["previewD"]
    assert rendered["scenarioD"] is not None and " A " in rendered["scenarioD"]

    # Check the placed scenario SVG arc segment matches Python's transformed primitive_svg_path
    plot = prepare_plot(
        PlotRequest(
            calculation_id="calc-arc",
            title="Arc parity test",
            calls=tuple(PlotCall(id=f"call-{i + 1}", call=c) for i, c in enumerate(calls)),
        )
    )
    py_arc_d, _ = primitive_svg_path(
        plot.geometry.primitives[1],
        lambda p: transform_point(
            p, placement, native_units="international_ft", scene_units="international_ft"
        ),
    )
    # Extract A rx ry 0 largeArc sweep ex ey from both
    py_arc_cmd = "A " + py_arc_d.split(" A ", 1)[1]
    assert "A " in rendered["scenarioD"]
    js_arc_cmd = "A " + rendered["scenarioD"].split(" A ", 1)[1].split(" L ", 1)[0]
    py_nums = [float(x) for x in py_arc_cmd.split()[1:]]
    js_nums = [float(x) for x in js_arc_cmd.split()[1:]]
    assert js_nums == pytest.approx(py_nums, abs=1e-6)


@pytest.mark.parametrize(
    "bad_call",
    [
        # Missing curve_dir
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "radius_ft": 50.0,
            "delta_deg": 45.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        # Missing radius_ft
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "delta_deg": 45.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        # Non-positive radius_ft
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "radius_ft": 0.0,
            "delta_deg": 45.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "curve_dir": "left",
            "radius_ft": -50.0,
            "delta_deg": 45.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        # Missing both delta_deg and arc_length_ft (including chord-only)
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "chord_bearing": "N 45° E",
            "chord_length_ft": 70.71,
            "bearing_azimuth_deg_from_north": 0.0,
        },
        # Unsupported curve_type
        {
            "course": 2,
            "direction_text": "spiral",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 45.0,
            "curve_type": "spiral",
            "bearing_azimuth_deg_from_north": 90.0,
        },
        {
            "course": 2,
            "direction_text": "compound",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 45.0,
            "curve_type": "compound",
            "bearing_azimuth_deg_from_north": 90.0,
        },
        # Flags: exception, meander, indefinite
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 45.0,
            "is_exception": True,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 45.0,
            "is_meander": True,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 45.0,
            "is_indefinite": True,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        # delta_deg <= 0 or >= 360
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 50.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 0.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 314.16,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 360.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 400.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "arc_length_ft": 400.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        # Inconsistent redundant arc_length_ft / chord_length_ft / chord_bearing
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 90.0,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 90.0,
            "arc_length_ft": 100.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 78.54,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 90.0,
            "chord_length_ft": 95.0,
            "bearing_azimuth_deg_from_north": 90.0,
        },
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 78.54,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 90.0,
            "chord_bearing": "N 45° W",
            "bearing_azimuth_deg_from_north": 0.0,
        },
        # Non-tangent missing both chord_bearing and radial_bearing
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 78.54,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 90.0,
            "non_tangent": True,
            "bearing_azimuth_deg_from_north": 0.0,
        },
        # Non-tangent inconsistent radial and chord bearings
        {
            "course": 2,
            "direction_text": "non-tangent curve",
            "distance_ft": 78.54,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 90.0,
            "non_tangent": True,
            "radial_bearing": "N 90 E",
            "chord_bearing": "S 45 E",
        },
        # Tangent inconsistent radial and tangent bearings
        {
            "course": 2,
            "direction_text": "curve",
            "distance_ft": 78.54,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 90.0,
            "radial_bearing": "N 0 E",
            "bearing_azimuth_deg_from_north": 0.0,
        },
        # Conflicting cardinal-only direction text with chord bearing
        {
            "course": 2,
            "direction_text": "northerly",
            "distance_ft": 78.54,
            "curve_dir": "right",
            "radius_ft": 50.0,
            "delta_deg": 90.0,
            "chord_bearing": "S 0 E",
        },
    ],
)
def test_fail_closed_on_incomplete_or_unsupported_curve(bad_call: dict) -> None:
    calls = [
        {
            "id": "c1",
            "call": {
                "course": 1,
                "direction_text": "N 0 E",
                "bearing_azimuth_deg_from_north": 0.0,
                "distance_ft": 100.0,
            },
        },
        {"id": "c2", "call": bad_call},
        {
            "id": "c3",
            "call": {
                "course": 3,
                "direction_text": "S 0 E",
                "bearing_azimuth_deg_from_north": 180.0,
                "distance_ft": 100.0,
            },
        },
    ]
    assert _run_js_throws(
        "math.calculateScenario(input.calculation, input.calls)",
        {"calculation": _canonical_calculation(), "calls": calls},
    )


def test_fail_closed_on_relative_mode_curve_and_two_straight_courses() -> None:
    rel_calc = {
        "id": "calc-rel",
        "occurrence_id": "occ-rel",
        "method": "relative",
        "frame": {"units": "ft", "basis": "arbitrary_local", "name": "Local"},
        "relative": {
            "frame": {
                "origin": [0, 0],
                "first_azimuth_deg": 0,
                "orientation": "cw",
                "name": "Local",
            },
            "courses": [
                {"course_id": "c1", "distance_ft": 100},
                {"course_id": "c2", "distance_ft": 100},
                {"course_id": "c3", "distance_ft": 100},
            ],
            "constraints": [
                {
                    "constraint_id": "k1",
                    "kind": "interior",
                    "from_course": "c1",
                    "to_course": "c2",
                    "angle_deg": 60,
                },
                {
                    "constraint_id": "k2",
                    "kind": "interior",
                    "from_course": "c2",
                    "to_course": "c3",
                    "angle_deg": 60,
                },
                {
                    "constraint_id": "k3",
                    "kind": "interior",
                    "from_course": "c3",
                    "to_course": "c1",
                    "angle_deg": 60,
                },
            ],
        },
    }
    rel_calls = [
        {
            "id": "c1",
            "call": {
                "course": 1,
                "direction_text": "curve",
                "distance_ft": 100.0,
                "curve_dir": "right",
                "radius_ft": 50.0,
                "delta_deg": 90.0,
            },
        },
        {"id": "c2", "call": {"course": 2, "direction_text": "line", "distance_ft": 100.0}},
        {"id": "c3", "call": {"course": 3, "direction_text": "line", "distance_ft": 100.0}},
    ]
    assert _run_js_throws(
        "math.calculateScenario(input.calculation, input.calls)",
        {"calculation": rel_calc, "calls": rel_calls},
    )

    # Two straight courses still fail closed
    two_straight = [
        {
            "id": "c1",
            "call": {
                "course": 1,
                "direction_text": "N 0 E",
                "bearing_azimuth_deg_from_north": 0.0,
                "distance_ft": 100.0,
            },
        },
        {
            "id": "c2",
            "call": {
                "course": 2,
                "direction_text": "S 0 E",
                "bearing_azimuth_deg_from_north": 180.0,
                "distance_ft": 100.0,
            },
        },
    ]
    assert _run_js_throws(
        "math.calculateScenario(input.calculation, input.calls)",
        {"calculation": _canonical_calculation(), "calls": two_straight},
    )


def test_calculate_scenario_with_curves_does_not_mutate_inputs_and_diagnose_stays_intact() -> None:
    radius = 50.0
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="curve right",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=radius * math.pi / 2.0,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=90.0,
        ),
        DeedCall(
            course=3,
            direction_text="S 0 E",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=150.0,
        ),
        DeedCall(
            course=4,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=50.0,
        ),
    ]
    payload = {"calculation": _canonical_calculation(), "calls": _wrap_calls(calls)}
    unchanged = _run_js(
        "(() => { const before = JSON.stringify(input); math.calculateScenario(input.calculation, input.calls); return JSON.stringify(input) === before; })()",
        payload,
    )
    assert unchanged is True

    diag = _run_js("math.diagnoseScenario(input.calculation, input.calls)", payload)
    assert diag["availability"] == "unsupported"
