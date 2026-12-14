# 0005. Monolith `models.py` stays a hand-synced copy

- Status: Accepted (reason not recorded; see below)
- Date: 2026-11-29
- Source: PR #86, item 10 in [todos.md](../todos.md)

## Context

The original `src/metesparser/` monolith is kept for backward compatibility while the `mp-*` packages hold the real implementations. Until PR #86, several monolith modules were independent copies that had to be kept in step by hand. PR #86 turned five of them (`llm_clients.py`, `llm_cache.py`, `audit_reporter.py`, `bearing_converter.py`, `pdf_processor.py`) into thin facades. All nine functional monolith modules are now facades or subclasses.

## Decision

`src/metesparser/models.py` keeps its own Pydantic model definitions instead of re-exporting `mp_models`. `src/metesparser/package_bridge.py` copies models field for field across the boundary. See the [package-to-monolith mapping](../ARCHITECTURE.md#package-to-monolith-mapping).

The repository does not record why `models.py` was kept separate when the other duplicates were collapsed. Whoever made the decision should add the reason here. Until then, treat it as protecting the public `metesparser.models` types that existing callers construct and check against.

## Consequences

- Every new `DeedCall` or model field must be mirrored by hand in `models.py` and, where it crosses the boundary, in `package_bridge.py` (see "Adding a New DeedCall Field" in [AGENTS.md](../../AGENTS.md)).
- Cross-package import tests catch some drift, but not a field added to only one side.
- Collapsing `models.py` into a facade would remove the mirroring. It needs a new ADR that states what the separate types protect.
