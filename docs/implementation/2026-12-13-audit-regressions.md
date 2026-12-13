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

## Verification record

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
