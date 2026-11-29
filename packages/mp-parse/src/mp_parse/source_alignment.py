"""Source-to-normalized token alignment, set-aside boundary notes, and gap detection."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from difflib import SequenceMatcher

import structlog
from mp_models import (
    INVALID_STATED_AREA_NOTE_PREFIX,
    RECORD_CALL_NOTE_PREFIX,
    RIGHTS_RESERVED_NOTE_PREFIX,
    SEPARATE_EASEMENT_NOTE_PREFIX,
    UNAPPLIED_EXCEPTION_NOTE_PREFIX,
    AuditContext,
    DeedCall,
    TractType,
    split_notes,
)

from .metadata import strip_exception_spans
from .record_calls import _noted_record_calls

logger = structlog.get_logger(__name__)


def _audit_restored_records(
    audit_context: AuditContext, audit_index: dict[int, int], calls: list[DeedCall]
) -> None:
    """Name each call's record calls in its audit exactly as its notes keep them.

    Record wording is restored to the source wording after the call is audited
    (``_restore_verbatim_records``); the audit's record-call decisions follow it.
    """
    for call_index, position in audit_index.items():
        audit = audit_context.call_audits[position]
        noted = iter(_noted_record_calls(calls[call_index].notes))
        decisions = [
            decision.model_copy(update={"value": next(noted, decision.value)})
            if decision.field == "record_call"
            else decision
            for decision in audit.decisions
        ]
        if decisions != audit.decisions:
            audit_context.call_audits[position] = audit.model_copy(update={"decisions": decisions})


def _blank_keeping_lines(text: str, start: int, end: int) -> str:
    """Replace ``text[start:end]`` with spaces, keeping line breaks and offsets."""
    return text[:start] + re.sub(r"[^\n]", " ", text[start:end]) + text[end:]


def _set_aside_stop(text: str, lead: int, end: int) -> int:
    """Return where blanking set-aside wording ``text[lead:end]`` stops.

    After a sentence ("... beginning. EXCEPTING ... thereof.") the wording's own
    period goes with it, so no stray period is left behind to join the sentences
    around it.
    """
    gap = len(text[end:]) - len(text[end:].lstrip())
    if text[:lead].rstrip().endswith(".") and text[end + gap : end + gap + 1] == ".":
        return end + gap + 1
    return end


def _set_aside_non_boundary_text(
    text: str, *, easements: bool = True
) -> tuple[str, list[tuple[int, int, str]]]:
    """Blank strip exceptions, stated exceptions (and easement descriptions) out of ``text``.

    Returns the blanked text (same length, so offsets are kept) and, in text order,
    each set-aside item's span in ``text`` and note prefix. A strip exception states
    no course: reading it as one invents a course, and splitting on its EXCEPT makes
    it an exception traverse. A stated exception after a closed description that
    describes no traverse (``stated_exception_spans``) is likewise never read as a
    course. An easement clause without courses inside an open description
    (``easement_clause_spans``: "..., subject to a right of way for ingress and egress;
    thence ...") is noted, never read as part of a course. An easement described by
    its own courses is not part of the parcel boundary. Geometric exceptions are kept.
    """
    from .rights import is_rights_reservation
    from .tracts import (
        easement_clause_spans,
        easement_description_spans,
        stated_clause_end,
        stated_exception_spans,
    )

    set_aside: list[tuple[int, int, str]] = []
    # Every strip's clause is read in the text as given; the strips are blanked after.
    blanks: list[tuple[int, int]] = []
    for start, strip_end, strip in strip_exception_spans(text):
        # A strip inside a course never takes the course's destination with it.
        end = stated_clause_end(text, strip_end, start)
        lead = start
        while lead > 0 and text[lead - 1] in " \t,;":
            lead -= 1
        stop = _set_aside_stop(text, lead, end)
        prefix = (
            SEPARATE_EASEMENT_NOTE_PREFIX
            if strip["original_text"].lower().startswith("subject")
            else UNAPPLIED_EXCEPTION_NOTE_PREFIX
        )
        set_aside.append((start, end, prefix))
        blanks.append((lead, stop))
    for lead, stop in blanks:
        text = _blank_keeping_lines(text, lead, stop)
    for start, end in stated_exception_spans(text):
        # A reservation of rights removes no land: noted verbatim, no unapplied-exception
        # warning (``is_rights_reservation``, the predicate the tract roles share).
        prefix = (
            RIGHTS_RESERVED_NOTE_PREFIX
            if is_rights_reservation(text[start:end])
            else UNAPPLIED_EXCEPTION_NOTE_PREFIX
        )
        set_aside.append((start, end, prefix))
        text = _blank_keeping_lines(text, start, _set_aside_stop(text, start, end))
    for start, end in easement_clause_spans(text):
        set_aside.append((start, end, SEPARATE_EASEMENT_NOTE_PREFIX))
        text = _blank_keeping_lines(text, start, end)
    if easements:
        for start, end in easement_description_spans(text):
            set_aside.append((start, end, SEPARATE_EASEMENT_NOTE_PREFIX))
            text = _blank_keeping_lines(text, start, end)
    return text, sorted(set_aside)


def _set_aside_notes(
    items: list[tuple[int, int, str]], text: str, source: str | None
) -> list[tuple[int, str]]:
    """Return each set-aside item's offset and note, in the wording of ``source``.

    ``text`` is the normalized text the items were found in (before blanking). The
    wording is carried to ``source`` token by token (``_SourceMap``); wording that
    cannot be carried is searched for in ``source`` (``_verbatim_note``).
    """
    if not items:
        return []
    mapping = _SourceMap(source, text) if source else None
    notes: list[tuple[int, str]] = []
    for start, end, prefix in items:
        wording = mapping.source_wording(start, end) if mapping is not None else None
        notes.append(
            (start, prefix + wording)
            if wording
            else (start, _verbatim_note(prefix + text[start:end].strip(), source or text))
        )
    return notes


def _verbatim_note(note: str, source: str) -> str:
    """Return ``note`` with its wording as ``source`` states it, when found exactly once."""
    prefix = next(
        p
        for p in (
            UNAPPLIED_EXCEPTION_NOTE_PREFIX,
            RIGHTS_RESERVED_NOTE_PREFIX,
            SEPARATE_EASEMENT_NOTE_PREFIX,
        )
        if note.startswith(p)
    )
    tokens = _WORD_TOKEN.findall(note[len(prefix) :])
    if not tokens:
        return note
    pattern = re.compile(r"\s*".join(re.escape(token) for token in tokens), re.IGNORECASE)
    found = list(pattern.finditer(source))
    return prefix + found[0].group() if len(found) == 1 else note


def _with_boundary_notes(calls: list[DeedCall], notes: list[str]) -> list[DeedCall]:
    """Record ``notes`` on the boundary's closing course (the last non-exception call).

    Notes go before the course's record-call notes; notes are read by prefix
    (``split_notes``), so their order is presentation only.
    """
    if not notes:
        return calls
    if not calls:
        logger.warning(
            "Set-aside description text has no boundary course to note it on", notes=notes
        )
        return calls
    index = next(
        (i for i in range(len(calls) - 1, -1, -1) if not calls[i].is_exception), len(calls) - 1
    )
    # Set-aside notes go before the course's own record-call notes; every note is
    # read by its prefix (``split_notes``), never by its position.
    parts = split_notes(calls[index].notes)
    at = next(
        (i for i, part in enumerate(parts) if part.startswith(RECORD_CALL_NOTE_PREFIX)),
        len(parts),
    )
    combined = "; ".join([*parts[:at], *notes, *parts[at:]])
    updated = calls[index].model_copy(update={"notes": combined})
    return [*calls[:index], updated, *calls[index + 1 :]]


_WORD_TOKEN = re.compile(r"[A-Za-z0-9]+|\S")
# Beyond this many tokens a source alignment is not attempted; notes keep their
# normalized wording.
_MAX_ALIGNED_TOKENS = 40000


# Up to this many changed tokens are matched at once; a longer changed stretch is
# matched window by window, so alignment stays linear in the description length
# (one match of repetitive course wording is quadratic, its recursion worse).
_ALIGN_WINDOW = 256


def _match_blocks(words: list[str], source_words: list[str]) -> list[tuple[int, int, int]]:
    """Matching blocks (a, b, size) of two token lists (``SequenceMatcher``)."""
    matcher = SequenceMatcher(None, words, source_words, autojunk=False)
    return [(blk.a, blk.b, blk.size) for blk in matcher.get_matching_blocks() if blk.size]


def _align_tokens(words: list[str], source_words: list[str]) -> dict[int, int]:
    """Map each normalized token index to its source token index, where aligned.

    Tokens left alone by normalization run one to one; a stretch of changed tokens
    is matched within a window of ``_ALIGN_WINDOW`` tokens, committing the blocks
    in the window's first half (or its first block) before moving on.
    """
    aligned: dict[int, int] = {}
    i = j = 0
    while i < len(words) and j < len(source_words):
        if words[i] == source_words[j]:
            aligned[i] = j
            i += 1
            j += 1
            continue
        window_a = words[i : i + _ALIGN_WINDOW]
        window_b = source_words[j : j + _ALIGN_WINDOW]
        blocks = _match_blocks(window_a, window_b)
        if not blocks:
            break
        whole = len(window_a) < _ALIGN_WINDOW and len(window_b) < _ALIGN_WINDOW
        half = _ALIGN_WINDOW // 2
        kept = blocks if whole else [blk for blk in blocks if blk[0] < half and blk[1] < half]
        for block_a, block_b, size in kept or blocks[:1]:
            for offset in range(size):
                aligned[i + block_a + offset] = j + block_b + offset
        last_a, last_b, last_size = (kept or blocks[:1])[-1]
        i, j = i + last_a + last_size, j + last_b + last_size
    return aligned


class _SourceMap:
    """The source text of a description, aligned token by token with its normalized text.

    Normalization respaces and rewrites wording ("N 45° 10' E" -> "N 45°10' E"), so
    a normalized span is carried back to the source by the tokens on either side of
    it that normalization left alone, never by re-searching the source for its text.
    """

    def __init__(self, source: str, normalized: str) -> None:
        self.source = source
        self.normalized = normalized
        self._source_tokens = list(_WORD_TOKEN.finditer(source))
        self._tokens = list(_WORD_TOKEN.finditer(normalized))
        self._starts = [token.start() for token in self._tokens]
        self._ends = [token.end() for token in self._tokens]
        self._to_source: dict[int, int] = {}
        if max(len(self._tokens), len(self._source_tokens)) <= _MAX_ALIGNED_TOKENS:
            self._to_source = _align_tokens(
                [token.group().lower() for token in self._tokens],
                [token.group().lower() for token in self._source_tokens],
            )
        self._next_tract = 0

    def locate_tract(self, tract_text: str) -> int | None:
        """Return the offset of the next tract (in order) in the normalized text."""
        found = self.normalized.find(tract_text, self._next_tract)
        if found < 0:
            return None
        self._next_tract = found + max(len(tract_text), 1)
        return found

    def source_wording(self, start: int, end: int) -> str | None:
        """Return the source wording of the normalized span, or None when not carried."""
        first = bisect_left(self._starts, start)
        last = bisect_right(self._ends, end) - 1
        source_first = self._to_source.get(first)
        source_last = self._to_source.get(last)
        if first > last or source_first is None or source_last is None:
            return None
        if not 0 <= source_last - source_first <= 2 * (last - first) + 8:
            return None
        return self.source[
            self._source_tokens[source_first].start() : self._source_tokens[source_last].end()
        ]


def _restore_verbatim_records(
    calls: list[DeedCall], tract_text: str, source_map: _SourceMap | None
) -> list[DeedCall]:
    """Return ``calls`` with each noted record call in the wording of the source.

    Normalization respaces bearings ("N 45° 10' E" -> "N 45°10' E"); a record call's
    wording is kept as the deed wrote it. Each wording is searched, whole words only
    and in order, in its own tract's normalized text and carried back to the source
    through ``source_map``; one that cannot be carried (its edge tokens were rewritten
    by normalization) keeps its normalized wording.
    """
    base = source_map.locate_tract(tract_text) if source_map else None
    if source_map is None or base is None:
        return calls
    restored: list[DeedCall] = []
    position = 0
    for call in calls:
        noted = _noted_record_calls(call.notes)
        verbatim: list[str] = []
        for wording in noted:
            tokens = _WORD_TOKEN.findall(wording)
            pattern = r"\s*".join(re.escape(token) for token in tokens)
            if tokens and tokens[0][0].isalnum():
                pattern = r"(?<![A-Za-z0-9])" + pattern
            if tokens and tokens[-1][-1].isalnum():
                pattern += r"(?![A-Za-z0-9])"
            match = re.compile(pattern).search(tract_text, position) if tokens else None
            source = (
                source_map.source_wording(base + match.start(), base + match.end())
                if match
                else None
            )
            if match:
                position = match.end()
            verbatim.append(source if source is not None else wording)
        if verbatim != noted:
            # Replace each record-call note in place; every other note is kept as is.
            replacements = iter(verbatim)
            parts = [
                RECORD_CALL_NOTE_PREFIX + next(replacements)
                if part.startswith(RECORD_CALL_NOTE_PREFIX)
                else part
                for part in split_notes(call.notes)
            ]
            call = call.model_copy(update={"notes": "; ".join(parts)})
        restored.append(call)
    return restored


def _attach_invalid_stated_area_note(
    calls: list[DeedCall], value_sq_ft: float, unit: str
) -> list[DeedCall]:
    """Attach the canonical blocking note for a non-positive stated area to every call."""
    if not calls:
        return calls
    area_note = f"{INVALID_STATED_AREA_NOTE_PREFIX}{value_sq_ft} sq ft ({unit})"
    return [
        call
        if area_note in split_notes(call.notes)
        else call.model_copy(update={"notes": "; ".join(filter(None, (call.notes, area_note)))})
        for call in calls
    ]


_GAP_BOUNDARY_BEFORE = frozenset({".", ";", ":"})
_GAP_BOUNDARY_END = frozenset({".", ";"})
_GAP_LEADING_PUNCT = frozenset({".", ";", ",", ")", "]"})


def _gap_boundary_score(words: list[str], gap_start: int, gap_end: int) -> int:
    score = 0
    if gap_start == 0 or words[gap_start - 1] in _GAP_BOUNDARY_BEFORE:
        score += 2
    if gap_end > gap_start and words[gap_end - 1] in _GAP_BOUNDARY_END:
        score += 2
    if gap_start < gap_end and words[gap_start] not in _GAP_LEADING_PUNCT:
        score += 1
    return score


_ALIGN_ANCHOR_K = 4


def _build_token_index(
    words: list[str], k: int = _ALIGN_ANCHOR_K
) -> dict[tuple[str, ...], list[int]]:
    """Build a k-token anchor index over ``words[:_MAX_ALIGNED_TOKENS]``."""
    limit = min(len(words), _MAX_ALIGNED_TOKENS)
    index: dict[tuple[str, ...], list[int]] = {}
    for pos in range(0, limit - k + 1):
        gram = tuple(words[pos : pos + k])
        bucket = index.get(gram)
        if bucket is None:
            index[gram] = [pos]
        else:
            bucket.append(pos)
    return index


def _local_sequence_blocks(
    work_words: list[str],
    a_start: int,
    a_end: int,
    seg_words: list[str],
    b_start: int,
    b_end: int,
    *,
    allow_single: bool = False,
) -> list[list[int]]:
    if a_start >= a_end or b_start >= b_end:
        return []
    return [
        [a_start + blk.a, b_start + blk.b, blk.size]
        for blk in SequenceMatcher(
            None, work_words[a_start:a_end], seg_words[b_start:b_end], autojunk=False
        ).get_matching_blocks()
        if blk.size >= 2 or (allow_single and blk.size == 1)
    ]


def _align_segment_tokens(
    work_words: list[str],
    seg_words: list[str],
    tok_start: int,
    *,
    _work_index: dict[tuple[str, ...], list[int]] | None = None,
) -> list[tuple[int, int]]:
    """Align ``seg_words`` to ``work_words[tok_start:]`` as token-index intervals."""
    work_end = min(len(work_words), _MAX_ALIGNED_TOKENS)
    seg_end = min(len(seg_words), _MAX_ALIGNED_TOKENS)
    if tok_start >= work_end or seg_end == 0:
        return []

    if work_end - tok_start <= _ALIGN_WINDOW and seg_end <= _ALIGN_WINDOW:
        blocks = _local_sequence_blocks(
            work_words,
            tok_start,
            work_end,
            seg_words,
            0,
            seg_end,
            allow_single=(seg_end == 1),
        )
    elif seg_end < _ALIGN_ANCHOR_K:
        blocks = []
        target = seg_words[:seg_end]
        for pos in range(tok_start, work_end - seg_end + 1):
            if work_words[pos : pos + seg_end] == target:
                blocks.append([pos, 0, seg_end])
                break
        if not blocks and seg_end == 3:
            for b_off in (0, 1):
                sub = target[b_off : b_off + 2]
                for pos in range(tok_start, work_end - 1):
                    if work_words[pos : pos + 2] == sub:
                        blocks.append([pos, b_off, 2])
                        break
                if blocks:
                    break
    else:
        k = _ALIGN_ANCHOR_K
        index = _work_index if _work_index is not None else _build_token_index(work_words, k)

        def _best_anchor_at(b_i: int, a_min: int) -> tuple[int, int] | None:
            positions = index.get(tuple(seg_words[b_i : b_i + k]))
            if not positions:
                return None
            p_idx = bisect_left(positions, a_min)
            if p_idx >= len(positions):
                return None
            best_a = -1
            best_run = 0
            for a_pos in positions[p_idx : p_idx + 8]:
                if a_pos + k > work_end:
                    break
                run = k
                while (
                    a_pos + run < work_end
                    and b_i + run < seg_end
                    and work_words[a_pos + run] == seg_words[b_i + run]
                ):
                    run += 1
                if run >= 2 * k or b_i + run == seg_end:
                    return (a_pos, run)
                if run > best_run:
                    best_a = a_pos
                    best_run = run
            return (best_a, best_run) if best_run > 0 else None

        blocks = []
        a_cursor = tok_start
        b_pos = 0
        while b_pos <= seg_end - k and a_cursor < work_end:
            if work_words[a_cursor] == seg_words[b_pos]:
                run = 1
                while (
                    a_cursor + run < work_end
                    and b_pos + run < seg_end
                    and work_words[a_cursor + run] == seg_words[b_pos + run]
                ):
                    run += 1
                if run >= k or (run >= 2 and b_pos + run == seg_end):
                    blocks.append([a_cursor, b_pos, run])
                    a_cursor += run
                    b_pos += run
                    continue
            best = _best_anchor_at(b_pos, a_cursor)
            if best is None:
                b_pos += 1
                continue
            a_hit, run = best
            if a_hit - a_cursor > _ALIGN_WINDOW and run < 2 * k and b_pos + run < seg_end:
                look_limit = min(seg_end - k + 1, b_pos + 16)
                for lb in range(b_pos + 1, look_limit):
                    alt = _best_anchor_at(lb, a_cursor)
                    if alt is not None and (alt[0] - a_cursor <= _ALIGN_WINDOW or alt[1] > run):
                        b_pos = lb
                        a_hit, run = alt
                        break
            if blocks:
                prev_a = blocks[-1][0] + blocks[-1][2]
                prev_b = blocks[-1][1] + blocks[-1][2]
                if 0 < a_hit - prev_a <= _ALIGN_WINDOW and 0 < b_pos - prev_b <= _ALIGN_WINDOW:
                    blocks.extend(
                        _local_sequence_blocks(work_words, prev_a, a_hit, seg_words, prev_b, b_pos)
                    )
            elif 0 < b_pos <= _ALIGN_WINDOW:
                lead_a_start = max(tok_start, a_hit - _ALIGN_WINDOW)
                blocks.extend(
                    _local_sequence_blocks(work_words, lead_a_start, a_hit, seg_words, 0, b_pos)
                )
            blocks.append([a_hit, b_pos, run])
            a_cursor = a_hit + run
            b_pos += run

        if blocks:
            tail_a = blocks[-1][0] + blocks[-1][2]
            tail_b = blocks[-1][1] + blocks[-1][2]
            if 0 < seg_end - tail_b <= _ALIGN_WINDOW and tail_a < work_end:
                tail_a_end = min(work_end, tail_a + _ALIGN_WINDOW)
                blocks.extend(
                    _local_sequence_blocks(
                        work_words, tail_a, tail_a_end, seg_words, tail_b, seg_end
                    )
                )

    if not blocks:
        return []

    merged_blocks: list[list[int]] = [blocks[0]]
    for blk in blocks[1:]:
        prev = merged_blocks[-1]
        if prev[0] + prev[2] == blk[0] and prev[1] + prev[2] == blk[1]:
            prev[2] += blk[2]
        else:
            merged_blocks.append(blk)
    blocks = merged_blocks

    # Shift adjacent segment blocks across identical boundary tokens (e.g. a
    # spliced-out "Containing 0 acres." before "Containing 10 acres.") so gaps
    # stay aligned on sentence/clause boundaries rather than splitting mid-clause.
    for idx in range(len(blocks) - 1):
        a1, b1, s1 = blocks[idx]
        a2, b2, s2 = blocks[idx + 1]
        if b1 + s1 != b2 or a1 + s1 >= a2:
            continue
        gap_start, gap_end = a1 + s1, a2
        best_shift = 0
        best_score = _gap_boundary_score(work_words, gap_start, gap_end)
        shift = 0
        while shift < s1 and work_words[gap_start - 1 - shift] == work_words[gap_end - 1 - shift]:
            shift += 1
            score = _gap_boundary_score(work_words, gap_start - shift, gap_end - shift)
            if score > best_score:
                best_score = score
                best_shift = -shift
        rshift = 0
        while rshift < s2 and work_words[gap_start + rshift] == work_words[gap_end + rshift]:
            rshift += 1
            score = _gap_boundary_score(work_words, gap_start + rshift, gap_end + rshift)
            if score > best_score:
                best_score = score
                best_shift = rshift
        if best_shift:
            blocks[idx][2] += best_shift
            blocks[idx + 1][0] += best_shift
            blocks[idx + 1][1] += best_shift
            blocks[idx + 1][2] -= best_shift
    return [(a, a + s) for a, _, s in blocks if s > 0]


def _uncovered_text_gaps(working: str, segments: list[tuple[str, str, TractType]]) -> list[str]:
    """Return non-empty slices of ``working`` outside all tract segments."""
    intervals: list[tuple[int, int]] = []
    cursor = 0
    work_tokens: list[re.Match[str]] | None = None
    work_words: list[str] = []
    work_starts: list[int] = []
    work_index: dict[tuple[str, ...], list[int]] | None = None
    for segment_text, _, _ in segments:
        if not segment_text:
            continue
        found = working.find(segment_text, cursor)
        if found < 0:
            found = working.find(segment_text)
        if found >= 0:
            intervals.append((found, found + len(segment_text)))
            cursor = max(cursor, found + len(segment_text))
            continue
        if work_tokens is None:
            work_tokens = list(_WORD_TOKEN.finditer(working))
            work_words = [token.group() for token in work_tokens]
            work_starts = [token.start() for token in work_tokens]
            if len(work_words) > _ALIGN_WINDOW:
                work_index = _build_token_index(work_words)
        seg_words = _WORD_TOKEN.findall(segment_text)
        if not work_words or not seg_words:
            continue
        tok_start = bisect_left(work_starts, cursor)
        aligned = _align_segment_tokens(work_words, seg_words, tok_start, _work_index=work_index)
        matched = sum(end - start for start, end in aligned)
        if tok_start > 0 and matched < len(seg_words):
            from_zero = _align_segment_tokens(work_words, seg_words, 0, _work_index=work_index)
            if sum(end - start for start, end in from_zero) > matched:
                aligned = from_zero
        for start_tok, end_tok in aligned:
            char_start = work_tokens[start_tok].start()
            char_end = work_tokens[end_tok - 1].end()
            intervals.append((char_start, char_end))
            cursor = max(cursor, char_end)
    if not intervals:
        stripped = working.strip()
        return [stripped] if stripped else []
    intervals.sort()
    merged: list[tuple[int, int]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    gaps: list[str] = []
    pos = 0
    for start, end in merged:
        if start > pos:
            gap = working[pos:start].strip()
            if gap:
                gaps.append(gap)
        pos = end
    if pos < len(working):
        gap = working[pos:].strip()
        if gap:
            gaps.append(gap)
    return gaps


def _notes_by_segment(
    text: str,
    segments: list[tuple[str, str, TractType]],
    strips: list[tuple[int, int, str]],
    normalized: str,
    source: str,
) -> list[tuple[str, ...]]:
    """Assign each set-aside strip and each easement tract to a boundary tract's notes.

    ``text`` is ``normalized`` with the strips blanked (same offsets). A note belongs
    to the nearest boundary (non-easement, preferably non-exception) tract starting
    before it, else to the first boundary tract. Its wording is that of ``source``.
    """
    starts: list[int] = []
    cursor = 0
    for segment_text, _, _ in segments:
        head = segment_text[:64]
        found = text.find(head, cursor)
        if found < 0:
            found = text.find(head)
        starts.append(found)
        if found >= 0:
            cursor = found + len(head)

    boundary = [i for i, (_, _, kind) in enumerate(segments) if kind != TractType.EASEMENT]

    def owner(position: int) -> int | None:
        before = [i for i in boundary if 0 <= starts[i] <= position]
        preferred = [i for i in before if segments[i][2] != TractType.EXCEPTION]
        if preferred or before:
            return (preferred or before)[-1]
        return boundary[0] if boundary else None

    located = list(strips)
    unlocated: list[tuple[int, str]] = []
    for i, (segment_text, _, kind) in enumerate(segments):
        if kind != TractType.EASEMENT:
            continue
        start = starts[i]
        if start >= 0 and text.startswith(segment_text, start):
            located.append((start, start + len(segment_text), SEPARATE_EASEMENT_NOTE_PREFIX))
        else:
            note = _verbatim_note(SEPARATE_EASEMENT_NOTE_PREFIX + segment_text, source)
            unlocated.append((start, note))
    items = _set_aside_notes(sorted(located), normalized, source) + unlocated
    notes: list[list[str]] = [[] for _ in segments]
    for position, note in sorted(items, key=lambda item: item[0]):
        index = owner(position)
        if index is None:
            logger.warning("Set-aside description text has no boundary tract", note=note)
            continue
        notes[index].append(note)
    return [tuple(group) for group in notes]
