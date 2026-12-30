# 0011. Read a due direction only when the deed states it as the course's own

- Status: Accepted
- Date: 2026-12-29
- Source: PR #105; addresses a limit recorded in [ADR 0010](0010-fail-closed-on-neighbour-bearings-for-curve-tangents.md)

## Context

A due direction ("due North") converts to an exact azimuth (0, 90, 180 or 270) with no degrees stated, so text that is not the course's due direction becomes a bearing the deed never gave. An adversarial review found three ways this happened, each letting a closed parcel verify and export:

- The rule that reads "thence S 289.81 feet" as due South decided the number was a length unless one of a list of bearing endings followed it. A quadrant bearing outside that list ("N 45o E", "N 45 1/2 degrees E", "N 22½° E", "N 45:30 E", "N 45' 30 E") became due North or South. PR #96 had added endings to the list; each review found more.
- A compound direction was cut to its first word: "due North East", "due north by east" and "due N.E." became due North.
- A phrase locating the end point or another line was taken as the course's direction: "100 feet to a point due North of a stone", "at right angles to due East", "10 degrees east of due North". ADR 0010 recorded the first as a known limit.

## Decision

**The bare-cardinal rewrite needs evidence of a length** (`mp_parse.normalizer.is_course_length`). "thence S 289.81 feet" becomes due South only when a length unit follows the number ("feet", "chains", "rods", metres; a parenthetical such as "(one hundred)" may come between) and is not followed by an E or W course with its own number ("N 45 feet E 100 feet"). A foot mark alone, "m", or no unit, counts only when the course clearly continues after it (end of text, ";", "to", "along", "more or less", inches such as `6"` followed by such a word, and similar) and no E or W follows that. A bare number or foot mark is also refused when only the wording of a bearing's parts stands between it and an E or W ("N 45 and 30 minutes E", "N 45 more or less E"). "thence S 100 & E 50 feet" still reads as two courses. Anything else is left unread and fails closed, so a garble the parser has not seen behaves like one it has.

**A due direction is the course's own unless the text says otherwise** (`mp_parse.dms_forms._due_direction`). It is not when:

- it directly follows the course's end point ("to a point", "unto a stake 20 feet", "to another point");
- it is governed by the word before it ("of", "from", "to", "with", "not", "concave", "convex"), or by a line it is measured to or from ("to a line", "from the meridian"), or by a line whose direction a verb quotes ("with the line which runs"), or by a bearing that is itself governed ("east of a bearing of", "parallel with a bearing"). The direction is the course's own after a turn to it ("turning to a course of due North"), unless the turn is measured from it ("turning at right angles to"). It is also the course's own after "with a bearing of", "a bearing of", "a direction of", "a course of" or "a tangent bearing of" on their own, and after a line the course follows ("with said line due North", "along the line of said fence due North");
- "of", "thereof" or "therefrom" follows it;
- another compass word follows it ("East", "north-east", "N.E.", "by east", "/East"). After a comma the compass word counts only when a number, the clause end, "to", "thence" or "feet" follows it ("due North, East 100 feet"), since a comma may begin a description ("due North, East of the road, 100 feet");
- a street word follows it ("Due North Drive");
- degrees are stated after it before the course's length, other than a curve's own angle (central, delta, deflection, or on a curve "through an angle of", "with an included angle of" and similar) that contains no compass word;
- a number after it is not the course's length.

Such a phrase is kept verbatim as the direction text, with the wording that disqualifies it, and gets no azimuth and the existing `incomplete bearing` note. Verification blocks as for any course without an azimuth.

Two earlier versions of the second rule were tried in review. Treating any length or any "to" before the due direction as disqualifying blocked common wording: "along land conveyed to Smith due North 100 feet", "thence 100 feet due North to a stake", "parallel with Main Street, due East 100 feet". Matching end-point nouns anywhere after "to" blocked "parallel to the old post road due North". The end point must therefore come directly before the due direction, and a compass word followed by a street, side or owner's name ("by West Street", "by East Market Street", "by Eastman's lot") names a boundary, not a compound direction.

## Consequences

- Each rule can only remove an azimuth. A wording none of them catches behaves as on main; none can make a course verify that did not on main. No sample deed changes: courses, azimuths, notes and verification results are the same for all of them.
- The rewrite now needs evidence of a length, so most new garbles fail closed without a new pattern. It is not complete: a garble followed by a word that also continues a course can still pass ("N 45 in an Easterly direction", below). The due-direction rule still depends on wording, and phrasings it misses are read as on main. Known misses, all read as due North on main too:
  - locating phrases without "of" ("due North from the oak", "a stone bears due North");
  - another line's direction stated further back ("along the north line of the lot which runs due East");
  - separators not listed ("due North, more East", "due North inclining east");
  - "due North-East line" and "due North by East line", because "line" after a compass word is taken as a boundary name;
  - a foot-mark or unit-less number followed by a continuation word and then a direction word ("N 45 in an Easterly direction");
  - a line or meridian named without a verb before a governing word ("east of a line due North", "10 degrees east of the meridian due North"), because "with the line due North" is common wording for the course's own direction.
- Losses, now failing closed where main read the right azimuth:
  - degrees stated after the due direction for another purpose ("due North, forming an angle of 90 degrees with the last course, 100 feet");
  - "100 feet to a point due North" and similar end-point wording, which may mean either;
  - a description after a comma that starts with a compass word and ends in the course's words ("due North, Easterly along the road"), which contradicts the due direction.
- An opening due course before the first "THENCE" that is not read ("due North East 100 feet THENCE ...") stays in the call list with no azimuth. An opening quadrant bearing the parser cannot read ("N 45o E 100 feet THENCE ...") is still dropped without a note, as on main.
- A code review of PR #105 found six over-blocks and a slow pattern in the first version: "on a bearing of due North", "with said line due North", a curve's central angle before its length, "100 feet W of the barn", `100' 6"`, and long runs of spaces. Each is fixed and tested. A second review found five more (the bearing-parts garbles, the dropped opening course, "w/", worded curve angles, "with a bearing of" and turns), also fixed and tested. Both checks now read a bounded window around the due direction, so their cost does not grow with the text.
- Unchanged limits: a bare cardinal whose length is followed by an unusual word ("thence S 100 adjoining Smith", "thence S 100' passing a stone") still stops a strict parse, as on main. Nothing here addresses slow distance and normalizer steps on very long digit or space runs (about 3 seconds for a 10,000-space run in one course), which take the same time on main.
- No new note constant or data contract: unresolved courses use the existing `incomplete bearing` note.
- `ENGINE_VERSION` stays 3.0.1, which is not released yet.
- Alternatives rejected:
  - Add more bearing endings to the list (PR #96): each review found another.
  - Disqualify a due direction after any length or "to": blocked common wording (see Decision).
  - Leave the phrase as on main: invented bearings verified and exported.
