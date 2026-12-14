# 0001. Fail closed on inferred description roles

- Status: Accepted
- Date: 2026-10-31
- Source: PR #60 review rounds (`c6bc3de`, `24d5177`); [bug log](../bugs.md)

## Context

A deed can hold several legal descriptions: the parcel, additions, exceptions and easements. Without an explicit `TRACT`/`PARCEL` heading, the parser has to guess each description's role from wording such as EXCEPT, ALSO or an easement grant. A wrong guess can verify and export an easement or an excepted area as if it were the parcel. Because the geometry may still close, nothing downstream would catch it. Review rounds on PR #60 kept finding new ways that inferred or non-boundary land could still reach a verified export.

## Decision

If a deed has more than one description and any role was inferred rather than taken from a plain heading, nothing in that deed verifies or exports through any API. A sole description whose parcel role is not established is blocked the same way. One gate, `mp_models.roles_need_review`, enforces this everywhere, and the blocking note travels with the calls through CSV and JSON. The rule is defined in [Description roles and verified export](../ARCHITECTURE.md#description-roles-and-verified-export).

## Consequences

- When the rule was adopted, 92 multi-description corpus cases and 11 sample texts lost their verified exports, because no sample uses explicit tract headings. Geometry is still computed for review.
- Users unblock a deed by supplying plain headings or by reviewing one parcel at a time.
- Some unheaded classifications are still wrong. The deed is blocked, so the error cannot reach a verified export.
- Relaxing this rule needs a new ADR and evidence that role inference is reliable on the corpus.
