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

Reading is unchanged. After a course is read, one check (`mp_parse.bearing_evidence`) decides whether the bearing that was read may stay. It is kept only when the wording around it matches a short list of ways a deed states a course's own bearing. Anything else removes the azimuth and the quadrant bearing and adds the note `bearing not accounted for: ...`, which quotes the direction and the course. A boundary course without its bearing blocks verification until a reviewer supplies the azimuth, and the note survives a CSV round trip. A tie course does not block, as before: it is not part of the parcel.

**The check can only remove a bearing.** It never adds or changes one, and never touches a length, an endpoint, a curve element or the list of courses. Tie courses that are inferred from closure are inferred from the bearings as read; otherwise a removed bearing would turn boundary courses into ties and let the rest verify. A wording missing from its list costs a review; it cannot create a wrong bearing. A test compares every case with the check switched off.

The rules:

- **Straight course.** The bearing that was read must be the first bearing in the course, readable or not, and no different bearing may stand between it and the length. Before it may stand nothing, a list number, running words, the course's length alone, wording that ends in a comma, or "along / with / by / from / leaving / parallel with" something. A bearing directly after "to", "at right angles to", "of", "formerly" and similar words is not the course's.
- **Compass word.** A compass word that says which way the course runs must agree with the bearing ("Southerly along ... bearing N 10° E" and "along the road southwesterly N 45° E" do not).
- **Due direction.** A number directly after "due North" (or after a bare "N", which is read as due North) must be the length the course was given, with its unit. In "N 45; 30' E 100 feet" it is not, so the number belongs to a bearing.
- **Curve.** Every bearing in the call must be the chord's, the radial's, a recognised tie's or adjoining line's (ADR 0010), or the curve's tangent. The tangent must open the course, or be labelled as this curve's own starting tangent. After the curve's end has been named ("to a pin, with a tangent bearing of ...") the label counts only when more of the curve's own elements follow it.

## Consequences

- No sample deed changes: courses, notes and verification are identical to main for all 89.
- Courses that main misreads are blocked, not corrected. "parallel with N 45° E, S 45° E 100 feet" has no azimuth, not 135.
- Losses, correct wordings that now need review. The list is of known examples, not complete:
  - "due South by West Avenue", "due South run 100 feet", "S 100 feet East along the road";
  - "N 46° E, formerly N 45° E, ... 100 feet", "from the south line of Smith bearing N 45° E 100 feet", "parallel with N 45° E 100 feet", "N 45° E, parallel with the north line of Lot 5, which bears S 88° W, 100 feet";
  - without a comma before the bearing: "at right angles to said road N 45° E 100 feet", "to the right N 45° E 100 feet", "along the road to the mill N 45° E 100 feet", "Smith's line N 45° E 100 feet";
  - "due North up the creek 100 feet", "due North the distance of 100 feet", "due North 00°00'00" 100 feet";
  - on a curve, "the tangent at Pt. of Curve bears ...", "the tangent of such curve bears ...", "a tangent bearing of approximately ...", "tangent to a line which bears ...", an initial and a final tangent bearing stated together, and a station number written like a bearing ("from Station 12+50 E").
- Not covered:
  - a course main drops, or a length main misreads ("along the line of Smith bearing S 10° W 6 chains 25 links" reads 16.5 feet, not 412.5), stays as on main;
  - a different bearing in brackets, "N 45° E (now S 45° E) 100 feet": the bearing outside is kept, and the bracket is recorded in a `record call` note;
  - "to a point, due North 100 feet" is read as the course, because the comma separates them;
  - wording that states a course correctly in form but is itself wrong.
- When a correct wording is found to be blocked, add it to the check's list with a test. Do not change how the course is read.
- Alternatives rejected: changing the reading, as above; listing bad wordings to block, because a wording nobody listed then verifies.
