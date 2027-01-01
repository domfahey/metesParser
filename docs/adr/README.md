# Architecture decision records

Each record explains one decision that shapes how MetesParser behaves and that someone could otherwise undo without knowing why it was made. A record gives the reason and the consequences, then links to the document that defines the rule. It does not restate that rule.

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](0001-fail-closed-description-roles.md) | Fail closed on inferred description roles | Accepted |
| [0002](0002-ground-truth-records-printed-values.md) | Sample ground truths record what the deed prints | Accepted |
| [0003](0003-skip-llm-normalization-by-default.md) | Skip Stage 3 LLM normalization by default | Accepted |
| [0004](0004-mp-ocr-is-the-only-llm-boundary.md) | `mp-ocr` is the only package that calls an LLM | Accepted |
| [0005](0005-monolith-models-stay-hand-synced.md) | Monolith `models.py` stays a hand-synced copy | Accepted |
| [0006](0006-indefinite-flag-as-reserved-csv-note.md) | Carry the indefinite flag in a reserved CSV note | Accepted |
| [0007](0007-agpl-license.md) | License under AGPL-3.0-only with commercial licenses | Accepted |
| [0008](0008-fail-closed-two-decimal-degree-bearings.md) | Fail closed on two-decimal degree bearings | Accepted; extended by 0009 |
| [0009](0009-fail-closed-four-decimal-degree-bearings.md) | Fail closed on four-or-more-decimal degree bearings | Accepted; extended by 0010 |
| [0010](0010-fail-closed-on-neighbour-bearings-for-curve-tangents.md) | Fail closed when a curve's tangent would come from a tie or adjoining line | Accepted |
| [0011](0011-remove-due-directions-left-by-a-misread-quadrant.md) | Remove a due direction left by a misread quadrant | Accepted |
| [0012](0012-read-figures-of-a-worded-length-only-when-the-words-agree.md) | Read the figures of a worded length only when the words agree | Accepted; extended by 0013 |
| [0013](0013-read-a-length-stated-only-in-words.md) | Read a length stated only in words when it is exactly one number | Accepted |
| [0014](0014-place-a-lone-curve-by-closure-when-both-ends-fit.md) | Place a lone curve with no stated bearing by closure when both ends fit | Accepted; extended by 0015 |
| [0015](0015-draw-a-curve-placed-by-closure-as-calculated.md) | Draw a curve placed by closure, marked as calculated | Accepted |
| [0016](0016-read-a-bearing-stated-in-words.md) | Read a bearing stated in words when it is exactly one bearing | Accepted |

## When to write one

Write an ADR in the same pull request when a change:

- changes a default that affects extraction, verification or export results;
- changes a data contract (CSV columns, schemas, ground-truth conventions, artifact formats);
- loosens or tightens the verified-export gate or the status separation rules in [AGENTS.md](../../AGENTS.md);
- moves a responsibility between packages, or changes which packages call an LLM.

Routine fixes, refactors and test changes do not need one.

## Format

Name the file `NNNN-short-title.md` with the next number. Keep it to one screen:

```markdown
# NNNN. Title stated as the decision

- Status: Proposed | Accepted | Superseded by [NNNN](NNNN-title.md)
- Date: YYYY-MM-DD
- Source: PR or commit that made the decision

## Context
What problem or evidence forced a choice.

## Decision
What was chosen, in a few sentences, with a link to the document that defines the rule.

## Consequences
What this costs and what it protects, including known losses and how to revisit it.
```

Do not edit an accepted record to change the decision. Write a new record and mark the old one superseded.
