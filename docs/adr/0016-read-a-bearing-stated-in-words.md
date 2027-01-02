# 0016. Read a bearing stated in words when it is exactly one bearing

- Status: Accepted
- Date: 2027-01-01
- Source: PR for branch `fix/worded-bearings-and-ties`; applies [0012](0012-read-figures-of-a-worded-length-only-when-the-words-agree.md) and [0013](0013-read-a-length-stated-only-in-words.md) to bearings

## Context

"North thirty-five degrees twelve minutes East" was read as "north" with no bearing, even with "(N 35° 12' E)" after it, so its course could not be placed.

## Decision

`mp_parse.worded_bearings` reads the words when each part (degrees, minutes, seconds) states exactly one whole number and the whole is a quadrant bearing of at most 90 degrees. A part may be in figures, and "no degrees" is zero. The bearing is normalized to figures.

A quadrant bearing in brackets straight after the words must state the same bearing; it is then not repeated as a record call.

Otherwise the wording is left as it is, and the course has no bearing and stops for review. That includes brackets that disagree, hold an unreadable digit or are written another way ("N 35-12-00 E"), misspelled numbers ("twenty-sevens minutes") fractions ("thirty-five and one-half degrees"), and "due North forty-five degrees East", which contradicts itself ([0011](0011-remove-due-directions-left-by-a-misread-quadrant.md)).

## Consequences

- Without figures beside them, the words have nothing to be checked against. A scanning error that turns one number word into another gives a wrong bearing, as it does for figures; closure is then the check.
- A bearing in words takes part in every rule as figures do, including chord and tangent bearings of curves.
