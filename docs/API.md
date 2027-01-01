# Python API Reference

Core compatibility API exposed by the `metesparser` package and its legacy modules.
For the composable package boundaries, see [Architecture](ARCHITECTURE.md#composable-package-architecture).
For the `metes-review` file/CLI workflows and their handoffs, see the [usage guide](../plugins/metesparser/references/usage.md)
and [artifact contract](../plugins/metesparser/references/artifact-handoffs.md).

## Quick Example

```python
from metesparser import CallExtractor, ClosureChecker, CSVBuilder

# Parse legal description
text = """
BEGINNING at a point;
THENCE North 100 feet;
THENCE East 100 feet;
THENCE South 100 feet;
THENCE West 100 feet to the POINT OF BEGINNING.
"""

calls = CallExtractor.extract_calls(text)
calls = CallExtractor.enrich_calls_with_azimuths(calls)

# Verify closure
result = ClosureChecker.verify_closure(calls)
print(f"Misclosure: {result.misclosure_ft:.4f} ft")
print(f"Area: {result.area_acres:.4f} acres")

# Export if verified
if result.is_fully_verified():
    CSVBuilder.export_verified_csv(calls, result, "output.csv")
```

## Core Modules

### BearingConverter

Bearing/azimuth conversions and curve calculations.

```python
from metesparser.bearing_converter import BearingConverter

# Parse quadrant bearing
parsed = BearingConverter.parse_quadrant_bearing("S 56°40' W")
# Returns: ("S", 56.666666666666664, "W"); None when the text is not a
# readable quadrant bearing (for example "S 56 40' W", with no degree mark)

# Convert to azimuth
azimuth = BearingConverter.quadrant_to_azimuth("S", 56.667, "W")
# Returns: 236.667

# Calculate deltas
dx, dy = BearingConverter.calculate_deltas(azimuth=45.0, distance_ft=100.0)
# Returns about (70.711, 70.711), unrounded

# Curve properties
props = BearingConverter.calculate_curve_properties(
    radius_ft=50.0,
    delta_deg=90.0
)
# Returns unrounded values: {"radius_ft": 50.0, "delta_deg": 90.0, "arc_length_ft": 78.5398..., ...}
```

### CallExtractor

Parse legal descriptions into structured DeedCall objects.

`extract_calls()` raises `ValueError` when a course cannot be parsed, so an
incomplete parcel cannot silently pass verification. Use `strict=False` only
when deliberately recovering partial data for manual review. The same default
and recovery option apply to `mp_parse.extract_calls()`.

```python
from metesparser.call_extractor import CallExtractor

# Extract all calls
calls = CallExtractor.extract_calls(legal_text)

# Extract single call
call = CallExtractor.extract_single_call(
    "N 45°30' E 100.50 feet along the north line",
    course=1
)

# Enrich with azimuths
enriched = CallExtractor.enrich_calls_with_azimuths(calls)
```

### ClosureChecker

The composable package API `mp_parse.extract_calls(text, strict=True)` returns
`(flat_calls, tracts)`. Unpack the calls before passing them to enrichment or
verification. The legacy `CallExtractor.extract_calls()` retains its list return
value. For independent tracts, use `mp_verify.verify_closure(calls, tracts=tracts)`;
each tract runs the same geometric guardrails as a single description.
When you pass `tract=t` to `mp_verify.verify_tract(t.calls, tract=t)`, the verifier
includes the tract's skipped courses and stated area. Extra skips are additive.
A conflicting positive area override raises `ValueError`.

The parser rejoins a wrapped distance when the wording establishes a single
measurement and the complete number is valid. For example, `N 0° E for 100.`
followed by `50 feet` means 100.50 feet. A break after the comma in `1,200`
or `300,07` preserves 1,200 feet or 300.07 feet respectively. A lot number
stays separate from the distance. Ambiguous splits require review.
Bearings can touch the distance. Both `N 45.0000° E100FT` and
`N 45.0000° E 100FT` give an azimuth of 45° and a distance of 100 feet.
A nonzero degree-sign decimal such as `N 45.3000° E` could be packed DMS or
decimal degrees, so it gets no azimuth ([ADR 0009](adr/0009-fail-closed-four-decimal-degree-bearings.md)).

Parallelism checks recognize wrapped phrases such as “the same line” and
“continuing” while preserving the original `along` wording.

Complete quadrant bearings, including hyphenated DMS, must agree
with their azimuths to within one arcsecond. The limit is inclusive on both
sides of the 0°/360° boundary. A quadrant with a nonzero degree-sign decimal
(`N 46.1631° E`) blocks verification because its notation is ambiguous. A stated
radius conflict, an unreadable chord bearing or a stated curve tangent reported as
`tangent bearing not read` blocks verification even when other measurements
locate the endpoint. So does a curve whose direction would come from a tie or
adjoining line's bearing, reported as `tie or adjoiner bearing not used as tangent`
([ADR 0010](adr/0010-fail-closed-on-neighbour-bearings-for-curve-tangents.md)). A due
direction left over from a misread quadrant ("N 45o E") is removed and reported as
`bearing not accounted for`; double entry then disagrees until a reviewer supplies the
bearing ([ADR 0011](adr/0011-remove-due-directions-left-by-a-misread-quadrant.md)). Circular-arc perimeter uses the same radius and sweep
as the plotted course. A second entry must agree on eligibility as well as
geometry and must pass its own checks.

A curve with no stated bearing blocks verification unless it is the only unplaced
course, its chord matches the gap the others leave, and both its ends meet the
adjoining courses squarely or smoothly. The result then carries the check
`curve_placed_by_closure` with the calculated chord bearing, which is never stored on
the call or exported ([ADR 0014](adr/0014-place-a-lone-curve-by-closure-when-both-ends-fit.md)).
Plots and dashboards draw that curve and label it as calculated
([ADR 0015](adr/0015-draw-a-curve-placed-by-closure-as-calculated.md)).

Boundary topology checks include straight segments and circular arcs. The audit
entry `boundary_intersections` replaces `straight_boundary_intersections` and
reports crossings, overlaps, nonadjacent contacts, and unavailable geometry.
The old straight-only checker remains available for callers requesting that scope.

Verify traverse closure and perform validation checks.

```python
from metesparser.closure_checker import ClosureChecker

# Verify closure
result = ClosureChecker.verify_closure(
    calls=calls,
    stated_area_sq_ft=10000.0,  # Optional
    closure_tolerance_ft=0.01    # Optional
)

# Check results
print(f"Misclosure: {result.misclosure_ft} ft")
print(f"Area: {result.area_sq_ft} sq ft ({result.area_acres} acres)")
print(f"Perimeter: {result.perimeter_ft} ft")
print(f"Verified: {result.is_fully_verified()}")

# Compute traverse points
points = ClosureChecker.compute_traverse(calls)

# Calculate area from points
area = ClosureChecker.calculate_area(points, calls=calls)

# Get summary
summary = ClosureChecker.get_closure_summary(result)
print(summary)
```

### CSVBuilder

The export decision order is drawn in the [verified-export gate diagram](ARCHITECTURE.md#verified-export-gate).

Export/import CSV files.

`csv_to_calls()` rejects invalid rows by default. Use `strict=False` with a
`rejected_rows` list for explicit partial recovery: each rejected row is recorded
as `(row_number, error)`, and non-strict import without that list raises instead
of dropping a course. The 22-field schema ends with `curve_type`; legacy 21-field
CSVs still import with `curve_type` unset. CSV numeric fields retain the precision used in verification,
including values requiring more than two decimal places. These rules also apply
to `mp_export`.

`export_verified_csv()` verifies the actual calls again before writing and rejects
a stale result or a `LegalDescription` containing different calls. Rewriting a
CSV also clears its old generated sidecars when replacement inputs are omitted.
In multi-tract exports, every tract reported as verified is checked against its
actual calls before any output is written; unsuccessful tracts are skipped, and
easement and exception tracts are never exported.

Verified exports and CLI extractions stage a complete set of files before
replacing a previous run. The verification summary, or the metadata file for
an unverified CLI extraction, ends with a SHA-256 inventory. Reusing the same
output name retires unchanged files from that inventory, including dropped
tracts and omitted audit reports. A modified file, a collision with an
untracked output, or an older verification summary without an inventory
stops replacement. Choose a fresh output name to keep both runs.

Only one writer can publish to a given basename at a time. If publication
fails, the exporter attempts to restore the previous files. An interrupted
or failed rollback leaves the writer lock in place. Inspect the reported
`.metes-csv-*` directory and its `previous/` backups before retrying.

The exporter also fails closed on description roles: when a deed has more than one
description and any role was inferred from wording rather than an explicit
`PARCEL ONE:` / `TRACT 2:` heading, `export_verified_csv()` raises, whatever the
supplied results claim. See
[Description roles and verified export](ARCHITECTURE.md#description-roles-and-verified-export).
Courses that extraction could not parse also block export, but only if the exporter
can see them: pass `skipped_courses` or the `audit_context` used for extraction.

```python
from metesparser.csv_builder import CSVBuilder

# Export calls to CSV
CSVBuilder.calls_to_csv(calls, "output.csv")

# Export verified CSV (only if all checks pass)
CSVBuilder.export_verified_csv(
    calls=calls,
    closure_result=result,
    output_path="output.csv",
    legal_desc=legal_description,  # Optional
    # skipped_courses=[...],       # Optional: unparsed courses block export
    # audit_context=audit_context, # Optional: supplies its skipped_courses
)

# Multi-tract: one verified CSV per eligible main/addition tract
results = ClosureChecker.verify_closure(calls, tracts=tracts)
CSVBuilder.export_verified_csv(
    calls,
    results[0],
    "output.csv",
    legal_desc=legal_description,
    tract_results=list(zip(tracts, results)),
)

# Import calls from CSV
imported_calls = CSVBuilder.csv_to_calls("input.csv")
```

### TextParser

Normalize and parse legal description text.

```python
from metesparser.text_parser import TextParser

# Normalize text
normalized = TextParser.normalize_legal_description(raw_text)

# Extract POB
pob = TextParser.extract_pob(normalized)

# Extract distance
distance, unit = TextParser.extract_distance("125.50 feet")
# Returns: (125.5, "feet")

# Split into calls
calls = TextParser.split_into_calls(normalized)
```

## Data Models

### DeedCall

```python
from metesparser.models import DeedCall

call = DeedCall(
    course=1,
    direction_text="S 56°40' W",
    bearing_quadrant="S 56°40' W",
    bearing_azimuth_deg_from_north=236.667,
    distance_ft=125.0,
    along="the division line",
    to="an iron pin found",
    monument_type="iron_pin",
    monument_status="found",
    notes=None
)

# Methods
call.is_complete_bearing()  # Returns: True
call.is_curve()             # Returns: False
```

### ClosureResult

```python
from metesparser import CallExtractor, ClosureChecker

text = """
BEGINNING at a point;
THENCE North 100 feet;
THENCE East 100 feet;
THENCE South 100 feet;
THENCE West 100 feet to the POINT OF BEGINNING.
"""
calls = CallExtractor.enrich_calls_with_azimuths(CallExtractor.extract_calls(text))
result = ClosureChecker.verify_closure(calls)

# Methods
result.is_fully_verified()     # Returns: True
result.get_closure_status()    # Returns: "EXCELLENT" for this zero-misclosure example
```

### Point

```python
from metesparser.models import Point

p1 = Point(x=0.0, y=0.0)
p2 = Point(x=100.0, y=100.0)
```

### Canonical Utilities (`mp-models`)

`mp_models` (and `mp_models.canonical` / `mp_models.base`) provides shared canonical serialization, hashing, and strict schema validation utilities:

```python
from mp_models import StrictModel, canonical_json, canonical_sha256

class ExampleInput(StrictModel):
    label: str
    distance_ft: float

payload = {"b": 2, "a": 1}
encoded = canonical_json(payload)     # '{"a":1,"b":2}' (sorted keys, compact, allow_nan=False)
digest = canonical_sha256(payload)    # Hex SHA-256 of UTF-8 canonical_json(payload)
```

- `StrictModel` (alias for `_Model`): frozen Pydantic v2 base (`extra="forbid"`, `str_strip_whitespace=True`, `validate_assignment=True`) that rejects booleans on numeric `float` fields.
- `canonical_json(value, *, ensure_ascii=False)` / `canonical_sha256(value, *, ensure_ascii=False)`: deterministic compact JSON and SHA-256 digests with `NaN`/`Inf` disallowed.

## Provider-Backed PDF Example

This example covers one `LegalDescription` returned by the provider-backed Python
pipeline. It assumes the intended boundary has been selected and source wording
has been reviewed. It does not demonstrate native Claude acquisition or
multi-tract selection.

```python
from metesparser import (
    ClosureChecker,
    CSVBuilder,
    PDFProcessor,
)

# 1. Extract and parse one boundary through the configured provider
processor = PDFProcessor()
legal_desc = processor.process_deed_pdf("deed.pdf")
calls = legal_desc.calls

# 2. Verify the returned calls, retaining a stated area when present
result = ClosureChecker.verify_closure(
    calls,
    stated_area_sq_ft=legal_desc.stated_area_sq_ft or 0.0,
)

# 3. Export with the original parsed metadata
if result.is_fully_verified():
    CSVBuilder.export_verified_csv(
        calls,
        result,
        "output.csv",
        legal_desc
    )
    print("✓ Exported verified CSV")
else:
    CSVBuilder.legal_description_to_csv(legal_desc, "output.csv")
    print(f"⚠ Misclosure: {result.misclosure_ft:.4f} ft")
    print("Review required before verification")
```

## Audit Sidecar

Generate transparency reports alongside verified CSV output.

Audited extraction records include `llm_stages`: the rendered prompt, response,
SHA-256 fingerprints, and configured provider/model for each OCR, legal-description,
and normalization exchange. JSON sidecars and HTML reports include this evidence;
the existing extraction fields remain available.

```python
from metesparser import PDFProcessor, ClosureChecker, CSVBuilder

# Extract with audit trail enabled
processor = PDFProcessor()
legal_desc, audit_context = processor.process_deed_pdf("deed.pdf", audit=True)

# Verify closure (audit context records check results)
result = ClosureChecker.verify_closure(
    legal_desc.calls,
    stated_area_sq_ft=legal_desc.stated_area_sq_ft or 0.0,
    audit_context=audit_context
)

# Export with audit sidecar (.audit.json + .audit.html alongside CSV)
if result.is_fully_verified():
    CSVBuilder.export_verified_csv(
        legal_desc.calls,
        result,
        "output.csv",
        legal_desc=legal_desc,
        audit_context=audit_context
    )
    # Creates: output_verified.csv, output_verified.metadata.txt,
    # output_verified.verification.txt,
    # output_verified.audit.json, output_verified.audit.html
```

### Pipeline & PipelineResult

High-level orchestrator chaining `mp-ocr` → `mp-parse` → `mp-verify` without writing CSV, audit, or manifest files.

With auditing enabled, each OCR stage records the configured model in
`requested_model` and the responding model in `model`. Cache replay preserves
the responding model. Older entries without that information report `unknown`.

```python
from pathlib import Path
from metesparser import Pipeline

pipe = Pipeline(
    provider="openai",                # "openai" | "gemini" | "openrouter" (default: "openai")
    cache=True,                       # File-based LLM response caching
    audit=False,                      # Collect full AuditContext provenance
    client=None,                      # Optional BaseLLMClient dependency injection
    escalation_policy="never",        # "never" | "closure_failed" | "unverified"
    escalation_provider=None,         # Optional provider override for blind escalation pass
    escalation_client=None,           # Optional BaseLLMClient for escalation pass
    escalation_dpi=300,               # High-DPI render resolution for escalation (1-600)
    strip_watermark=True,             # Strip watermark artifacts on escalated page renders
    crop_margins=True,                # Crop margins on escalated page renders
    skip_llm_normalize=True,          # Bypass Stage 3 LLM normalization by default (pass False to opt into Stage 3)
    triage_primary_pages=False,       # Opt-in: locate legal pages before primary OCR (always retains page 1 with full-PDF fallback)
)

# Simple result (single-tract ClosureResult or multi-tract list[ClosureResult],
# or (result, AuditContext) when audit=True)
result = pipe.run(Path("deed.pdf"))

# Structured immutable result with all stage metadata and escalation report
detailed = pipe.run_detailed(Path("deed.pdf"))
print(detailed.selected_provider, detailed.selected_model)
print(detailed.is_multi_tract, len(detailed.calls))
```

- **Escalation (`escalation_policy`, `escalation_provider`, `escalation_dpi`):** when triggered (`"closure_failed"` or `"unverified"`), `Pipeline` runs a blind high-DPI image re-read on located legal pages (with full-PDF fallback if truncated), compares calls against primary readings, and applies fail-closed selection. `Pipeline.last_escalation_report` exposes the thread-local `EscalationReport` from the most recent `run()`.
- **Primary-OCR flags (`skip_llm_normalize`, `triage_primary_pages`):** `skip_llm_normalize` defaults to `True`, relying on `mp-parse`'s deterministic normalizer instead of Stage 3 LLM normalization (verified at 83/87 exact deeds vs 82/87 baseline with -33% API calls and -15.6% cost on Haiku 5.5; pass `skip_llm_normalize=False` to opt back into Stage 3). `triage_primary_pages` defaults to `False` (opt-in) and locates legal-description pages before primary OCR while always retaining page 1 with structural truncation fallback to full-PDF extraction.
- **`PipelineResult`** (frozen dataclass returned by `run_detailed()`): fields `pdf_path`, `legal_description`, `closure` (`ClosureResult | tuple[ClosureResult, ...]`), `audit_context`, `escalation_report`, `provider`, `primary_model`, `prompts_dir`, and `escalation_provider`; convenience properties `selected_provider`, `selected_model`, `is_multi_tract`, `closure_results`, `calls`, `tract_results`, `raw_llm_response`, and `normalized_text`.

### AuditContext

```python
from metesparser.models import AuditContext

# AuditContext is a mutable accumulator (NOT frozen)
# It threads through the pipeline collecting:
# - LLM extraction metadata and confidence scoring
# - Per-call source excerpts and transformations
# - Verification check results and closure summary
```

### Quality Scoring

```python
from metesparser import ClosureChecker

result = ClosureChecker.verify_closure(calls)

# Overall confidence score (0.0 - 1.0)
print(f"Confidence: {result.confidence_score:.2f}")

# Per-call quality (high / medium / low). Verification does not populate
# `call.quality`; compute the rating on demand.
for call in calls:
    print(f"Course {call.course}: quality={ClosureChecker.score_call_quality(call)}")

# Enhanced closure summary with precision ratio
summary = ClosureChecker.get_closure_summary(result)
print(summary)
```

---

For more information:
- [TESTING.md](TESTING.md) - Test suite guide
- [ARCHITECTURE.md](ARCHITECTURE.md) - System design
- [CONTRIBUTING.md](CONTRIBUTING.md) - Development guidelines
