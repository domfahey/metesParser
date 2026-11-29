"""Node unit tests for structured_editor.js using a lightweight DOM shim and RevisionDraftStore."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

REVISIONS_JS = Path(__file__).resolve().parents[1] / "src/mp_export/dashboard_assets/revisions.js"
EDITOR_JS = (
    Path(__file__).resolve().parents[1] / "src/mp_export/dashboard_assets/structured_editor.js"
)


def _run_editor(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to run structured_editor.js unit tests"
    prelude = """
const assert = require('node:assert/strict');

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.className = '';
    this.id = '';
    this.type = '';
    this.listeners = {};
    this._textContent = '';
    this._value = '';
    this._hasValue = false;
  }
  get textContent() { return this._textContent; }
  set textContent(v) { this._textContent = v === undefined || v === null ? '' : String(v); }
  get value() {
    if (this.tagName === 'SELECT') {
      if (this._hasValue && this.children.some(c => c.value === this._value)) {
        return this._value;
      }
      return this.children.length ? this.children[0].value : '';
    }
    return this._value;
  }
  set value(v) {
    const str = v === undefined || v === null ? '' : String(v);
    if (this.tagName === 'SELECT') {
      if (this.children.some(c => c.value === str)) {
        this._value = str;
        this._hasValue = true;
      } else {
        this._value = '';
        this._hasValue = false;
      }
    } else {
      this._value = str;
    }
  }
  setAttribute(name, val) { this.attributes[name] = String(val); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  append(...nodes) {
    for (const item of nodes) {
      if (item !== null && item !== undefined) this.children.push(item);
    }
  }
  replaceChildren(...nodes) {
    this.children = [];
    if (this.tagName === 'SELECT') {
      this._value = '';
      this._hasValue = false;
    }
    this.append(...nodes);
  }
  addEventListener(type, fn) {
    (this.listeners[type] ||= []).push(fn);
  }
  dispatch(type, event = {}) {
    const ev = { type, target: this, preventDefault() {}, stopPropagation() {}, ...event };
    for (const fn of (this.listeners[type] || [])) fn(ev);
  }
  findAll(predicate) {
    const out = [];
    const walk = node => {
      if (!(node instanceof FakeElement)) return;
      if (predicate(node)) out.push(node);
      for (const child of node.children) walk(child);
    };
    walk(this);
    return out;
  }
  findOne(predicate) {
    const found = this.findAll(predicate);
    assert.ok(found.length > 0, 'Expected matching element in DOM');
    return found[0];
  }
  field(key) {
    return this.findOne(n => n.dataset && n.dataset.structuredField === key);
  }
  button(label) {
    return this.findOne(n => n.tagName === 'BUTTON' && n.textContent === label);
  }
}

globalThis.document = {
  createElement(tag) { return new FakeElement(tag); },
};

const { RevisionDraftStore } = require(REVISIONS_PATH);
require(EDITOR_PATH);

function makeFixture() {
  const memory = new Map();
  const storage = {
    getItem: k => memory.get(k) ?? null,
    setItem: (k, v) => memory.set(k, v),
  };
  const template = {
    schema_version: '1.0',
    id: 'revision-0',
    generation: 0,
    parent_revision_id: null,
    baseline: { id: 'baseline-1', bundle_sha256: 'a'.repeat(64) },
    kind: 'scenario',
    label: 'Working draft',
    rationale: '',
    tracts: [
      {
        id: 'parcel-1',
        occurrence_id: 'occ-1',
        document_ids: ['doc-1'],
        label: 'Main parcel',
        call_order: ['call-1', 'call-2', 'call-3'],
        action: 'retain',
      },
    ],
    edits: [],
  };
  const bundle = {
    documents: [{ id: 'doc-1', label: 'Deed Book 100 Page 1' }],
    occurrences: [{ id: 'occ-1', parcel_id: 'parcel-1' }],
    pages: [{ id: 'page-1', document_id: 'doc-1' }],
    calls: [
      {
        id: 'call-1',
        occurrence_id: 'occ-1',
        page_id: 'page-1',
        call: {
          course: 1,
          direction_text: 'N 0 00 E 100 ft',
          bearing_azimuth_deg_from_north: 0,
          distance_ft: 100,
          along: 'East line of Oak Street',
          to: 'an iron pin',
          notes: 'original note',
          non_tangent: false,
          is_exception: false,
          is_meander: false,
          is_indefinite: false,
          is_tie_in: false,
        },
      },
      {
        id: 'call-2',
        occurrence_id: 'occ-1',
        page_id: 'page-1',
        call: {
          course: 2,
          direction_text: 'Curving right',
          bearing_azimuth_deg_from_north: 0,
          distance_ft: 157.08,
          curve_dir: 'right',
          radius_ft: 100,
          delta_deg: 90,
          arc_length_ft: 157.08,
          chord_length_ft: 141.42,
          chord_bearing: "N 45°00' E",
          radial_bearing: '90.0',
          curve_type: 'simple',
          is_tie_in: true,
        },
      },
      {
        id: 'call-3',
        occurrence_id: 'occ-1',
        page_id: 'page-1',
        call: {
          course: 3,
          direction_text: 'Curving left',
          bearing_azimuth_deg_from_north: 90,
          distance_ft: 50,
          curve_dir: 'left',
          radius_ft: 80,
          delta_deg: 35.81,
          chord_bearing: '107.905',
          radial_bearing: "S 00°00' E",
        },
      },
    ],
  };
  const store = new RevisionDraftStore(template, storage);
  const container = new FakeElement('div');
  const statusCalls = [];
  let changeCalls = 0;
  let currentCalc = { occurrence_id: 'occ-1' };
  const editor = globalThis.MetesStructuredEditor.mount({
    container,
    store,
    bundle,
    getCalculation: () => currentCalc,
    onChange: () => { changeCalls += 1; },
    onStatus: msg => { statusCalls.push(msg); },
  });
  return {
    container,
    store,
    bundle,
    editor,
    statusCalls,
    getChangeCalls: () => changeCalls,
    setCalc: c => { currentCalc = c; },
  };
}
"""
    script = (
        prelude.replace("REVISIONS_PATH", json.dumps(str(REVISIONS_JS))).replace(
            "EDITOR_PATH", json.dumps(str(EDITOR_JS))
        )
        + body
    )
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_seed_straight_line_and_circular_arc_with_bearing_formats() -> None:
    _run_editor("""
const { container, editor } = makeFixture();
editor.refresh();

const selector = container.findOne(n => n.id === 'structured-call-select');
assert.equal(selector.value, 'call-1');
assert.equal(container.field('geometry_type').value, 'line');
assert.equal(container.field('role').value, 'boundary');
assert.equal(container.field('orientation').value, 'supplied');
assert.equal(container.field('bearing_format').value, 'decimal_azimuth');
assert.equal(container.field('bearing_value').value, '0');
assert.equal(container.field('distance_unit').value, 'feet');
assert.equal(container.field('distance_value').value, '100');
assert.equal(container.field('along').value, 'East line of Oak Street');
assert.equal(container.field('to').value, 'an iron pin');
assert.equal(container.field('notes').value, 'original note');
assert.equal(container.field('non_tangent').value, 'false');

// Switch to call-2 (tie-in circular arc with quadrant chord_bearing and decimal radial_bearing)
selector.value = 'call-2';
selector.dispatch('change');
assert.equal(container.field('geometry_type').value, 'circular_arc');
assert.equal(container.field('role').value, 'tie_in');
assert.equal(container.field('curve_dir').value, 'right');
assert.equal(container.field('radius_value').value, '100');
assert.equal(container.field('delta_format').value, 'decimal_degrees');
assert.equal(container.field('delta_value').value, '90');
assert.equal(container.field('arc_length_value').value, '157.08');
assert.equal(container.field('chord_length_value').value, '141.42');
assert.equal(container.field('chord_bearing_format').value, 'quadrant_dms');
assert.equal(container.field('chord_bearing_value').value, "N 45°00' E");
assert.equal(container.field('radial_bearing_format').value, 'decimal_azimuth');
assert.equal(container.field('radial_bearing_value').value, '90.0');

// Switch to call-3 (decimal chord_bearing and quadrant radial_bearing)
selector.value = 'call-3';
selector.dispatch('change');
assert.equal(container.field('chord_bearing_format').value, 'decimal_azimuth');
assert.equal(container.field('chord_bearing_value').value, '107.905');
assert.equal(container.field('radial_bearing_format').value, 'quadrant_dms');
assert.equal(container.field('radial_bearing_value').value, "S 00°00' E");
""")


def test_seed_merges_prior_raw_field_patches_for_quadrant_and_decimal_bearings() -> None:
    _run_editor("""
const { container, store, editor } = makeFixture();
const id1 = {
  call_id: 'call-1',
  occurrence_id: 'occ-1',
  tract_id: 'parcel-1',
  document_id: 'doc-1',
  page_id: 'page-1',
};
store.setField(id1, 'distance_ft', ' 105.25 ');
store.setField(id1, 'bearing_azimuth_deg_from_north', "  S 12°30' W  ");
store.setField(id1, 'notes', '  patched note  ');

editor.refresh();
assert.equal(container.field('distance_value').value, ' 105.25 ');
assert.equal(container.field('bearing_value').value, "  S 12°30' W  ");
assert.equal(container.field('bearing_format').value, 'quadrant_dms');
assert.equal(container.field('notes').value, '  patched note  ');

// Decimal bearing patch switches format to decimal_azimuth
store.setField(id1, 'bearing_azimuth_deg_from_north', ' 215.5 ');
editor.refresh();
assert.equal(container.field('bearing_value').value, ' 215.5 ');
assert.equal(container.field('bearing_format').value, 'decimal_azimuth');

// Unrecognized choice value is retained with a synthetic option
const id3 = { ...id1, call_id: 'call-3' };
store.setStructured(id3, {
  geometry_type: 'line',
  role: 'custom_retained_role',
  orientation: 'supplied',
  bearing_format: 'decimal_azimuth',
  distance_unit: 'feet',
});
const selector = container.findOne(n => n.id === 'structured-call-select');
selector.value = 'call-3';
editor.refresh();
assert.equal(container.field('role').value, 'custom_retained_role');
""")


def test_editing_field_saves_exact_raw_values_and_handles_invalid_save() -> None:
    _run_editor("""
const { container, store, editor, statusCalls, getChangeCalls } = makeFixture();
editor.refresh();

const distInput = container.field('distance_value');
distInput.value = ' 200.50 ';
distInput.dispatch('input');

assert.equal(getChangeCalls(), 1);
assert.equal(statusCalls.length, 1);
assert.equal(statusCalls[0], undefined);

const edit = store.snapshot().edits.find(e => e.call_id === 'call-1');
assert.ok(edit);
assert.equal(edit.action, 'update');
assert.equal(edit.structured_input.distance_value, ' 200.50 ');
assert.deepEqual(edit.raw_fields, {});

// Sequential edit builds on updated selectedRaw rather than losing the first edit
const notesInput = container.field('notes');
notesInput.value = '  amended note  ';
notesInput.dispatch('input');
const updated = store.snapshot().edits.find(e => e.call_id === 'call-1');
assert.equal(updated.structured_input.distance_value, ' 200.50 ');
assert.equal(updated.structured_input.notes, '  amended note  ');
assert.equal(getChangeCalls(), 2);

// Failure in store.setStructured reports 'Draft field was not saved: ...' without crashing
const origSetStructured = store.setStructured.bind(store);
store.setStructured = () => { throw Error('Simulated validation failure'); };
distInput.value = 'bad';
distInput.dispatch('input');

assert.equal(getChangeCalls(), 2);
assert.equal(statusCalls.at(-1), 'Draft field was not saved: Simulated validation failure');
store.setStructured = origSetStructured;
assert.equal(store.snapshot().edits.find(e => e.call_id === 'call-1').structured_input.distance_value, ' 200.50 ');
""")


def test_interior_angle_guard_refuses_structured_replacement_with_exact_message() -> None:
    _run_editor("""
const { container, store, editor } = makeFixture();
const id1 = {
  call_id: 'call-1',
  occurrence_id: 'occ-1',
  tract_id: 'parcel-1',
  document_id: 'doc-1',
  page_id: 'page-1',
};
store.setField(id1, 'interior_angle_deg', '90.0');
const before = JSON.stringify(store.snapshot());

editor.refresh();

const status = container.findOne(n => n.id === 'structured-call-status');
assert.equal(
  status.textContent,
  'This draft retains an exact relative angle input. Continue editing its existing fields in the workbench, or download it before an explicit Reset to record. Structured replacement would discard that constraint, so it is unavailable for this course.'
);
const form = container.findOne(n => n.className === 'controls structured-fields');
assert.equal(form.children.length, 0);
assert.equal(JSON.stringify(store.snapshot()), before);
assert.equal(store.snapshot().edits[0].raw_fields.interior_angle_deg, '90.0');
""")


def test_toolbar_add_move_and_remove_actions() -> None:
    _run_editor("""
const { container, store, editor, statusCalls, getChangeCalls } = makeFixture();
editor.refresh();

// Add line
container.button('Add line').dispatch('click');
let snap = store.snapshot();
assert.equal(snap.tracts[0].call_order.length, 4);
const lineId = snap.tracts[0].call_order[3];
assert.ok(lineId.startsWith('call-'));
let lineEdit = snap.edits.find(e => e.call_id === lineId);
assert.equal(lineEdit.action, 'add');
assert.equal(lineEdit.structured_input.geometry_type, 'line');
assert.equal(lineEdit.structured_input.role, 'boundary');
assert.equal(lineEdit.structured_input.delta_format, undefined);
const selector = container.findOne(n => n.id === 'structured-call-select');
assert.equal(selector.value, lineId);
const status = container.findOne(n => n.id === 'structured-call-status');
assert.match(status.textContent, /Hypothetical addition; no source quote attributed/);

// Edit hypothetical addition works without bundle.calls item
container.field('distance_value').value = '42.5';
container.field('distance_value').dispatch('input');
assert.equal(store.snapshot().edits.find(e => e.call_id === lineId).structured_input.distance_value, '42.5');

// Add circular arc sets delta_format='decimal_degrees'
container.button('Add circular arc').dispatch('click');
snap = store.snapshot();
const arcId = snap.tracts[0].call_order[4];
const arcEdit = snap.edits.find(e => e.call_id === arcId);
assert.equal(arcEdit.structured_input.geometry_type, 'circular_arc');
assert.equal(arcEdit.structured_input.role, 'boundary');
assert.equal(arcEdit.structured_input.delta_format, 'decimal_degrees');

// Add annotation sets role='reference'
container.button('Add annotation').dispatch('click');
snap = store.snapshot();
const annId = snap.tracts[0].call_order[5];
const annEdit = snap.edits.find(e => e.call_id === annId);
assert.equal(annEdit.structured_input.geometry_type, 'annotation');
assert.equal(annEdit.structured_input.role, 'reference');

// Move course up and down
selector.value = 'call-2';
selector.dispatch('change');
container.button('Move course up').dispatch('click');
assert.deepEqual(store.snapshot().tracts[0].call_order.slice(0, 3), ['call-2', 'call-1', 'call-3']);
assert.equal(selector.value, 'call-2');

container.button('Move course down').dispatch('click');
assert.deepEqual(store.snapshot().tracts[0].call_order.slice(0, 3), ['call-1', 'call-2', 'call-3']);

// Remove course updates removed list text and preserves original inventory note
container.button('Remove course').dispatch('click');
snap = store.snapshot();
assert.ok(!snap.tracts[0].call_order.includes('call-2'));
const removedNote = container.findOne(n => n.className === 'muted');
assert.equal(
  removedNote.textContent,
  'Explicitly removed: call-2. Reset to record restores original inventory.'
);
assert.ok(getChangeCalls() > 0);

// Removing remaining courses triggers empty retained course message
for (const remainingId of [...snap.tracts[0].call_order]) {
  selector.value = remainingId;
  selector.dispatch('change');
  container.button('Remove course').dispatch('click');
}
assert.equal(store.snapshot().tracts[0].call_order.length, 0);
assert.equal(status.textContent, 'No retained course. Add a course or reset this occurrence.');

// Clicking Remove course when nothing is selected reports Draft unchanged
container.button('Remove course').dispatch('click');
assert.match(statusCalls.at(-1), /^Draft unchanged: /);
""")


def test_refresh_without_occurrence_or_missing_tract_shows_prompt() -> None:
    _run_editor("""
const { container, editor, setCalc, statusCalls } = makeFixture();
const status = container.findOne(n => n.id === 'structured-call-status');
const form = container.findOne(n => n.className === 'controls structured-fields');

setCalc(null);
editor.refresh();
assert.equal(status.textContent, 'Select an occurrence first.');
assert.equal(form.children.length, 0);

// Add line while no occurrence selected reports Draft unchanged error
container.button('Add line').dispatch('click');
assert.equal(statusCalls.at(-1), 'Draft unchanged: Select an occurrence and document.');

setCalc({ occurrence_id: 'unknown-occurrence' });
editor.refresh();
assert.equal(status.textContent, 'Select an occurrence first.');
assert.equal(form.children.length, 0);
""")
