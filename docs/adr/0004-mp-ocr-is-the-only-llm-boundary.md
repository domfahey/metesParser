# 0004. `mp-ocr` is the only package that calls an LLM

- Status: Accepted
- Date: 2026-10-25
- Source: Claude review plugin (`09b22ce`); [AGENTS.md](../../AGENTS.md) principle 4

## Context

Reading a scanned deed needs a model, but everything after reading (parsing, bearing math, closure, export) has to be repeatable and auditable. If model calls spread across packages, a numerical result could depend on a provider response, and the audit trail would have to cover every package. The Claude plugin also reads documents natively, so it has no use for a provider client.

## Decision

Among the composable packages, only `mp-ocr` calls an LLM provider. `mp-parse`, `mp-verify`, `mp-export` and `mp-review` are deterministic and do not depend on `mp-ocr`. The plugin and chat Skill runtimes bundle six wheels and leave `mp-ocr` out. The compatibility monolith re-exports `mp-ocr` clients in `src/metesparser/llm_clients.py`, and `Pipeline` runs blind escalation through `mp-ocr`. See the [dependency graph](../ARCHITECTURE.md#dependency-graph).

## Consequences

- The same prepared calls give the same results with or without a provider, and the audit log covers one package's prompts and responses.
- The plugin's native reading is a separate source-preparation stage. Its accuracy is not established by `mp-ocr` tests.
- Two things enforce this: the workspace dependency declarations and the plugin build's fixed wheel set (`scripts/build_claude_plugin.py`). [`tests/unit/test_llm_boundary.py`](../../tests/unit/test_llm_boundary.py) asserts the boundary directly: no other package declares `mp-ocr` or an LLM SDK, none imports them, and the plugin and chat runtime wheel set excludes `mp-ocr`.
