# 0003. Skip Stage 3 LLM normalization by default

- Status: Accepted
- Date: 2026-11-29
- Source: PR #87 (benchmark), PR #84 (integrity guard), PR #86 (opt-in flag)

## Context

The provider pipeline had three LLM stages: text extraction, legal-description selection, and Stage 3 normalization of the selected text. `mp-parse` already normalizes text deterministically. Stage 3 added cost and latency, and it could reorder, drop or change measurements. #84 added `verify_normalization_integrity()` to catch those changes and fall back to Stage 2 text.

A live 87-deed benchmark on `anthropic/claude-haiku-5.5` compared the two:

| | Exact deeds | Exact courses | Cost | Wall time |
| --- | ---: | ---: | ---: | ---: |
| Stage 3 on | 82/87 | 638/648 | $0.5485 | 300 s |
| Stage 3 skipped | 83/87 | 638/648 | $0.4629 | 256 s |

## Decision

`skip_llm_normalize` defaults to `True` in `mp_ocr.extract.PDFProcessor`, the monolith `PDFProcessor`, `Pipeline` and the CLI. Callers opt back in with `skip_llm_normalize=False` or `--no-skip-llm-normalize`, and the integrity guard still applies when they do. Legal-page triage (`triage_primary_pages`) stays opt-in. See the [API reference](../API.md).

## Consequences

- Skipping Stage 3 removes a third of API calls and about 15% of cost and wall time, with no loss of accuracy on the corpus.
- Deterministic normalization in `mp-parse` now carries more of the load, so normalizer regressions matter more.
- The benchmark covers one model and the 87-deed sample corpus. A different provider or document type may need its own benchmark before relying on this default.
- Triage improved the benchmark further (85/87 exact deeds with both flags) but remains opt-in. Making it the default needs its own ADR.
