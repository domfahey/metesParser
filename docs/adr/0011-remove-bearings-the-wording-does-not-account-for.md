# 0011. Remove a bearing the wording does not account for

- Status: Accepted
- Date: 2026-12-30
- Source: replaces the approach of the unmerged PRs #105, #106 and #107; extends [ADR 0010](0010-fail-closed-on-neighbour-bearings-for-curve-tangents.md)

## Context

A course could be given a bearing the deed never gave it, and a parcel built on it could verify:

- a misread quadrant became a due direction: "N 45o E 100 feet" was read as due North;
- another line's bearing became the course's: "parallel with N 45° E, S 45° E 100 feet", "100 feet to a point due North of a stone", "Northeasterly formerly N 45° E 100 feet";
- a curve verified by its chord although the call held a bearing that nothing had read or placed.

Three pull requests tried to fix this by changing how a course is read. Each fixed its cases, and review then found new wrong results in each: a course dropped from the list, a length of 16.5 feet instead of 412.5, a fence's bearing taken once the false due North was gone. A change to reading can produce a new wrong value from any wording its author did not think of.

## Decision

Reading is unchanged. After a course is read, one check (`mp_parse.bearing_evidence`) decides whether the bearing that was read may stay. A removed bearing leaves the azimuth and the quadrant bearing empty and adds the note `bearing not accounted for: ...`, which quotes the bearing and the wording around it. A boundary course without its bearing blocks verification until a reviewer supplies the azimuth, and the note survives a CSV round trip. A tie course does not block, as before: it is not part of the parcel.

How much proof is needed depends on how the bearing is written:

- **A clearly written bearing stays unless the wording gives it to something else.** "N 45° E" can hardly be a misreading, and a deed can introduce it in more ways than a list can hold. It is removed when:
  - it directly follows wording that refers elsewhere: "formerly", "recorded as", "not", "to", "parallel with", "at right angles to a line bearing", "30 degrees right from";
  - it is the bearing of something the course crosses, leaves, ends at or passes: "crossing a road which bears", "to a pin which bears", "where an oak bears";
  - a different bearing stands before the length, unless that one is called a record bearing or belongs to a named line, or a later bearing is marked "now" or "as measured";
  - the course is said to run the other way ("Southwesterly along ... N 45° E"), or the bearing is "reversed" or "of" a place. A compass word in a name ("Range 3 West", "Highway 31 West") is not a way to run.
- **A due direction needs proof.** "N 45o E" and "N 45; 30' E" are read as due North, so "due North" may be what is left of a misread quadrant. It stays only when it stands where a deed states a course, and what follows is a length, or wording that goes on along something. A length in foot marks must also be the length the course was given, because a foot mark may be a minute mark. The same test of what follows applies at the start of a curve.
- **Curve.** Every bearing in the call must be the chord's, the radial's, a recognised tie's or adjoining line's (ADR 0010), a labelled end tangent's, or the curve's starting tangent. A bearing after the curve's elements counts as the starting tangent only when it is labelled as a tangent and not placed at the curve's end.

Safeguards:

- **The check can only remove a bearing.** It never adds or changes one, and never touches a length, an endpoint, a curve element or the list of courses. If the check itself fails, the course stays in the list without its bearing.
- Tie courses inferred from closure are inferred from the bearings as read. Otherwise a removed bearing would turn boundary courses into ties and let the rest verify.
- Double entry compares the removed bearings as written, so two entries that differ still disagree when both lost their bearing.
- Patterns are bounded, and a test repeats each phrase that once hung the check 400 times.

## Consequences

- No sample deed changes: courses, notes and verification are identical to main for all 89.
- Courses that main misreads are blocked, not corrected. "parallel with N 45° E, S 45° E 100 feet" has no azimuth, not 135.
- Losses, correct wordings that now need review. These are known examples, not a complete list:
  - clear bearings: "parallel with N 45° E 100 feet", "along land owned by Jones formerly N 45° E 100 feet", "along the road to a pin bearing N 45° E 100 feet";
  - due directions: "due South run 100 feet", "S 100 feet East along the road", "Smith's line due North 100 feet", "at right angles to said road due North 100 feet", "due West, basis of bearings, 100 feet";
  - curves: a tangent bearing followed by a length, a chord stated twice with different seconds, and a station number written like a bearing ("from Station N 12+50 E").
- Not covered. **For a clearly written bearing, wording the check does not know still verifies, as on main.** This relaxes "when unsure, block" for those bearings: an earlier version of the check demanded proof for them too, and each review found more ordinary wording that it blocked. Known examples:
  - "from a fence having a bearing of N 45° E 100 feet", "along the ditch, approximately bearing N 45° E 100 feet", "100 feet ending at an iron pin, N 45° E";
  - an unreadable bearing with a comma before the course's own, "N 10, 30' W, N 45° E 100 feet";
  - a different bearing in brackets, "N 45° E (now S 45° E) 100 feet": the bracket is recorded in a `record call` note;
  - a compass word that disagrees with a curve's tangent;
  - a due direction after a comma, "to a point, due North 100 feet", is read as the course;
  - a course main drops, or a length main misreads ("along the line of Smith bearing S 10° W 6 chains 25 links" reads 16.5 feet, not 412.5), stays as on main.
- To change what is kept or removed, add the wording to the check with a test. Do not change how the course is read.
- Alternatives rejected: changing the reading, as above; demanding proof for every bearing, which blocked ordinary township, highway and quarter-section wording.
