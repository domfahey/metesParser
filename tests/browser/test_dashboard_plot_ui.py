"""Actual Chromium checks; run explicitly with make test-dashboard-browser."""

import json
import math
import os
from pathlib import Path

import pytest
from mp_export.dashboard_html import render_dashboard
from mp_models.dashboard import DashboardBundle
from mp_verify.dashboard import calculate_dashboard

pytestmark = pytest.mark.skipif(
    os.environ.get("METESPARSER_BROWSER_TESTS") != "1",
    reason="Explicit browser target installs/preflights Chromium",
)
ROOT = Path(__file__).resolve().parents[2]
SCREENSHOTS = ROOT / "output/playwright/plot-validation"


def fixture_data():
    return json.loads(
        (ROOT / "packages/mp-review/tests/fixtures/dashboard-absolute.json").read_text()
    )


def overlay_data():
    value = fixture_data()
    value["schema_version"] = "1.1"
    value["calculations"][0]["frame"]["foot_definition"] = "international_ft"
    value["scenes"] = [
        {
            "id": "map-scene",
            "name": "Synthetic feet",
            "kind": "local",
            "units": "international_ft",
            "basis": "local",
        }
    ]
    value["map_sources"] = [
        {
            "id": "map-source",
            "label": "Supplied synthetic map",
            "sha256": "a" * 64,
            "filename": "supplied.json",
            "native_units": "international_ft",
        }
    ]
    value["vector_layers"] = [
        {
            "id": "tax-map",
            "label": "Synthetic context",
            "scene_id": "map-scene",
            "source_id": "map-source",
            "geometry_type": "Polygon",
            "coordinates": [
                [[990, 1990], [1120, 1990], [1120, 2130], [990, 2130], [990, 1990]],
                [[1020, 2020], [1030, 2020], [1030, 2030], [1020, 2030], [1020, 2020]],
            ],
        }
    ]
    prepared = calculate_dashboard(DashboardBundle.model_validate(value))
    value["placements"] = [
        {
            "id": "deed-placement",
            "calculation_id": "calc-one",
            "geometry_hash": prepared.plots.geometries[0].geometry_hash,
            "scene_id": "map-scene",
            "rotation_deg": 0,
            "translation": [1000, 2000],
            "status": "approximate",
            "rationale": "Synthetic context only",
        }
    ]
    return value


@pytest.fixture
def open_dashboard(tmp_path):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        contexts = []
        SCREENSHOTS.mkdir(parents=True, exist_ok=True)

        def open_page(value=None, width=1200, theme="light"):
            # Copy the HTML by itself: source directories are never available to the browser.
            delivery = tmp_path / f"standalone-{len(contexts)}.html"
            delivery.write_text(
                render_dashboard(
                    calculate_dashboard(DashboardBundle.model_validate(value or fixture_data()))
                )
            )
            context = browser.new_context(
                viewport={"width": width, "height": 900}, color_scheme=theme
            )
            contexts.append(context)
            remote = []
            errors = []

            def intercept(route):
                if route.request.url.startswith(("http:", "https:")):
                    remote.append(route.request.url)
                    route.abort()
                else:
                    route.continue_()

            context.route("**/*", intercept)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(delivery.as_uri())
            page.wait_for_function(
                "!document.getElementById('scenario-status').textContent.includes('Loading')"
            )
            page._dashboard_remote = remote
            page._dashboard_errors = errors
            return page

        yield open_page
        for context in contexts:
            context.close()
        browser.close()


@pytest.mark.parametrize(
    "width,theme", [(1200, "light"), (1200, "dark"), (400, "light"), (400, "dark")]
)
def test_offline_source_selection_keyboard_and_responsive_plot(
    open_dashboard, width, theme, tmp_path
):
    page = open_dashboard(width=width, theme=theme)
    course = page.locator('[data-plot-call="call-one"]')
    course.focus()
    course.press("Enter")
    assert page.locator("#source-viewer").evaluate("node => node.open")
    assert "Synthetic deed" in page.locator("#viewer-label").inner_text()
    assert page.locator(".selected-source-crop").get_attribute("alt") == "Synthetic first distance"
    assert page.locator('[data-call-row="call-one"]').evaluate(
        "node => node.classList.contains('selected-call')"
    )
    page.locator("#viewer-close").click()
    assert course.evaluate("node => node === document.activeElement")
    assert page.locator("body").evaluate("node => node.scrollWidth <= window.innerWidth")
    page.locator("#plot-gap-detail summary").click()
    assert "not a recorded course" in page.locator("#plot-gap-detail").inner_text()
    page.locator("#workbench").screenshot(path=str(SCREENSHOTS / f"plot-{width}-{theme}.png"))
    assert page._dashboard_remote == []
    assert page._dashboard_errors == []


def test_zoom_pan_fit_reset_and_scale_do_not_change_geometry(open_dashboard):
    page = open_dashboard()
    plot = page.locator('[data-baseline-plot="calc-one"]')
    initial = plot.get_attribute("viewBox")
    course = page.locator('[data-baseline-layer="calc-one"]').inner_html()
    scale = float(plot.get_attribute("data-scale-length"))
    page.locator("#plot-zoom-in").click()
    assert plot.get_attribute("viewBox") != initial
    assert float(plot.get_attribute("data-scale-length")) <= scale
    plot.focus()
    before_pan = plot.get_attribute("viewBox")
    plot.press("ArrowRight")
    assert plot.get_attribute("viewBox") != before_pan
    plot.scroll_into_view_if_needed()
    before_drag = plot.get_attribute("viewBox")
    bounds = plot.bounding_box()
    page.mouse.move(bounds["x"] + bounds["width"] - 12, bounds["y"] + bounds["height"] - 12)
    page.mouse.down()
    page.mouse.move(bounds["x"] + bounds["width"] - 42, bounds["y"] + bounds["height"] - 32)
    page.mouse.up()
    assert plot.get_attribute("viewBox") != before_drag
    assert plot.evaluate(
        "node => Math.abs(Number(node.dataset.scalePixels)/Number(node.dataset.scaleLength)-Math.min(node.getBoundingClientRect().width/node.viewBox.baseVal.width,node.getBoundingClientRect().height/node.viewBox.baseVal.height)) < .001"
    )
    page.locator("#plot-fit").click()
    assert plot.get_attribute("viewBox") == initial
    page.locator("#plot-zoom-out").click()
    page.locator("#plot-reset").click()
    assert plot.get_attribute("viewBox") == initial
    assert page.locator('[data-baseline-layer="calc-one"]').inner_html() == course


def test_map_controls_scenario_edit_and_reset_preserve_frozen_placement(open_dashboard, tmp_path):
    page = open_dashboard(overlay_data())
    record = page.locator('[data-baseline-layer="calc-one"]').inner_html()
    findings = page.locator("#findings").inner_html()
    transcript = page.locator("#transcript-occ-one").inner_text()
    scenario = page.locator('[data-scenario-layer="calc-one"]')
    before = scenario.locator("path").get_attribute("d")
    assert scenario.get_attribute("data-translation") == "[1000,2000]"
    page.locator(".map-provenance summary").click()
    page.locator('[data-layer-toggle="tax-map"]').uncheck()
    assert page.locator('[data-map-layer="tax-map"]').is_hidden()
    page.locator('[data-layer-toggle="tax-map"]').check()
    opacity = page.locator('[data-layer-opacity="tax-map"]')
    opacity.focus()
    opacity.press("Home")
    for _ in range(4):
        opacity.press("ArrowRight")
    assert (
        page.locator('[data-map-layer="tax-map"]').evaluate("node => node.style.opacity") == "0.2"
    )
    assert page.locator(".map-polygon").get_attribute("fill-rule") == "evenodd"
    page.locator("#scenario-select").select_option("scenario-one")
    assert scenario.locator("path").get_attribute("d") != before
    assert scenario.get_attribute("data-translation") == "[1000,2000]"
    field = page.get_by_label("call-one: Distance in feet", exact=True)
    field.fill("invalid")
    assert field.get_attribute("aria-invalid") == "true"
    assert "Correct the highlighted invalid input" in page.locator("#scenario-status").inner_text()
    page.locator("#reset-record").click()
    assert scenario.locator("path").get_attribute("d") == before
    assert page.locator('[data-baseline-layer="calc-one"]').inner_html() == record
    assert page.locator("#findings").inner_html() == findings
    assert page.locator("#transcript-occ-one").inner_text() == transcript
    page.locator('[data-baseline-plot="calc-one"]').screenshot(
        path=str(SCREENSHOTS / "placed-vector.png")
    )
    assert page._dashboard_remote == []
    assert page._dashboard_errors == []


@pytest.mark.parametrize("kind", ["missing-bearing", "spiral"])
def test_unresolved_scenarios_keep_the_available_baseline_visible(open_dashboard, kind):
    value = fixture_data()
    value["scenarios"] = []
    if kind == "missing-bearing":
        value["calls"][1]["call"]["bearing_azimuth_deg_from_north"] = None
    else:
        value["calls"][1]["call"].update(curve_type="spiral", arc_length_ft=50)
    page = open_dashboard(value)
    assert page.locator('[data-baseline-plot="calc-one"]').is_visible()
    assert page.locator('[data-plot-call="call-one"]').evaluate(
        "node => node.getTotalLength() > 0 && getComputedStyle(node).stroke !== 'none'"
    )
    assert page.locator('[data-plot-call="call-two"]').count() == 0
    assert page.locator('[data-unresolved-call="call-two"]').count() == 1
    assert page.locator('[data-scenario-layer="calc-one"] path').count() == 0
    assert "Unresolved browser scenario" in page.locator("#scenario-status").inner_text()
    page.locator('[data-baseline-plot="calc-one"]').screenshot(
        path=str(SCREENSHOTS / f"{kind}.png")
    )
    assert page._dashboard_remote == []
    assert page._dashboard_errors == []


def test_circular_arc_scenario_can_close_without_changing_canonical_findings(open_dashboard):
    value = fixture_data()
    value["scenarios"] = []
    value["calls"] = value["calls"][:3]
    value["occurrences"][0]["transcript"] = (
        "BEGINNING; a 90° curve right with north tangent, radius 100 feet and arc 157.08 feet; "
        "South 100 feet; West 99 feet."
    )
    arc, south, west = value["calls"]
    arc.update(quote="Course 1: 90° curve right, arc 157.08 feet.", distance_text="157.08 feet")
    arc["call"].update(
        curve_dir="right",
        radius_ft=100,
        delta_deg=90,
        arc_length_ft=50 * math.pi,
        distance_ft=50 * math.pi,
    )
    south.update(quote="Course 2: South 100 feet.", distance_text="100 feet")
    south["call"].update(
        direction_text="South", distance_ft=100, bearing_azimuth_deg_from_north=180
    )
    west.update(quote="Course 3: West 99 feet.", distance_text="99 feet")
    west["call"].update(direction_text="West", distance_ft=99, bearing_azimuth_deg_from_north=270)

    page = open_dashboard(value)
    baseline = page.locator('[data-baseline-layer="calc-one"]')
    assert "A 100 100" in baseline.locator('[data-plot-call="call-one"]').get_attribute("d")
    findings = page.locator('[data-record-result="calc-one"]')
    assert "needs_review" in findings.inner_text()
    baseline_html, findings_html = baseline.inner_html(), findings.inner_html()
    scenario = page.locator('[data-scenario-layer="calc-one"] path')
    assert " A 100 100 " in scenario.get_attribute("d")
    misclosure = page.locator("#scenario-metrics .metric").filter(has_text="Misclosure (ft)")
    assert float(misclosure.locator("strong").inner_text()) == pytest.approx(1)

    page.get_by_label("call-three: Distance in feet", exact=True).fill("100")
    assert float(misclosure.locator("strong").inner_text()) == pytest.approx(0)
    status = page.locator("#scenario-status").inner_text()
    assert "Browser advisory · straight and circular-arc courses" in status
    assert "not engine verification" in status
    assert baseline.inner_html() == baseline_html
    assert findings.inner_html() == findings_html
    assert page._dashboard_remote == []
    assert page._dashboard_errors == []


def test_occurrence_switch_restores_its_own_frozen_scene(open_dashboard):
    import copy

    value = overlay_data()
    occurrence = copy.deepcopy(value["occurrences"][0])
    occurrence.update(id="occ-two", version_label="Independent second occurrence")
    value["occurrences"].append(occurrence)
    for source in list(value["calls"]):
        item = copy.deepcopy(source)
        item.update(id="copy-" + source["id"], occurrence_id="occ-two")
        value["calls"].append(item)
    calculation = copy.deepcopy(value["calculations"][0])
    calculation.update(id="calc-two", occurrence_id="occ-two")
    value["calculations"].append(calculation)
    page = open_dashboard(value)
    first = page.locator('[data-baseline-plot="calc-one"]')
    second = page.locator('[data-baseline-plot="calc-two"]')
    initial = first.locator("[data-scenario-layer] path").get_attribute("d")
    page.locator("#calculation-select").select_option("calc-two")
    assert first.is_hidden()
    assert second.is_visible()
    assert second.locator("[data-map-layer]").count() == 0
    assert second.locator("[data-scenario-layer]").get_attribute("data-translation") == "[0,0]"
    page.locator("#calculation-select").select_option("calc-one")
    assert first.is_visible()
    assert second.is_hidden()
    assert first.locator("[data-scenario-layer] path").get_attribute("d") == initial
    assert first.locator("[data-scenario-layer]").get_attribute("data-translation") == "[1000,2000]"


def test_raster_outer_edges_follow_pixel_center_affine_and_controls(open_dashboard, tmp_path):
    value = overlay_data()
    import base64
    import hashlib
    import struct
    import zlib

    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload))
        )

    raw = b"\0\x30\x70\x90\xee\xee\xee\0\xee\xee\xee\x30\x70\x90"
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    digest = hashlib.sha256(png).hexdigest()
    value["map_sources"].append(
        {
            "id": "scan-source",
            "label": "Synthetic supplied scan",
            "filename": "synthetic.png",
            "sha256": digest,
            "native_units": "international_ft",
        }
    )
    value["raster_layers"] = [
        {
            "id": "scan",
            "label": "Synthetic scan",
            "scene_id": "map-scene",
            "source_id": "scan-source",
            "mime_type": "image/png",
            "width": 2,
            "height": 2,
            "sha256": digest,
            "data_base64": base64.b64encode(png).decode(),
            "registration": {"matrix": [0, 40, 1040, 40, 0, 2040], "method": "supplied_affine"},
        }
    ]
    page = open_dashboard(value)
    image = page.locator('[data-raster-layer="scan"]')
    assert image.count() == 1
    assert image.get_attribute("x") == "-0.5"
    assert image.get_attribute("y") == "-0.5"
    corners = image.evaluate(
        "node => [[-.5,-.5],[1.5,1.5]].map(([x,y])=>{const p=new DOMPoint(x,y).matrixTransform(node.getCTM()).matrixTransform(node.ownerSVGElement.getCTM().inverse());return [p.x,p.y];})"
    )
    assert corners[0] == pytest.approx([1020, -2020], abs=0.001)
    assert corners[1] == pytest.approx([1100, -2100], abs=0.001)
    before = page.locator('[data-baseline-layer="calc-one"]').inner_html()
    page.locator(".map-provenance summary").click()
    page.locator('[data-layer-toggle="scan"]').uncheck()
    assert page.locator('[data-map-layer="scan"]').is_hidden()
    assert page.locator('[data-map-layer="tax-map"]').is_visible()
    page.locator('[data-layer-toggle="scan"]').check()
    opacity = page.locator('[data-layer-opacity="scan"]')
    opacity.focus()
    opacity.press("Home")
    opacity.press("ArrowRight")
    assert page.locator('[data-map-layer="scan"]').evaluate("node=>node.style.opacity") == "0.05"
    assert page.locator('[data-baseline-layer="calc-one"]').inner_html() == before
    opacity.press("End")
    page.locator('[data-baseline-plot="calc-one"]').screenshot(path=str(SCREENSHOTS / "raster.png"))
    assert page._dashboard_remote == []
    assert page._dashboard_errors == []


def test_diagnostic_candidates_preserve_baseline_reset_and_source_occurrence(open_dashboard):
    value = fixture_data()
    value["calls"][0]["call"]["distance_ft"] = 100.5
    page = open_dashboard(value)
    baseline = page.locator("#baseline-diagnostics")
    scenario = page.locator("#scenario-diagnostics")
    baseline_html = baseline.inner_html()
    frozen = page.locator("#dashboard-data").text_content()
    assert "0.500" in baseline.inner_text()
    assert (
        baseline.locator('[data-diagnostic-call="call-one"]').get_attribute("data-distance-rank")
        == "1"
    )
    assert (
        baseline.locator('[data-diagnostic-call="call-three"]').get_attribute("data-distance-rank")
        == "1"
    )
    candidate = baseline.locator('[data-diagnostic-source="call-one"]')
    candidate.focus()
    candidate.press("Enter")
    assert page.locator("#source-viewer").evaluate("node => node.open")
    assert "call-one" in page.locator(".selected-source-detail").inner_text()
    assert page.locator(".selected-source-crop").get_attribute("alt") == "Synthetic first distance"
    page.locator("#viewer-close").click()
    page.locator('input[aria-label="call-one: Distance in feet"]').fill("100")
    assert "direction ranking unavailable" in scenario.inner_text().lower()
    assert baseline.inner_html() == baseline_html
    page.locator("#reset-record").click()
    assert "0.500" in scenario.inner_text()
    assert baseline.inner_html() == baseline_html
    assert page.locator("#dashboard-data").text_content() == frozen
    assert page._dashboard_errors == []
    assert page._dashboard_remote == []


def test_diagnostic_source_button_selects_current_occurrence_page(open_dashboard):
    import copy

    value = fixture_data()
    value["documents"][0]["expected_page_count"] = 2
    page_two = copy.deepcopy(value["pages"][0])
    page_two.update(id="page-two", number=2, label="Second occurrence source")
    value["pages"].append(page_two)
    occurrence = copy.deepcopy(value["occurrences"][0])
    occurrence.update(id="occ-two", version_label="Second occurrence", page_ids=["page-two"])
    value["occurrences"].append(occurrence)
    for original in list(value["calls"]):
        call = copy.deepcopy(original)
        call.update(id="copy-" + original["id"], occurrence_id="occ-two", page_id="page-two")
        value["calls"].append(call)
    calc = copy.deepcopy(value["calculations"][0])
    calc.update(id="calc-two", occurrence_id="occ-two")
    value["calculations"].append(calc)
    evidence = copy.deepcopy(value["evidence"][0])
    evidence.update(
        id="evidence-two",
        occurrence_id="occ-two",
        page_id="page-two",
        call_id="copy-call-one",
        label="Second occurrence crop",
    )
    value["evidence"].append(evidence)
    page = open_dashboard(value)
    page.locator("#calculation-select").select_option("calc-two")
    candidate = page.locator('#scenario-diagnostics [data-diagnostic-source="copy-call-one"]')
    candidate.click()
    assert "page 2" in page.locator("#viewer-label").inner_text()
    assert "copy-call-one" in page.locator(".selected-source-detail").inner_text()
    assert page.locator(".selected-source-crop").get_attribute("alt") == "Second occurrence crop"
    page.locator("#viewer-close").click()
    page.locator("#reset-record").click()
    page.locator('#baseline-diagnostics [data-diagnostic-source="copy-call-one"]').click()
    assert "page 2" in page.locator("#viewer-label").inner_text()
    assert page._dashboard_errors == []


def test_draft_recovery_preserves_invalid_input_and_download(open_dashboard):
    page = open_dashboard()
    bearing = page.get_by_label("call-one: Azimuth or quadrant bearing", exact=True)
    bearing.fill(" N  ")
    page.get_by_label("call-one: Draft note", exact=True).fill("  check page 1\nkeep this  ")
    page.reload()
    page.wait_for_selector("#call-body input")
    assert bearing.input_value() == " N  "
    assert bearing.get_attribute("aria-invalid") == "true"
    assert page.get_by_label("call-one: Draft note", exact=True).input_value() == (
        "  check page 1\nkeep this  "
    )
    assert "Unresolved" in page.locator("#scenario-status").inner_text()
    assert "Recovered" in page.locator("#revision-status").inner_text()
    with page.expect_download() as download_info:
        page.locator("#revision-download").click()
    saved = json.loads(Path(download_info.value.path()).read_text())
    edit = next(item for item in saved["edits"] if item["call_id"] == "call-one")
    assert edit["raw_fields"]["bearing_azimuth_deg_from_north"] == " N  "
    assert edit["raw_fields"]["notes"] == "  check page 1\nkeep this  "
    assert "canonical_status" not in saved
    assert page._dashboard_errors == []


def test_draft_import_rejects_other_baseline_and_reset_is_durable(open_dashboard):
    page = open_dashboard()
    distance = page.get_by_label("call-one: Distance in feet", exact=True)
    distance.fill("101")
    with page.expect_download() as download_info:
        page.locator("#revision-download").click()
    saved = json.loads(Path(download_info.value.path()).read_text())
    saved["baseline"]["bundle_sha256"] = "b" * 64
    page.locator("#revision-import").set_input_files(
        {"name": "wrong.json", "mimeType": "application/json", "buffer": json.dumps(saved).encode()}
    )
    page.wait_for_function(
        "() => document.getElementById('revision-status').textContent.includes('baseline')"
    )
    assert distance.input_value() == "101"
    page.locator("#reset-record").click()
    page.reload()
    page.wait_for_selector("#call-body input")
    assert distance.input_value() == "100"
    assert page._dashboard_errors == []


def test_arc_baseline_sensitivity_exposes_independent_parameters(open_dashboard):
    value = fixture_data()
    value["calls"] = value["calls"][:3]
    value["calls"][0]["call"].update(
        curve_dir="right",
        radius_ft=40,
        delta_deg=90,
        arc_length_ft=20 * math.pi,
        distance_ft=20 * math.pi,
        chord_length_ft=40 * math.sqrt(2),
        chord_bearing="N 45°00'00\" E",
        bearing_azimuth_deg_from_north=0,
    )
    value["calls"][1]["call"].update(distance_ft=40, bearing_azimuth_deg_from_north=270)
    value["calls"][2]["call"].update(distance_ft=39, bearing_azimuth_deg_from_north=180)
    page = open_dashboard(value)
    for parameter in ("radius_ft", "sweep_radian", "start_tangent_radian"):
        row = page.locator(f'#baseline-diagnostics [data-curve-parameter="{parameter}"]')
        assert row.count() == 1
        assert "Fixed" in row.inner_text()
    assert "unsupported" in page.locator("#scenario-diagnostics").inner_text().lower()
    assert page._dashboard_errors == []


def test_structured_curve_draft_add_reorder_remove_and_recover(open_dashboard, tmp_path):
    page = open_dashboard()
    record = page.locator('[data-baseline-layer="calc-one"]').inner_html()
    page.locator("#structured-editor summary").click()
    page.get_by_role("button", name="Add circular arc", exact=True).click()
    selected_id = page.locator("#structured-call-select").input_value()
    page.locator('[data-structured-field="radius_value"]').fill(" 10. ")
    page.locator('[data-structured-field="delta_value"]').fill("18")
    page.locator('[data-structured-field="bearing_value"]').fill("  N  ")
    page.locator('[data-structured-field="notes"]').fill("  Check curve source\n  ")
    page.get_by_role("button", name="Move course up", exact=True).click()
    page.reload()
    page.locator("#structured-editor summary").click()
    page.locator("#structured-call-select").select_option(selected_id)
    assert page.locator('[data-structured-field="radius_value"]').input_value() == " 10. "
    assert page.locator('[data-structured-field="bearing_value"]').input_value() == "  N  "
    assert (
        page.locator('[data-structured-field="notes"]').input_value() == "  Check curve source\n  "
    )
    assert "shared" in page.locator("#scenario-status").inner_text().lower()
    assert page.locator('[data-baseline-layer="calc-one"]').inner_html() == record
    with page.expect_download() as download:
        page.locator("#revision-download").click()
    path = tmp_path / "draft.json"
    download.value.save_as(path)
    saved = json.loads(path.read_text())
    assert saved["schema_version"] == "1.1"
    assert saved["tracts"][0]["call_order"][-2] == selected_id
    edit = next(e for e in saved["edits"] if e["call_id"] == selected_id)
    assert edit["action"] == "add" and edit["structured_input"]["radius_value"] == " 10. "
    page.get_by_role("button", name="Remove course", exact=True).click()
    page.reload()
    assert selected_id not in page.locator("#structured-call-select").locator(
        "option"
    ).evaluate_all("nodes => nodes.map(n=>n.value)")
    assert page._dashboard_errors == []
    assert page._dashboard_remote == []


def test_selected_preset_download_keeps_its_rationale_and_evidence(open_dashboard, tmp_path):
    page = open_dashboard()
    preset = fixture_data()["scenarios"][0]
    page.locator("#scenario-select").select_option(preset["id"])
    with page.expect_download() as download:
        page.locator("#revision-download").click()
    path = tmp_path / "preset.json"
    download.value.save_as(path)
    saved = json.loads(path.read_text())
    for expected in preset["edits"]:
        retained = next(e for e in saved["edits"] if e["call_id"] == expected["call_id"])
        assert retained["rationale"] == expected["rationale"]
        assert retained["evidence_ids"] == expected["evidence_ids"]


@pytest.mark.parametrize("width", [1200, 400])
def test_structured_packed_chord_ui_download_publish_and_render_view(
    open_dashboard, tmp_path, width
):
    from mp_review.revision_view import render_revision_file
    from mp_review.revisions import import_revision, publish_revision

    original = fixture_data()
    bundle = DashboardBundle.model_validate(original)
    page = open_dashboard(original, width=width)
    page.locator("#structured-editor summary").click()
    page.get_by_role("button", name="Add circular arc", exact=True).click()
    call_id = page.locator("#structured-call-select").input_value()

    def field(name):
        return page.locator(f'[data-structured-field="{name}"]')

    for name, value in {
        "bearing_format": "quadrant_packed_dms",
        "quadrant_ns": "N",
        "quadrant_ew": "E",
        "curve_dir": "right",
        "delta_format": "packed_dms",
        "chord_bearing_format": "quadrant_packed_dms",
        "chord_quadrant_ns": "S",
        "chord_quadrant_ew": "E",
    }.items():
        field(name).select_option(value)
    for name, value in {
        "bearing_value": "45.0000",
        "radius_value": " 10.00 ",
        "delta_value": "180.0000",
        "chord_bearing_value": "45.0000",
        "chord_length_value": "20.00",
        "notes": "  Independent tangent and chord quadrants\n",
    }.items():
        field(name).fill(value)
    assert "shared" in page.locator("#scenario-status").inner_text().lower()
    with page.expect_download() as download:
        page.locator("#revision-download").click()
    path = tmp_path / "packed-chord-draft.json"
    download.value.save_as(path)
    saved = json.loads(path.read_bytes())
    raw = next(e for e in saved["edits"] if e["call_id"] == call_id)["structured_input"]
    assert raw["bearing_format"] == raw["chord_bearing_format"] == "quadrant_packed_dms"
    assert raw["quadrant_ns"] == "N" and raw["chord_quadrant_ns"] == "S"
    assert raw["radius_value"] == " 10.00 " and raw["delta_value"] == "180.0000"
    prepared = import_revision(bundle, saved)
    assert prepared.state == "parsed", prepared.errors
    arc = next(
        p for p in prepared.current_geometry[0].plot.geometry.primitives if p.call_id == call_id
    )
    assert arc.kind == "arc" and arc.sweep_deg == pytest.approx(180)
    assert arc.start_tangent_deg == pytest.approx(45)
    assert arc.length_ft == pytest.approx(10 * math.pi)
    assert (arc.end[0] - arc.start[0], arc.end[1] - arc.start[1]) == pytest.approx(
        (10 * math.sqrt(2), -10 * math.sqrt(2))
    )
    added = next(c for c in prepared.prepared_calls if c.id == call_id)
    assert added.quote is None and added.source_status == "hypothetical"
    assert added.raw_input == raw
    assert not prepared.canonical_status_changed and not prepared.exportable
    result = publish_revision(bundle, saved, tmp_path / "store")
    assert result["save_state"] == "published" and result["state"] == "parsed"
    source = tmp_path / "source-bundle.json"
    source.write_text(bundle.model_dump_json(indent=2))
    baseline_bytes = source.read_bytes()
    result = render_revision_file(source, tmp_path / "store" / saved["id"], tmp_path / "view")
    assert result["status"] == "needs_review"
    assert source.read_bytes() == baseline_bytes
    view = page.context.new_page()
    errors = []
    view.on("pageerror", lambda error: errors.append(str(error)))
    view.goto((tmp_path / "view" / "revision.html").as_uri())
    rendered_arc = view.locator('iframe[data-view="current"]').content_frame.locator(
        f'[data-plot-call="{call_id}"]'
    )
    rendered_arc.wait_for(state="visible")
    assert " A " in rendered_arc.get_attribute("d")
    assert "hypothetical" in view.locator(f'[data-revision-call="{call_id}"]').inner_text()
    assert errors == [] and page._dashboard_errors == [] and page._dashboard_remote == []
    page.locator("#structured-editor").scroll_into_view_if_needed()
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SCREENSHOTS / f"structured-packed-chord-{width}.png"), full_page=True)
    assert bundle.model_dump(mode="json") == DashboardBundle.model_validate(original).model_dump(
        mode="json"
    )


def test_late_draft_file_import_rejects_after_intervening_exact_edit(open_dashboard):
    page = open_dashboard()
    data = json.loads(page.locator("#dashboard-data").text_content())["revision_template"]
    data["label"] = "Delayed older draft"
    page.evaluate("""() => {
      const original = File.prototype.text;
      File.prototype.text = async function(...args) {
        window.slowDraftStarted = performance.now();
        await new Promise(resolve => setTimeout(resolve, 2800));
        const result = await original.apply(this, args);
        window.slowDraftFinished = performance.now();
        return result;
      };
    }""")
    page.locator("#revision-import").set_input_files(
        {
            "name": "delayed.json",
            "mimeType": "application/json",
            "buffer": json.dumps(data).encode(),
        }
    )
    page.wait_for_function("() => window.slowDraftStarted !== undefined")
    page.get_by_label("call-one: Distance in feet", exact=True).fill(" 102.00 ")
    page.get_by_label("call-one: Draft note", exact=True).fill("  Newer exact input\n")
    page.wait_for_function(
        "() => document.getElementById('revision-status').textContent.includes('changed while')",
        timeout=10000,
    )
    assert page.evaluate("slowDraftFinished - slowDraftStarted") >= 2700
    assert page.get_by_label("call-one: Distance in feet", exact=True).input_value() == " 102.00 "
    with page.expect_download() as download:
        page.locator("#revision-download").click()
    saved = json.loads(Path(download.value.path()).read_bytes())
    assert saved["label"] != "Delayed older draft"
    edit = next(e for e in saved["edits"] if e["call_id"] == "call-one")
    assert edit["raw_fields"] == {"distance_ft": " 102.00 ", "notes": "  Newer exact input\n"}
    page.reload()
    page.wait_for_selector("#call-body input")
    assert page.get_by_label("call-one: Distance in feet", exact=True).input_value() == " 102.00 "
    assert page._dashboard_errors == [] and page._dashboard_remote == []
