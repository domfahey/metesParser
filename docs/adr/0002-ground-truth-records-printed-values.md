# 0002. Sample ground truths record what the deed prints

- Status: Accepted
- Date: 2026-11-25
- Source: PR #78; guarded by `tests/unit/test_ground_truth_consistency.py`

## Context

Some recorded deeds misprint a course, for example a distance or bearing that only closes when corrected. Until November 2026, 19 ground-truth files stored the corrected value in `expected_calls`, with the printed value in `printed_*` side fields. Parsers and OCR return what the deed prints, so every consumer had to know about the side fields. The corrected records also reported passing closures for deeds that do not close as printed.

## Decision

`expected_calls` record the value the deed prints. Misprint and corrective-deed context goes in the course `notes`. `printed_*` override fields are not allowed. Each course's bearing, distance and labelled curve dimensions must appear in that course's text in `expected_legal_description`, and the stored closure must match the courses as printed. See [Sample ground-truth checks](../TESTING.md#sample-ground-truth-checks).

## Consequences

- Eight misprinted deeds now record their as-printed misclosure and `closure_passed: false`.
- Model evaluation (`scripts/eval_model_vs_gt.py`) and parser tests compare against the printed text directly.
- A transcription fix rests on the source image, as with the high-DPI crops in #80 and #81, not on whether the parcel closes.
- The intended value of a misprinted course is documentation only. No structured field holds it.
