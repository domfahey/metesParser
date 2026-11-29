"""Node unit tests for plot_assets/plot.js using a lightweight DOM and SVG shim."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

PLOT_JS = Path(__file__).resolve().parents[1] / "src/mp_export/plot_assets/plot.js"


def _run_plot(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to run plot.js unit tests"
    prelude = """
const assert = require('node:assert/strict');

class FakeClassList {
  constructor() { this.classes = new Set(); }
  contains(name) { return this.classes.has(name); }
  toggle(name, force) {
    if (force === undefined) {
      if (this.classes.has(name)) { this.classes.delete(name); return false; }
      this.classes.add(name); return true;
    }
    if (force) { this.classes.add(name); return true; }
    this.classes.delete(name); return false;
  }
}

class FakeNode {
  constructor({ id = '', dataset = {}, quote = '' } = {}) {
    this.id = id;
    this.dataset = dataset;
    this.attributes = {};
    this.classList = new FakeClassList();
    this.listeners = {};
    this.textContent = '';
    this.scrollCalls = [];
    this.pointerCaptures = [];
    this.quoteEl = { textContent: quote };
    this.rect = { width: 500, height: 500 };
    this.onclick = null;
    this.onchange = null;
  }
  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null;
  }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getBoundingClientRect() { return this.rect; }
  querySelector(selector) {
    if (selector === 'blockquote') return this.quoteEl;
    return null;
  }
  scrollIntoView(options) { this.scrollCalls.push(options); }
  setPointerCapture(pointerId) { this.pointerCaptures.push(pointerId); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, event = {}) {
    let defaultPrevented = false;
    let propagationStopped = false;
    const ev = {
      type,
      target: this,
      preventDefault() { defaultPrevented = true; },
      stopPropagation() { propagationStopped = true; },
      ...event,
    };
    for (const fn of (this.listeners[type] || [])) fn(ev);
    return { defaultPrevented, propagationStopped };
  }
}

function mountPlot({ viewBox = '0 0 100 100', rect = { width: 500, height: 500 } } = {}) {
  const svg = new FakeNode({ id: 'plot' });
  svg.setAttribute('viewBox', viewBox);
  svg.rect = rect;

  const elements = {
    'plot': svg,
    'plot-scale': new FakeNode({ id: 'plot-scale' }),
    'plot-zoom-in': new FakeNode({ id: 'plot-zoom-in' }),
    'plot-zoom-out': new FakeNode({ id: 'plot-zoom-out' }),
    'plot-fit': new FakeNode({ id: 'plot-fit' }),
    'plot-reset': new FakeNode({ id: 'plot-reset' }),
    'plot-labels': new FakeNode({ id: 'plot-labels' }),
    'source-status': new FakeNode({ id: 'source-status' }),
  };

  const rows = [
    new FakeNode({ dataset: { callRow: 'call-1' }, quote: 'N 0 E 100 feet' }),
    new FakeNode({ dataset: { callRow: 'call-2' }, quote: 'S 90 E 100 feet' }),
  ];
  const plotNodes = [
    new FakeNode({ dataset: { plotCall: 'call-1' } }),
    new FakeNode({ dataset: { plotCall: 'call-2' } }),
  ];
  const sourceNodes = [
    new FakeNode({ dataset: { sourceCall: 'call-1' } }),
    new FakeNode({ dataset: { sourceCall: 'call-2' } }),
  ];
  for (const n of [...plotNodes, ...sourceNodes]) n.setAttribute('aria-pressed', 'false');

  const windowListeners = {};
  globalThis.window = {
    addEventListener(type, fn) { (windowListeners[type] ||= []).push(fn); },
    dispatch(type, event = {}) {
      for (const fn of (windowListeners[type] || [])) fn(event);
    },
  };
  globalThis.document = {
    getElementById(id) {
      assert.ok(Object.prototype.hasOwnProperty.call(elements, id), 'Missing element: ' + id);
      return elements[id];
    },
    querySelectorAll(selector) {
      if (selector === '[data-call-row]') return rows;
      if (selector === '[data-plot-call], [data-source-call]') return [...plotNodes, ...sourceNodes];
      return [];
    },
  };

  delete require.cache[require.resolve(PLOT_PATH)];
  require(PLOT_PATH);

  return {
    svg,
    elements,
    rows,
    plotNodes,
    sourceNodes,
    viewNums: () => svg.getAttribute('viewBox').split(/\\s+/).map(Number),
  };
}

function assertBoxClose(actual, expected, tol = 1e-9) {
  assert.equal(actual.length, expected.length);
  for (let i = 0; i < expected.length; i++) {
    assert.ok(
      Math.abs(actual[i] - expected[i]) <= tol,
      `Index ${i}: expected ${expected[i]}, got ${actual[i]}`
    );
  }
}
"""
    script = prelude.replace("PLOT_PATH", json.dumps(str(PLOT_JS))) + body
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_initial_scale_calculation_and_window_resize() -> None:
    _run_plot("""
const { svg, elements } = mountPlot({ viewBox: '0 0 100 100', rect: { width: 500, height: 500 } });
assert.equal(elements['plot-scale'].textContent, '20 ft = 100 screen px · local feet');

// Non-square rect uses min(rect.width/box[2], rect.height/box[3])
svg.rect = { width: 800, height: 200 };
window.dispatch('resize');
assert.equal(elements['plot-scale'].textContent, '50 ft = 100 screen px · local feet');
""")


def test_zoom_in_out_fit_and_reset_update_viewbox_and_scale() -> None:
    _run_plot("""
const { svg, elements, viewNums } = mountPlot({
  viewBox: '-10 -20 100 100',
  rect: { width: 500, height: 500 },
});

elements['plot-zoom-in'].onclick();
assertBoxClose(viewNums(), [0, -10, 80, 80]);
assert.equal(elements['plot-scale'].textContent, '20 ft = 125 screen px · local feet');

elements['plot-fit'].onclick();
assert.equal(svg.getAttribute('viewBox'), '-10 -20 100 100');
assert.equal(elements['plot-scale'].textContent, '20 ft = 100 screen px · local feet');

elements['plot-zoom-out'].onclick();
assertBoxClose(viewNums(), [-22.5, -32.5, 125, 125]);
assert.equal(elements['plot-scale'].textContent, '50 ft = 200 screen px · local feet');

elements['plot-reset'].onclick();
assert.equal(svg.getAttribute('viewBox'), '-10 -20 100 100');
assert.equal(elements['plot-scale'].textContent, '20 ft = 100 screen px · local feet');
""")


def test_plot_labels_checkbox_toggles_label_hidden_class() -> None:
    _run_plot("""
const { svg, elements } = mountPlot();
assert.equal(svg.classList.contains('label-hidden'), false);

elements['plot-labels'].onchange({ target: { checked: false } });
assert.equal(svg.classList.contains('label-hidden'), true);

elements['plot-labels'].onchange({ target: { checked: true } });
assert.equal(svg.classList.contains('label-hidden'), false);
""")


def test_call_selection_by_click_and_keyboard_updates_dom_and_scrolls() -> None:
    _run_plot("""
const { elements, rows, plotNodes, sourceNodes } = mountPlot();

// Click on plot call-2
plotNodes[1].dispatch('click');
assert.equal(rows[0].classList.contains('selected'), false);
assert.equal(rows[1].classList.contains('selected'), true);
assert.equal(plotNodes[0].getAttribute('aria-pressed'), 'false');
assert.equal(plotNodes[1].getAttribute('aria-pressed'), 'true');
assert.equal(sourceNodes[0].getAttribute('aria-pressed'), 'false');
assert.equal(sourceNodes[1].getAttribute('aria-pressed'), 'true');
assert.equal(elements['source-status'].textContent, 'Selected call-2: S 90 E 100 feet');
assert.deepEqual(rows[1].scrollCalls, [{ block: 'nearest', inline: 'nearest' }]);
assert.equal(rows[0].scrollCalls.length, 0);

// Non-activation key on source node does nothing
const tabEv = sourceNodes[0].dispatch('keydown', { key: 'Tab' });
assert.equal(tabEv.defaultPrevented, false);
assert.equal(tabEv.propagationStopped, false);
assert.equal(rows[1].classList.contains('selected'), true);

// Enter key on source node selects call-1
const enterEv = sourceNodes[0].dispatch('keydown', { key: 'Enter' });
assert.equal(enterEv.defaultPrevented, true);
assert.equal(enterEv.propagationStopped, true);
assert.equal(rows[0].classList.contains('selected'), true);
assert.equal(rows[1].classList.contains('selected'), false);
assert.equal(plotNodes[0].getAttribute('aria-pressed'), 'true');
assert.equal(plotNodes[1].getAttribute('aria-pressed'), 'false');
assert.equal(elements['source-status'].textContent, 'Selected call-1: N 0 E 100 feet');
assert.deepEqual(rows[0].scrollCalls, [{ block: 'nearest', inline: 'nearest' }]);

// Space key on plot node selects call-2
const spaceEv = plotNodes[1].dispatch('keydown', { key: ' ' });
assert.equal(spaceEv.defaultPrevented, true);
assert.equal(spaceEv.propagationStopped, true);
assert.equal(rows[1].classList.contains('selected'), true);
assert.equal(elements['source-status'].textContent, 'Selected call-2: S 90 E 100 feet');
""")


def test_svg_keyboard_navigation_pans_and_zooms() -> None:
    _run_plot("""
const { svg, viewNums } = mountPlot({ viewBox: '0 0 100 200' });

assert.equal(svg.dispatch('keydown', { key: 'ArrowLeft' }).defaultPrevented, true);
assertBoxClose(viewNums(), [-10, 0, 100, 200]);

assert.equal(svg.dispatch('keydown', { key: 'ArrowRight' }).defaultPrevented, true);
assertBoxClose(viewNums(), [0, 0, 100, 200]);

assert.equal(svg.dispatch('keydown', { key: 'ArrowUp' }).defaultPrevented, true);
assertBoxClose(viewNums(), [0, -20, 100, 200]);

assert.equal(svg.dispatch('keydown', { key: 'ArrowDown' }).defaultPrevented, true);
assertBoxClose(viewNums(), [0, 0, 100, 200]);

assert.equal(svg.dispatch('keydown', { key: '+' }).defaultPrevented, true);
assertBoxClose(viewNums(), [10, 20, 80, 160]);

assert.equal(svg.dispatch('keydown', { key: '=' }).defaultPrevented, true);
assertBoxClose(viewNums(), [18, 36, 64, 128]);

assert.equal(svg.dispatch('keydown', { key: '-' }).defaultPrevented, true);
assertBoxClose(viewNums(), [10, 20, 80, 160]);

// Unrelated key does not alter viewBox or prevent default
const other = svg.dispatch('keydown', { key: 'Escape' });
assert.equal(other.defaultPrevented, false);
assertBoxClose(viewNums(), [10, 20, 80, 160]);
""")


def test_pointer_drag_pan_and_guards() -> None:
    _run_plot("""
const { svg, viewNums } = mountPlot({ viewBox: '0 0 100 100', rect: { width: 500, height: 500 } });
const notACallTarget = { closest: () => null };
const callTarget = { closest: selector => (selector.includes('data-plot-call') ? {} : null) };

// Non-primary mouse button does NOT start a drag
svg.dispatch('pointerdown', { button: 2, clientX: 100, clientY: 100, pointerId: 1, target: notACallTarget });
svg.dispatch('pointermove', { clientX: 150, clientY: 150 });
assert.deepEqual(viewNums(), [0, 0, 100, 100]);
assert.deepEqual(svg.pointerCaptures, []);

// Clicking on [data-plot-call] does NOT start a drag
svg.dispatch('pointerdown', { button: 0, clientX: 100, clientY: 100, pointerId: 2, target: callTarget });
svg.dispatch('pointermove', { clientX: 150, clientY: 150 });
assert.deepEqual(viewNums(), [0, 0, 100, 100]);
assert.deepEqual(svg.pointerCaptures, []);

// Primary button drag on background pans viewBox (ratio = 5 px/ft: +50px => -10ft in x, -25px => +5ft in y)
svg.dispatch('pointerdown', { button: 0, clientX: 100, clientY: 100, pointerId: 3, target: notACallTarget });
assert.deepEqual(svg.pointerCaptures, [3]);
svg.dispatch('pointermove', { clientX: 150, clientY: 75 });
assert.deepEqual(viewNums(), [-10, 5, 100, 100]);

// pointerup ends drag
svg.dispatch('pointerup');
svg.dispatch('pointermove', { clientX: 250, clientY: 250 });
assert.deepEqual(viewNums(), [-10, 5, 100, 100]);

// pointercancel also ends drag
svg.dispatch('pointerdown', { button: 0, clientX: 100, clientY: 100, pointerId: 4, target: notACallTarget });
svg.dispatch('pointermove', { clientX: 125, clientY: 100 });
assert.deepEqual(viewNums(), [-15, 5, 100, 100]);
svg.dispatch('pointercancel');
svg.dispatch('pointermove', { clientX: 300, clientY: 300 });
assert.deepEqual(viewNums(), [-15, 5, 100, 100]);
""")


def test_set_view_rejects_non_finite_and_tiny_viewbox_values() -> None:
    _run_plot("""
// Tiny viewBox width/height <= 1e-9 rejected on zoom-in
const tiny = mountPlot({ viewBox: '0 0 1e-9 1e-9', rect: { width: 500, height: 500 } });
const beforeTiny = tiny.svg.getAttribute('viewBox');
tiny.elements['plot-zoom-in'].onclick();
assert.equal(tiny.svg.getAttribute('viewBox'), beforeTiny);

// Non-finite pointermove coordinates rejected without corrupting viewBox
const normal = mountPlot({ viewBox: '0 0 100 100', rect: { width: 500, height: 500 } });
normal.svg.dispatch('pointerdown', {
  button: 0,
  clientX: 50,
  clientY: 50,
  pointerId: 7,
  target: { closest: () => null },
});
normal.svg.dispatch('pointermove', { clientX: Number.NaN, clientY: 60 });
assert.equal(normal.svg.getAttribute('viewBox'), '0 0 100 100');
""")
