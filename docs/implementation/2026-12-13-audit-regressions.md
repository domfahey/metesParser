# Deed parser bug audit, December 13, 2026

The same 16 offline checks failed against an isolated copy of `b90b673` and
passed on the corrected working tree. Each row links to regression tests in
the repository. The browser fixture was a separate test and documentation issue.

| Finding | Checked behavior | Regression tests |
| --- | --- | --- |
| 01 | Inline and wrapped 100½-foot sides both give 10,100.25 sq ft. An unreadable sign cannot turn into a positive distance. | [Review and export](../../packages/mp-review/tests/test_review.py) · [Lengths](../../packages/mp-parse/tests/test_length_number_fractions.py) |
| 02 | A radial curve that conflicts with its direction remains blocked through text, JSON and the 22-column CSV. | [Round trips](../../tests/unit/test_verified_geometry_regressions.py) · [CSV flags](../../packages/mp-export/tests/test_csv_writer.py) |
| 03 | Conflicting radii and unreadable chord or radial bearings require review. Omitted optional evidence remains distinct. | [Curve evidence](../../packages/mp-verify/tests/test_verification_evidence.py) |
| 04 | A 100-foot quarter circle followed by two 100-foot lines gives 357.0796 ft in both GeoJSON metadata and the course sum. A contradictory 10-foot arc is ineligible. | [GeoJSON](../../tests/unit/test_verified_geometry_regressions.py) |
| 05 | Structured quadrants and numeric azimuths must agree across the north wrap within one arcsecond. | [Bearing agreement](../../packages/mp-verify/tests/test_verification_evidence.py) |
| 06 | Reruns retire owned files, preserve unrelated and edited files, serialize overlapping writers, and retain backups if rollback fails. | [Publication](../../packages/mp-export/tests/test_verified_publication.py) · [CLI reruns](../../tests/unit/test_csv_republication.py) |
| 07 | Direct and multi-tract checks include the tract's stated area and skipped courses. | [Tract metadata](../../packages/mp-verify/tests/test_verification_evidence.py) |
| 08 | An ineligible independent reading cannot confirm the primary reading. | [Double entry](../../packages/mp-verify/tests/test_verification_evidence.py) |
| 09 | An offset from the beginning point does not suppress recovery of omitted pages. | [Triage](../../packages/mp-ocr/tests/test_skip_norm_and_triage.py) · [Pipeline](../../tests/unit/test_ocr_audit_regressions.py) |
| 10 | Each OCR stage retains the responding model through fallback and cache replay. | [Mock providers](../../packages/mp-ocr/tests/test_clients.py) |
| 11 | Cardinal-only scoring detected all 273 direction reversals tried across 29 reference deeds. | [Direction scoring](../../tests/unit/test_eval_model_vs_gt.py) |
| 12 | Normalization preserves original clause wording and local source excerpts across repeated tracts. | [Source wording](../../packages/mp-parse/tests/test_calls_advanced_behaviors.py) |
| 13 | Changes to the PDF, expected calls, scoring version or OCR settings invalidate cached evaluations. | [Checkpoints](../../tests/unit/test_eval_model_vs_gt.py) |
| 14 | Strict parsing failures and skipped courses prevent an exact score even when the remaining calls match. | [Incomplete extraction](../../tests/unit/test_eval_model_vs_gt.py) |
| 15 | A direction reversal in optional OCR normalization retains the preceding text. | [Normalization integrity](../../packages/mp-ocr/tests/test_normalization_integrity.py) |
| 16 | A batch keeps eligible tract CSVs and counts the PDF as unverified if a required boundary fails. | [Batch status](../../tests/unit/test_cli_export_and_batch.py) |
| Browser | Editing a boundary containing a circular arc updates the advisory preview without changing canonical findings. Incomplete geometry remains unresolved. | [Dashboard](../../tests/browser/test_dashboard_plot_ui.py) |

## PR #88 review

The review identified nine more issues on `3b9ebec`. The 19 functional
checks had 12 failures and 7 passing controls before the fixes. All 19
passed afterward. The whitespace regression has a separate scaling test.

| Finding | Corrected behavior | Regression tests |
| --- | --- | --- |
| Wrapped decimals | Four sides written as `for 100.` followed by `50 feet` give 10,100.25 sq ft through verified CSV import. Unresolved splits block export. | [Lengths](../../packages/mp-parse/tests/test_length_number_fractions.py) · [Review](../../packages/mp-review/tests/test_review.py) |
| Whitespace | The parser scans an uninterrupted run of spaces once when looking for a line break. | [Scaling](../../packages/mp-parse/tests/test_normalizer.py) |
| Continuing lines | A 90° turn on “the same line” fails parallelism even when a line break splits the phrase or the word “continuing”. The original wording survives. | [Source and verification](../../tests/unit/test_verified_geometry_regressions.py) |
| Bearing spellings | A structured south bearing paired with azimuth 0° blocks verification across packed, hyphenated, symbolic and word forms. | [Quadrant agreement](../../packages/mp-verify/tests/test_verification_evidence.py) |
| Bearing tolerance | A difference of exactly one arcsecond passes east and west of north. A difference of 1.0001 arcseconds fails. | [North wrap](../../packages/mp-verify/tests/test_verification_evidence.py) |
| Page triage | A subset ending at “the beginning of a curve” or “the point of beginning of the next course” triggers a full-document retry, recovering the fourth course in the mocked PDF. A return to “the point of beginning of Parcel 1” still counts. | [Pipeline](../../tests/unit/test_ocr_audit_regressions.py) · [Triage](../../packages/mp-ocr/tests/test_skip_norm_and_triage.py) |
| OCR normalization | Reversing abbreviated or line-wrapped directions causes the processor to retain the earlier text. | [Direction checks](../../packages/mp-ocr/tests/test_normalization_integrity.py) |
| Batch summaries | A summary cannot overwrite an input PDF or take a reserved output name through a case alias. | [Batch paths](../../tests/unit/test_csv_republication.py) |
| Interrupted publication | An interrupt after a rename leaves no extra verified tract after rollback. Interrupting rollback itself preserves backups and blocks another writer. | [Recovery](../../packages/mp-export/tests/test_verified_publication.py) |

The [evaluation checkpoint tests](../../tests/unit/test_eval_model_vs_gt.py)
cover invalidation of scores from versions 3, 4 and 5. Version 6 reruns
evaluation with the updated parsing and OCR rules.

### Follow-up to `783fac9`

The 17 added or extended regression tests produced 135 cases. With the same
tests on `783fac9`, 42 failed and 93 passed. All 135 passed after the fixes.

| Finding | Checked behavior | Regression tests |
| --- | --- | --- |
| Intermediate endpoints | A pin at the beginning point of a curve or the beginning corner of Lot 2 triggers a full-PDF retry and recovers the fourth course. | [Page triage](../../tests/unit/test_ocr_audit_regressions.py) |
| Packed bearings | `N 45.3000° E100FT` preserves the 45.5° azimuth and 100-foot distance. A sign labeled `A100` supplies no distance. | [Attached distances](../../packages/mp-parse/tests/test_length_number_fractions.py) |
| Wrapped commas | Verified CSV re-import gives 1,440,000 sq ft for a square with sides written as `1,` then `200 feet`, and 90,042.0049 sq ft for `300,` then `07 feet`. Ambiguous measurements block export. | [Normalization](../../packages/mp-parse/tests/test_normalizer.py) · [Review](../../packages/mp-review/tests/test_review.py) |
| OCR direction | A rewrite from `SW curving` to `NE curving` cannot clear a conflict with a northeast chord. The audit retains the rejected response. | [Direction checks](../../packages/mp-ocr/tests/test_normalization_integrity.py) · [Pipeline](../../tests/unit/test_ocr_audit_regressions.py) |
| Batch output names | Preflight rejects a summary targeting `deed_VERIFIED.audit.json` for `deed_VERIFIED.pdf`, including case aliases. | [Reservations](../../packages/mp-export/tests/test_verified_publication.py) · [Batch CLI](../../tests/unit/test_csv_republication.py) |

`make pre-commit` and `make ci` passed. The root suite passed 9,436 tests
at 98.92% coverage and the package suite passed 9,006 at 98.96%. All seven
packages exceeded 95%. The 20 plugin tests, five corpus cases, 50 local
Chromium tests and the self-check on 87 deeds and 648 courses passed.
An extracted plugin outside the checkout verified all six engine wheels and
reproduced the wrapped and packed examples, blocked an ambiguous split and
detected the audit name collision. OCR was mocked. Live Mapbox and native
Claude/Cowork acceptance were outside the run.

### Review verification at `783fac9`

The same 247 cases from the 35 new or modified test functions ran against
isolated copies of the engine. On `3b9ebec`, 148 failed and 99 passed.
On `3c9853b`, 19 still failed on references to the start of another course
or curve and on reuse of a version 4 score. All 247 passed after the
follow-up. In a mocked evaluation, version 5 recovered the missing course
and reused the corrected result on the next run.

`make pre-commit` and `make ci` passed with Python 3.12 and four pytest
workers. The root suite passed 9,422 tests at 98.92% coverage. The package
suite passed 8,962 tests at 98.90%, with every package above 95%. The
20 plugin tests, five corpus cases and 34 cross-package import tests passed.
All 16 original audit checks still passed. The reference self-check matched
87 deeds and 648 courses. All 1,296 source excerpts matched the supplied
texts and all 224 CSV round trips preserved geometry eligibility.

The separate Chromium runs passed 50 local cases, including the pinned
Mapbox SDK. The extracted plugin loaded all six engine wheels from its
locked runtime. It reproduced the correct area for the wrapped square
and blocked both the contradictory quadrant and the continuing-line turn.
These checks used mocked OCR. Live Mapbox and native Claude/Cowork
acceptance were outside the run.

## Verification record for the initial fixes at `3b9ebec`

The local runs used the synced uv environment with offline dependency resolution
and four pytest workers for coverage. The browser checks ran with Chromium.

| Check | Result |
| --- | --- |
| `make lockfile-check quality type` | Passed, including mypy on 189 files |
| `make test-cov` | 9,403 passed, 24 browser cases deferred, 98.92% coverage |
| `make test-packages-cov` | 8,800 passed, 27 browser cases deferred, 98.89% aggregate coverage and all seven packages above 95% |
| `make test-plugin review-corpus` | 20 plugin tests and 5 corpus cases passed |
| `uv run --no-sync pytest tests/unit/test_cross_package_imports.py -v --no-cov` | 34 passed, also included in the root suite |
| `uv run --no-sync python scripts/eval_model_vs_gt.py --self-check` | 87 of 87 reference deeds and 648 of 648 courses matched |
| Chromium with `METESPARSER_BROWSER_TESTS=1` and `METESPARSER_MAPBOX_BROWSER_TESTS=1` | 49 offline cases passed across the dashboard, plot, revision and map viewers |
| `make test-mapbox-browser` | 24 passed, including the pinned SDK in local test mode and 23 cases also in the offline run |

Across 173 legal and normalized text samples from 87 fixtures, all 1,296
audited excerpts occurred in their source. A raw CSV round trip preserved
the indefinite flags and geometry eligibility of all 224 call groups.

The only deferred browser case left unrun was live Mapbox acceptance. OCR
providers were mocked. Native Claude/Cowork acceptance and source accuracy
remain separate from these software checks.
