# 0006. Carry the indefinite flag in a reserved CSV note

- Status: Accepted
- Date: 2026-12-13
- Source: PR #88 (audit finding on CSV round trips)

## Context

`DeedCall.is_indefinite` marks a course with a vague direction and no precise bearing. Such a course must stay blocked from verified export. The 22-column CSV had no column for it, so a CSV round trip dropped the flag and could make a blocked course look ordinary. Column order matters to `mp_export.csv_writer.FIELDNAMES`, and legacy 21-column files without `curve_type` still have to import.

## Decision

The CSV keeps its 22 columns. On write, an indefinite course gets the reserved note `indefinite course - requires review` (`mp_models.deed_call.INDEFINITE_COURSE_NOTE`) appended to `notes`. On import, the note sets `is_indefinite` and is removed from the visible notes. See the [CSV schema](../DEVELOPER_REFERENCE.md#csv-schema).

## Consequences

- Existing CSV readers, column order and legacy files are unaffected.
- The flag depends on an exact string in a free-text field. Anyone editing a CSV by hand must not change or remove that note.
- A future schema version could add an explicit column. That change needs a new ADR, because it alters the CSV contract.
