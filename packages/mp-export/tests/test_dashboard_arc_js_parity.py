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


def _make_dashboard_payload(
    calls: list[DeedCall],
    *,
    placements: list[dict] | None = None,
    scene_units: str = "international_ft",
    scenarios: list[dict] | None = None,
    edits: list[dict] | None = None,
) -> dict:
    wrapped = _wrap_calls(calls)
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
        "scenarios": scenarios or [],
        "scenes": [{"id": "scene-1", "name": "Scene", "kind": "local", "units": scene_units}],
    }
    return {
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
                    "call_order": [item["id"] for item in wrapped],
                }
            ],
            "edits": edits or [],
        },
        "diagnostics": [],
        "plots": {
            "geometries": [{"calculation_id": "calc-arc", "geometry_hash": "a" * 64}],
            "placements": placements or [],
        },
    }


def _run_dashboard_dom(
    prepared_payload: dict,
    tail_js: str,
    *,
    record_units: str = "international_ft",
) -> dict:
    node_script = (
        """
    const fs = require('fs');
    const vm = require('vm');
    const code = fs.readFileSync(process.argv[1], 'utf8');
    const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
    function findDescendant(node, pred) {
      for (const child of node.children) {
        if (pred(child)) return child;
        const nested = findDescendant(child, pred);
        if (nested) return nested;
      }
      return null;
    }
    function makeEl(tag) {
      const attrs = {};
      const children = [];
      const classes = new Set();
      const listeners = {};
      const el = {
        tagName: tag,
        children,
        dataset: {},
        style: {},
        attrs,
        disabled: false,
        value: '',
        title: '',
        type: '',
        classList: {
          add: (...c) => c.forEach(x => classes.add(x)),
          remove: (...c) => c.forEach(x => classes.delete(x)),
          toggle: (c, f) => (f ? classes.add(c) : classes.delete(c)),
          contains: c => classes.has(c),
        },
        setAttribute: (k, v) => { attrs[k] = String(v); },
        getAttribute: k => attrs[k] ?? null,
        toggleAttribute: () => {},
        addEventListener: (t, fn) => { (listeners[t] = listeners[t] || []).push(fn); },
        dispatchEvent: ev => {
          const evt = typeof ev === 'string' ? { type: ev, target: el, preventDefault: () => {} } : ev;
          (listeners[evt.type] || []).forEach(fn => fn(evt));
        },
        append: (...nodes) => children.push(...nodes),
        replaceChildren: (...nodes) => { children.length = 0; children.push(...nodes); },
        querySelector: sel => {
          if (sel === '[data-scenario-layer]') return scenarioLayer;
          if (sel === '[aria-invalid="true"]') return findDescendant(el, c => c.attrs['aria-invalid'] === 'true');
          const m = sel.match(/^\\[data-field="([^"]+)"\\]$/);
          if (m) return findDescendant(el, c => c.dataset.field === m[1]);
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
      else el.rows = 0;
      return el;
    }
    const scaleLabel = makeEl('p');
    const scenarioLayer = makeEl('g');
    const recordPlot = makeEl('svg');
    recordPlot.dataset.baselinePlot = 'calc-arc';
    recordPlot.dataset.units = """
        + json.dumps(record_units)
        + """;
    const previewPlot = makeEl('svg');
    const dashboardData = makeEl('script');
    dashboardData.textContent = JSON.stringify(payload);
    const callBody = makeEl('tbody');
    const scenarioSelect = Object.assign(makeEl('select'), { value: '' });
    const scenarioStatus = makeEl('p');
    const scenarioMetrics = makeEl('div');
    const byIdMap = new Map([
      ['dashboard-data', dashboardData],
      ['calculation-select', Object.assign(makeEl('select'), { value: 'calc-arc' })],
      ['scenario-select', scenarioSelect],
      ['parcel-select', Object.assign(makeEl('select'), { value: 'all' })],
      ['call-body', callBody],
      ['plot', previewPlot],
      ['scenario-metrics', scenarioMetrics],
      ['closing-angle-detail', makeEl('div')],
      ['scenario-status', scenarioStatus],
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
          constructor(tmpl) {
            this.tmpl = JSON.parse(JSON.stringify(tmpl));
            this.persisted = true; this.recovered = false; this.version = 0; this.error = '';
          }
          snapshot() { return JSON.parse(JSON.stringify(this.tmpl)); }
          _edit(id, occId) {
            let e = this.tmpl.edits.find(x => x.call_id === id);
            if (!e) { e = { call_id: id, occurrence_id: occId, raw_fields: {} }; this.tmpl.edits.push(e); }
            e.raw_fields = e.raw_fields || {};
            return e;
          }
          raw(id, field) {
            const e = this.tmpl.edits.find(x => x.call_id === id);
            return e && e.raw_fields && e.raw_fields[field] !== undefined ? e.raw_fields[field] : null;
          }
          setField(identity, field, value) { this._edit(identity.call_id, identity.occurrence_id).raw_fields[field] = value; this.version++; }
          setContext(identity, rationale, evidenceIds) { const e = this._edit(identity.call_id, identity.occurrence_id); e.rationale = rationale; e.evidence_ids = evidenceIds; }
          resetOccurrence(occId) { this.tmpl.edits = this.tmpl.edits.filter(e => e.occurrence_id !== occId); }
          setDescription(l, r) { this.tmpl.label = l; this.tmpl.rationale = r; }
        }
      },
      MetesStructuredEditor: { mount: () => ({ refresh: () => {} }) },
      Math, Number, String, Boolean, Array, Object, Map, Set, JSON, Error, RegExp, Date, URL, Blob,
      setTimeout, module: { exports: {} },
    };
    vm.runInNewContext(code, sandbox);
    """
        + tail_js
    )
    proc = subprocess.run(
        [_node(), "-e", node_script, str(DASHBOARD_JS)],
        input=json.dumps(prepared_payload),
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, f"Node failed: {proc.stderr}"
    return json.loads(proc.stdout)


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
    placement = PlotPlacement(
        id="placed",
        calculation_id="calc-arc",
        geometry_hash="a" * 64,
        scene_id="scene-1",
        rotation_deg=90.0,
        translation=(1000.0, 2000.0),
        rationale="Synthetic",
    )
    prepared_payload = _make_dashboard_payload(
        calls, placements=[placement.model_dump(mode="json")]
    )
    rendered = _run_dashboard_dom(
        prepared_payload,
        """
        const previewPath = previewPlot.children.find(c => c.tagName === 'path');
        const scenarioPath = scenarioLayer.children.find(c => c.tagName === 'path');
        process.stdout.write(JSON.stringify({
          previewD: previewPath ? previewPath.attrs.d : null,
          scenarioD: scenarioPath ? scenarioPath.attrs.d : null,
        }));
        """,
    )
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
            "radial_bearing": "N 90° E",
            "chord_bearing": "S 45° E",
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


def test_browser_treats_a_persisted_indefinite_course_note_as_indefinite() -> None:
    # verify_closure treats the CSV note as indefinite even when the flag is false.
    square = [
        DeedCall(
            course=i + 1,
            direction_text="recorded",
            bearing_azimuth_deg_from_north=az,
            distance_ft=100.0,
        )
        for i, az in enumerate((0.0, 90.0, 180.0, 270.0))
    ]
    square[1] = square[1].model_copy(update={"notes": "indefinite course - requires review"})
    assert square[1].is_indefinite is False
    assert any("indefinite" in warning for warning in verify_closure(square).warnings)
    payload = {"calculation": _canonical_calculation(), "calls": _wrap_calls(square)}
    assert _run_js_throws("math.calculateScenario(input.calculation, input.calls)", payload)
    diag = _run_js("math.diagnoseScenario(input.calculation, input.calls)", payload)
    assert diag["availability"] == "incomplete"


def test_render_calls_dom_curve_guards_and_preset_guard() -> None:
    radius = 50.0
    arc_len = radius * math.pi / 2.0
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="tangent curve right",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=90.0,
        ),
        DeedCall(
            course=3,
            direction_text="non-tangent curve right",
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=90.0,
            non_tangent=True,
            radial_bearing="S 90°00'00\" E",
        ),
        DeedCall(
            course=4,
            direction_text="chord-oriented curve right",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=90.0,
            chord_bearing="S 45°00'00\" W",
        ),
        DeedCall(
            course=5,
            direction_text="N 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=50.0,
        ),
    ]
    scenarios = [
        {
            "id": "scen-curve-dist",
            "label": "Edit curve distance",
            "calculation_id": "calc-arc",
            "edits": [
                {
                    "call_id": "call-2",
                    "distance_ft": 99.0,
                    "rationale": "Attempt distance edit on curved call",
                    "evidence_ids": [],
                }
            ],
        }
    ]
    payload = _make_dashboard_payload(calls, scenarios=scenarios)
    dom = _run_dashboard_dom(
        payload,
        """
        const rowState = row => {
          const dist = row.querySelector('[data-field="distance_ft"]');
          const bear = row.querySelector('[data-field="bearing_azimuth_deg_from_north"]');
          return {
            distDisabled: dist.disabled,
            distTitle: dist.title,
            bearDisabled: bear.disabled,
            bearTitle: bear.title,
          };
        };
        const initialRows = callBody.rows.map(rowState);
        const beforePreviewD = previewPlot.children.find(c => c.tagName === 'path')?.attrs.d || null;
        const beforeStatus = scenarioStatus.textContent;
        const beforeMetrics = scenarioMetrics.children.map(m => m.children[0].textContent);

        // Edit tangent bearing on call-2 (index 1) and verify geometry recomputes
        const tangentBear = callBody.rows[1].querySelector('[data-field="bearing_azimuth_deg_from_north"]');
        tangentBear.value = '15';
        tangentBear.dispatchEvent('input');
        const afterEditPreviewD = previewPlot.children.find(c => c.tagName === 'path')?.attrs.d || null;
        const afterEditStatus = scenarioStatus.textContent;
        const afterEditEdited = tangentBear.classList.contains('edited');
        const afterEditMetrics = scenarioMetrics.children.map(m => m.children[0].textContent);

        // Select preset attempting to edit distance_ft on curved call-2
        scenarioSelect.value = 'scen-curve-dist';
        scenarioSelect.dispatchEvent('change');
        const presetStatus = scenarioStatus.textContent;
        const presetScenarioPaths = scenarioLayer.children.filter(c => c.tagName === 'path').length;

        process.stdout.write(JSON.stringify({
          initialRows,
          beforePreviewD,
          beforeStatus,
          beforeMetrics,
          afterEditPreviewD,
          afterEditStatus,
          afterEditEdited,
          afterEditMetrics,
          presetStatus,
          presetScenarioPaths,
        }));
        """,
    )
    rows = dom["initialRows"]
    # Straight line row: both editable
    assert rows[0]["distDisabled"] is False
    assert rows[0]["bearDisabled"] is False
    # Tangent curve row: distance_ft disabled, start tangent bearing editable
    assert rows[1]["distDisabled"] is True
    assert rows[1]["distTitle"] == "Edit curve dimensions in the structured call editor."
    assert rows[1]["bearDisabled"] is False
    # Non-tangent curve row: both disabled
    assert rows[2]["distDisabled"] is True
    assert rows[2]["distTitle"] == "Edit curve dimensions in the structured call editor."
    assert rows[2]["bearDisabled"] is True
    assert (
        rows[2]["bearTitle"]
        == "Edit non-tangent or chord-oriented curve bearings in the structured call editor."
    )
    # Chord-oriented curve row: both disabled
    assert rows[3]["distDisabled"] is True
    assert rows[3]["distTitle"] == "Edit curve dimensions in the structured call editor."
    assert rows[3]["bearDisabled"] is True
    assert (
        rows[3]["bearTitle"]
        == "Edit non-tangent or chord-oriented curve bearings in the structured call editor."
    )

    # Editing tangent curve start-tangent bearing recomputes geometry
    assert dom["afterEditEdited"] is True
    assert dom["afterEditStatus"].startswith("Browser advisory")
    assert dom["afterEditPreviewD"] is not None
    assert dom["afterEditPreviewD"] != dom["beforePreviewD"]
    assert dom["afterEditMetrics"] != dom["beforeMetrics"]

    # Preset attempting to edit distance_ft on a curved call fails closed
    assert (
        dom["presetStatus"]
        == "Unresolved browser scenario: Curve dimension edits require the structured call editor."
    )
    assert dom["presetScenarioPaths"] == 0

    # Structured-draft edit title takes precedence when useStructured is true
    structured_payload = _make_dashboard_payload(
        calls,
        edits=[
            {
                "call_id": "call-2",
                "occurrence_id": "occ-arc",
                "structured_input": {"geometry_type": "circular_arc"},
            }
        ],
    )
    structured_dom = _run_dashboard_dom(
        structured_payload,
        """
        const row = callBody.rows[1];
        const dist = row.querySelector('[data-field="distance_ft"]');
        const bear = row.querySelector('[data-field="bearing_azimuth_deg_from_north"]');
        process.stdout.write(JSON.stringify({
          distDisabled: dist.disabled,
          distTitle: dist.title,
          bearDisabled: bear.disabled,
          bearTitle: bear.title,
        }));
        """,
    )
    assert structured_dom == {
        "distDisabled": True,
        "distTitle": "Use the structured call editor for this draft.",
        "bearDisabled": True,
        "bearTitle": "Use the structured call editor for this draft.",
    }


def test_locked_curve_guards_preset_bearing_draft_raw_fields_and_radial_tangent() -> None:
    radius = 50.0
    arc_len = radius * math.pi / 2.0
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        # Tangent curve with radial_bearing: flat bearing input must be disabled.
        DeedCall(
            course=2,
            direction_text="tangent curve right with radial",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=90.0,
            radial_bearing="N 90°00'00\" E",
        ),
        # Non-tangent curve with radial_bearing: preset bearing edit must be flagged unsupported.
        DeedCall(
            course=3,
            direction_text="non-tangent curve right",
            bearing_azimuth_deg_from_north=90.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=90.0,
            non_tangent=True,
            radial_bearing="S 00°00'00\" E",
        ),
        DeedCall(
            course=4,
            direction_text="S 90 W",
            bearing_azimuth_deg_from_north=270.0,
            distance_ft=100.0,
        ),
    ]
    scenarios = [
        {
            "id": "scen-radial-bearing",
            "label": "Edit non-tangent curve bearing",
            "calculation_id": "calc-arc",
            "edits": [
                {
                    "call_id": "call-3",
                    "bearing_azimuth_deg_from_north": 120.0,
                    "rationale": "Attempt bearing edit on non-tangent radial curve",
                    "evidence_ids": [],
                }
            ],
        }
    ]
    payload = _make_dashboard_payload(calls, scenarios=scenarios)
    dom = _run_dashboard_dom(
        payload,
        """
        const row2Bear = callBody.rows[1].querySelector('[data-field="bearing_azimuth_deg_from_north"]');
        scenarioSelect.value = 'scen-radial-bearing';
        scenarioSelect.dispatchEvent('change');
        const row3BearAfter = callBody.rows[2].querySelector('[data-field="bearing_azimuth_deg_from_north"]');
        process.stdout.write(JSON.stringify({
          tangentRadialBearDisabled: row2Bear.disabled,
          presetStatus: scenarioStatus.textContent,
          presetPaths: scenarioLayer.children.filter(c => c.tagName === 'path').length,
          row3BearValue: row3BearAfter.value,
        }));
        """,
    )
    assert dom["tangentRadialBearDisabled"] is True
    assert dom["presetStatus"].startswith("Unresolved browser scenario:")
    assert "structured call editor" in dom["presetStatus"]
    assert dom["presetPaths"] == 0
    assert str(dom["row3BearValue"]) != "120"

    # Saved/imported non-structured draft with raw_fields.distance_ft on a curved call
    # must trigger unsupported status instead of silently plotting stale geometry.
    saved_dist_payload = _make_dashboard_payload(
        calls,
        edits=[
            {
                "call_id": "call-2",
                "occurrence_id": "occ-arc",
                "raw_fields": {"distance_ft": "99"},
            }
        ],
    )
    saved_dist_dom = _run_dashboard_dom(
        saved_dist_payload,
        """
        process.stdout.write(JSON.stringify({
          status: scenarioStatus.textContent,
          paths: scenarioLayer.children.filter(c => c.tagName === 'path').length,
        }));
        """,
    )
    assert saved_dist_dom["status"] == (
        "Unresolved browser scenario: Curve edits require the structured call editor."
    )
    assert saved_dist_dom["paths"] == 0

    # Saved/imported non-structured draft with raw_fields.bearing_azimuth_deg_from_north on a locked curve
    saved_bear_payload = _make_dashboard_payload(
        calls,
        edits=[
            {
                "call_id": "call-3",
                "occurrence_id": "occ-arc",
                "raw_fields": {"bearing_azimuth_deg_from_north": "120"},
            }
        ],
    )
    saved_bear_dom = _run_dashboard_dom(
        saved_bear_payload,
        """
        process.stdout.write(JSON.stringify({
          status: scenarioStatus.textContent,
          paths: scenarioLayer.children.filter(c => c.tagName === 'path').length,
        }));
        """,
    )
    assert saved_bear_dom["status"] == (
        "Unresolved browser scenario: Curve edits require the structured call editor."
    )
    assert saved_bear_dom["paths"] == 0


def test_enhance_record_plot_unit_conversion_rotation_and_unplaced() -> None:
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
    plot = prepare_plot(
        PlotRequest(
            calculation_id="calc-arc",
            title="Arc parity test",
            calls=tuple(PlotCall(id=f"call-{i + 1}", call=c) for i, c in enumerate(calls)),
        )
    )

    # Case 1: international_ft -> m with non-zero rotation 37.5 deg
    placement = PlotPlacement(
        id="placed-metric",
        calculation_id="calc-arc",
        geometry_hash="a" * 64,
        scene_id="scene-1",
        rotation_deg=37.5,
        translation=(500.0, 1200.0),
        rationale="Metric rotated placement",
    )
    metric_payload = _make_dashboard_payload(
        calls,
        placements=[placement.model_dump(mode="json")],
        scene_units="m",
    )
    metric_dom = _run_dashboard_dom(
        metric_payload,
        """
        const scenarioPath = scenarioLayer.children.find(c => c.tagName === 'path');
        process.stdout.write(JSON.stringify({
          scenarioD: scenarioPath ? scenarioPath.attrs.d : null,
          rotation: scenarioLayer.dataset.rotation,
        }));
        """,
        record_units="m",
    )
    assert float(metric_dom["rotation"]) == 37.5
    assert metric_dom["scenarioD"] is not None and " A " in metric_dom["scenarioD"]
    py_arc_d, _ = primitive_svg_path(
        plot.geometry.primitives[1],
        lambda p: transform_point(p, placement, native_units="international_ft", scene_units="m"),
    )
    py_arc_nums = [float(x) for x in ("A " + py_arc_d.split(" A ", 1)[1]).split()[1:]]
    js_arc_cmd = "A " + metric_dom["scenarioD"].split(" A ", 1)[1].split(" L ", 1)[0]
    js_arc_nums = [float(x) for x in js_arc_cmd.split()[1:]]
    assert js_arc_nums == pytest.approx(py_arc_nums, abs=1e-6)
    # Radius converted to meters: 50 * 0.3048 = 15.24
    assert js_arc_nums[0] == pytest.approx(50.0 * 0.3048, abs=1e-6)

    # Case 2: placement == null (empty placements) and status == "unplaced"
    for extra_placements in (
        [],
        [
            {
                "id": "unplaced-1",
                "calculation_id": "calc-arc",
                "geometry_hash": "a" * 64,
                "scene_id": "scene-1",
                "status": "unplaced",
                "rotation_deg": 45.0,
                "translation": [999.0, 999.0],
                "rationale": "Unplaced",
            }
        ],
    ):
        unplaced_payload = _make_dashboard_payload(calls, placements=extra_placements)
        unplaced_dom = _run_dashboard_dom(
            unplaced_payload,
            """
            const scenarioPath = scenarioLayer.children.find(c => c.tagName === 'path');
            process.stdout.write(JSON.stringify({
              scenarioD: scenarioPath ? scenarioPath.attrs.d : null,
              rotation: scenarioLayer.dataset.rotation,
              translation: scenarioLayer.dataset.translation,
            }));
            """,
        )
        assert float(unplaced_dom["rotation"]) == 0.0
        assert unplaced_dom["translation"] == "[0,0]"
        py_native_arc_d, _ = primitive_svg_path(plot.geometry.primitives[1])
        py_native_nums = [float(x) for x in ("A " + py_native_arc_d.split(" A ", 1)[1]).split()[1:]]
        js_native_cmd = "A " + unplaced_dom["scenarioD"].split(" A ", 1)[1].split(" L ", 1)[0]
        js_native_nums = [float(x) for x in js_native_cmd.split()[1:]]
        assert js_native_nums == pytest.approx(py_native_nums, abs=1e-6)


def test_two_180_deg_arcs_full_circle_area_parity() -> None:
    radius = 50.0
    arc_len = radius * math.pi
    calls = [
        DeedCall(
            course=1,
            direction_text="curve right first half",
            bearing_azimuth_deg_from_north=0.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=180.0,
        ),
        DeedCall(
            course=2,
            direction_text="curve right second half",
            bearing_azimuth_deg_from_north=180.0,
            distance_ft=arc_len,
            curve_dir="right",
            radius_ft=radius,
            delta_deg=180.0,
        ),
    ]
    js = _assert_parity(calls)
    assert js["misclosure_ft"] == pytest.approx(0.0, abs=1e-9)
    assert js["area_sq_ft"] == pytest.approx(math.pi * radius**2, abs=1e-6)


def test_non_tangent_radial_misleading_bearing_and_fail_closed_cases() -> None:
    radius = 60.0
    delta = 72.0
    arc_len = radius * math.radians(delta)
    # non_tangent=True + radial_bearing + misleading bearing_azimuth_deg_from_north (no chord_bearing)
    calls = [
        DeedCall(
            course=1, direction_text="N 0 E", bearing_azimuth_deg_from_north=0.0, distance_ft=100.0
        ),
        DeedCall(
            course=2,
            direction_text="non-tangent curve left",
            bearing_azimuth_deg_from_north=123.0,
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
    _assert_parity(calls)

    # Inherited tangent (bearing == null, non_tangent=False, no chord_bearing) fails closed
    inherited_tangent_payload = {
        "calculation": _canonical_calculation(),
        "calls": [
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
                    "direction_text": "curve right",
                    "bearing_azimuth_deg_from_north": None,
                    "distance_ft": arc_len,
                    "curve_dir": "right",
                    "radius_ft": radius,
                    "delta_deg": delta,
                    "non_tangent": False,
                },
            },
        ],
    }
    assert _run_js_throws(
        "math.calculateScenario(input.calculation, input.calls)", inherited_tangent_payload
    )

    # Positive deflection mismatch (deflection > 0 yet deflection != delta / 2) fails closed
    pos_deflection_mismatch = {
        "calculation": _canonical_calculation(),
        "calls": [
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
                    "direction_text": "curve right",
                    "bearing_azimuth_deg_from_north": 0.0,
                    "distance_ft": 50.0 * math.pi / 2.0,
                    "curve_dir": "right",
                    "radius_ft": 50.0,
                    "delta_deg": 90.0,
                    "chord_bearing": "N 30° E",
                },
            },
        ],
    }
    assert _run_js_throws(
        "math.calculateScenario(input.calculation, input.calls)", pos_deflection_mismatch
    )


def test_parse_quadrant_bearing_and_calculate_scenario_parity() -> None:
    from mp_bearing.azimuth import bearing_to_azimuth

    samples = [
        "North 45° E",
        "N 45º E",
        'N 45° 30" E',
        "N 45°30', 15\" E",
    ]
    for text in samples:
        py_az = bearing_to_azimuth(text)
        assert py_az is not None
        js_q = _run_js("math.parseQuadrantBearing(input.text)", {"text": text})
        assert js_q == pytest.approx(py_az, abs=1e-9)
        js_b = _run_js("math.parseBearing(input.text)", {"text": text})
        assert js_b == pytest.approx(py_az, abs=1e-9)

        # Also verify calculateScenario parity when supplied via chord_bearing
        calls = [
            DeedCall(
                course=1,
                direction_text="N 0 E",
                bearing_azimuth_deg_from_north=0.0,
                distance_ft=100.0,
            ),
            DeedCall(
                course=2,
                direction_text="non-tangent curve right",
                distance_ft=60.0 * math.radians(60.0),
                curve_dir="right",
                radius_ft=60.0,
                delta_deg=60.0,
                non_tangent=True,
                chord_bearing=text,
            ),
            DeedCall(
                course=3,
                direction_text="S 90 W",
                bearing_azimuth_deg_from_north=270.0,
                distance_ft=50.0,
            ),
        ]
        _assert_parity(calls)

    # parseBearing still accepts bare numeric azimuths for straight-course workbench input
    assert _run_js("math.parseBearing(input.text)", {"text": "45"}) == pytest.approx(45.0)

    # parseQuadrantBearing and curve chord_bearing / radial_bearing reject bare numeric "45"
    assert bearing_to_azimuth("45") is None
    assert _run_js_throws("math.parseQuadrantBearing(input.text)", {"text": "45"})
    # Curly quotes in quadrant bearings are rejected to match Python bearing_to_azimuth
    curly_bearing = "N 45°30\u201915\u201d E"
    assert bearing_to_azimuth(curly_bearing) is None
    assert _run_js_throws("math.parseQuadrantBearing(input.text)", {"text": curly_bearing})
    for field in ("chord_bearing", "radial_bearing"):
        bad_payload = {
            "calculation": _canonical_calculation(),
            "calls": [
                {
                    "id": "c1",
                    "call": {
                        "course": 1,
                        "direction_text": "curve right",
                        "distance_ft": 78.54,
                        "curve_dir": "right",
                        "radius_ft": 50.0,
                        "delta_deg": 90.0,
                        "non_tangent": True,
                        field: "45",
                    },
                }
            ],
        }
        assert _run_js_throws("math.calculateScenario(input.calculation, input.calls)", bad_payload)


@pytest.mark.parametrize(
    ("radial", "rejected"), [("N 89°55'00\" E", True), ("N 90°00'00\" E", False)]
)
def test_sweep_uncertainty_does_not_widen_browser_tangent_radial_tolerance(
    radial: str, rejected: bool
) -> None:
    # A 10 ft arc on a 5 ft radius: the sweep uncertainty must not admit a 5' radial error.
    curve = {
        "course": 1,
        "direction_text": "curve",
        "distance_ft": 10.0,
        "curve_dir": "right",
        "radius_ft": 5.0,
        "arc_length_ft": 10.0,
        "radial_bearing": radial,
        "bearing_azimuth_deg_from_north": 0.0,
    }
    payload = {"calculation": _canonical_calculation(), "calls": [{"id": "c1", "call": curve}]}
    throws = _run_js_throws("math.calculateScenario(input.calculation, input.calls)", payload)
    assert throws is rejected


@pytest.mark.parametrize(
    ("direction", "rejected"), [("southwesterly", True), ("northeasterly", False)]
)
def test_browser_checks_cardinal_direction_against_a_radial_derived_chord(
    direction: str, rejected: bool
) -> None:
    # Non-tangent right curve, radial east, 90 degree sweep: the chord runs northeast.
    call = DeedCall(
        course=1,
        direction_text=direction,
        distance_ft=50.0 * math.pi / 2.0,
        curve_dir="right",
        radius_ft=50.0,
        delta_deg=90.0,
        non_tangent=True,
        radial_bearing="N 90°00'00\" E",
    )
    python_rejects = any("indefinite" in w for w in verify_closure([call]).warnings)
    assert python_rejects is rejected
    payload = {"calculation": _canonical_calculation(), "calls": _wrap_calls([call])}
    throws = _run_js_throws("math.calculateScenario(input.calculation, input.calls)", payload)
    assert throws is rejected
