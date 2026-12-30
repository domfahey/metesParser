# 0013. Fail closed when a straight course's bearing would come from another line

- Status: Accepted
- Date: 2026-12-29
- Source: PR #107; extends [ADR 0010](0010-fail-closed-on-neighbour-bearings-for-curve-tangents.md) to straight courses

## Context

ADR 0010 stopped a curve from taking a tie or adjoining line's bearing as its tangent and left straight courses alone. Tie and adjoiner pairs were removed from a straight course only when the call also stated a complete course of its own (a bearing with a length), so a course that gave only a compass word or no direction took the first bearing in the call, whoever it belonged to, and verified when the figure happened to close:

- "Northeasterly 100 feet to a pin, said pin being N 45° E 100 feet from a stone" was stored as N 45° E.
- "parallel with N 45° E, S 45° E 100 feet" and "at right angles to N 45° E 100 feet" were stored as N 45° E, the bearing of the line the course is laid off from.
- "along the south line of Smith which bears S 10° E, N 45° E 100 feet" was stored as S 10° E: the adjoiner wording was recognised only as "the line of ...", not with the line's side named.
- "Northeasterly formerly N 45° E 100 feet" was stored as N 45° E, although "(formerly N 45° E)" in brackets was already a record call.

Two readings were blocked without cause: "along the line of Smith bearing S 10° W 100 feet" was rejected for a missing length because the only length went with the adjoiner pair, and "N 45°30ʹ E" written with the modifier-letter prime (U+02B9) was not read as a bearing.

## Decision

A straight course never takes its azimuth from a bearing the parser classifies as a tie, adjoining line or reference line.

1. **Borrowed bearing.** When a straight course states no complete boundary course and its direction was read from a tie or adjoiner pair, the course loses it and gets the note `tie, adjoiner or reference bearing not used as course bearing: ...`, quoting that bearing (`mp_parse.curve_tangents._resolve_course_direction`). A compass word of its own is kept whole ("North Easterly" is stored as "northeasterly"), so the course is cardinal only as the deed wrote it; the side of a named line ("the southerly property line of Smith") is not the course's compass word. A bearing left over once those pairs are removed is not taken instead: as in ADR 0010 it may be another tie the parser does not recognise. The note survives a CSV round trip; a course without an azimuth does not verify.
2. **Reference lines.** A bearing straight after "parallel with/to", "perpendicular to" or "(at) right angles to/with/from" (also "... a line bearing", "... the last course which bears") is the reference line's on a straight course. It is never a boundary pair, and the length after it stays the course's. A tie after it is still a tie ("at right angles to N 45° E 100 feet to a pin S 45° E 20 feet from an oak" has no azimuth). A course that states its own bearing as well keeps that bearing; one that does not is left without an azimuth, because the wording allows two opposite directions.
3. **Adjoiner wording.** For the pair roles of a straight course only (`mp_parse.pair_roles`), "the/said [north|southerly|...] [boundary|property|division|dividing|partition|lot|right-of-way] line of X [,] [which] bears|bearing|runs" is an adjoining line, as "the line of X bears" already was. When the course's own bearing is stated before it and the call has one length, that length is the course's ("N 10° E, along the westerly line of Smith which bears N 10° E, 100 feet"), as it was read before. A call with curve wording keeps the narrower wording for its pair roles, its reference bearings (rule 2), record-call labels and unread-tangent search, so every curve reads as under ADR 0010: none that blocked is released and none that was read is blocked.
4. **Old bearings.** An unbracketed "formerly <bearing>" is a record label like "per deed", except in "now or formerly" and "now and formerly". Beside the course's own bearing or compass word it is a record call kept in notes; a call's only bearing is still its course, as for "N 45° E 100 feet (R)". "Formerly" labels a bearing, so the length after it stays the course's unless the course states its own ("N 45° E, formerly N 44° E, 100 feet" keeps 100 feet; "N 45° E 100 feet, formerly N 44° E 99 feet" keeps 100 feet and notes the rest). A call with curve wording reads "formerly" as before.
5. **The line being run.** "along|with|following|by|on|in [and with] the ... line [of X] bearing|which [line] bears|runs S 10° W 100 feet" states the course when that bearing is the call's only one apart from ties after it ("... to a pin, said pin being S 80° E 2 feet from a stone"), the call is not a curve, only course wording stands before the preposition ("to a point in the line of ...", "parallel with the line of ..." and "to its intersection with the line of ..." do not run the line), the course's own compass word does not contradict it (the whole word is compared in any spelling: "North-easterly", "South Westerly", "Northwards"; a word that cannot be compared counts as a contradiction), and a length after it is the only course length stated and is not followed by "from|of <object>". The deed gives such a course no other direction, and the same words without "bearing" were already read this way.
6. **Prime marks.** U+02B9 and U+02BA are read as minute and second marks wherever U+2032 and U+2033 are (`mp_bearing.dms`, `mp_parse.normalizer`, `mp_parse.dms_forms`).

Rules 1 and 2 only remove an azimuth or choose the course's own complete bearing over a reference line's. Rules 5 and 6 read courses that were rejected before.

## Consequences

- A tie, adjoining or reference line's bearing is no longer stored as a straight course's azimuth when the course does not state one.
- Loss: a course whose only bearing follows tie wording the deed meant as the course ("100 feet on a line being N 45° E", "100 feet to a pin located N 45° E of the last corner") now blocks until a reviewer supplies the azimuth. So does "parallel with N 45° E 100 feet" with no other direction, and "100 feet to the south line of Jones bearing N 80° E".
- Loss: "Northeasterly formerly N 45° E 100 feet" is now cardinal only, and "N 46° E formerly N 45° E 99 feet, 100 feet" is rejected for an ambiguous length, as the "per deed" forms already were.
- Gain: courses main rejected are read: "along the line of Smith bearing S 10° W 100 feet" (missing length), "N 45° E 100 feet along the south line of Smith which bears S 10° E 300 feet" and "N 45° E 100 feet, formerly N 44° E 99 feet" (both rejected as multiple courses).
- Loss: a course along a named line whose compass word contradicts the line's bearing ("Northerly along the westerly division line of Smith bearing S 10° W 100 feet") is rejected for a missing length; it was read as S 10° W.
- Rule 5 trusts that a line's bearing is given in the direction of travel, as the unlabelled form already did. A deed that gives the adjoiner's bearing the other way round is read reversed, and the figure then does not close.
- Not changed: a bare pair of bearings with one length ("N 45° E, S 45° E 100 feet") still reads the first; a tie or reference the parser does not classify ("at an angle of 90° to N 45° E", "radial to N 45° E", "parallel with and 20 feet from a line bearing N 45° E") is still read as on main; "S 10° W along the line of Smith which bears S 10° W, 100 feet" is still rejected for a missing length; the OCR normalization guard and the dashboard's browser preview do not accept U+02B9.
- No sample deed changes: calls, notes and verification results are identical for every committed `sample_deeds/*.md`.
- `ENGINE_VERSION` stays 3.0.1, which is not released yet.
- The "at right angles to due East" form is decided separately; this rule treats a due bearing after reference wording the same way.
- Alternatives rejected:
  - Take the bearing left once ties are removed: fails open on unrecognised ties (ADR 0010).
  - Compare by value as for curves: a straight course often runs on the bearing of a tie along the same line, so value matching would block courses that state their own bearing.
  - Reject the call: a rejected course hides the wording from review; a course without an azimuth blocks verification and keeps it.
