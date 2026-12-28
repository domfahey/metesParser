"""PDF processing using pluggable LLM providers for OCR and extraction.

Extracted from the monolith ``metesparser.pdf_processor`` module.
The ``process_deed_pdf`` orchestration method lives in the
top-level orchestrator (see Task 14); this module provides
the LLM-interaction layer: prompt loading, text extraction,
normalisation, confidence scoring, and audit-context
construction.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import tempfile
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, cast

import structlog
import yaml
from mp_models import LLMStageRecord, is_boundary_tract, tract_kind

from .cache import CachedLLMClient, _unwrap_client_chain
from .clients import (
    BaseLLMClient,
    GeminiClient,
    LLMClientError,
    OpenAIClient,
    OpenRouterClient,
    _ResponseText,
    _validate_image_paths,
)
from .preprocessing import (
    count_pdf_pages,
    preprocess_pdf_pages_for_ocr,
    validate_pdf_pages,
    validate_render_dpi,
)

logger = structlog.get_logger(__name__)

_ORIGINAL_PREPROCESS_PDF_PAGES: Any = preprocess_pdf_pages_for_ocr


def _call_with_supported_kwargs(fn: Callable[..., str], arg: str, **kwargs: Any) -> str:
    """Invoke *fn* with *arg*, forwarding only keyword arguments accepted by its signature."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):  # pragma: no cover - defensive for C callables
        return fn(arg, **kwargs)
    accepts_var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    supported = {k: v for k, v in kwargs.items() if accepts_var_kw or k in params}
    return fn(arg, **supported)


def _resolve_preprocess_pdf_pages() -> Any:
    """Honor patches on ``mp_ocr.extract`` or top-level ``mp_ocr``."""
    if preprocess_pdf_pages_for_ocr is not _ORIGINAL_PREPROCESS_PDF_PAGES:
        return preprocess_pdf_pages_for_ocr
    import mp_ocr

    return mp_ocr.preprocess_pdf_pages_for_ocr


_HYPHEN_LINEBREAK_RE = re.compile(r"-\s*\r?\n\s*")
_NEWLINE_WS_RE = re.compile(r"[ \t]*\r?\n[ \t]*")


def _dehyphenate_linebreaks(text: str) -> str:
    """Remove hyphenated line wraps while preserving non-hyphenated line breaks."""
    return _HYPHEN_LINEBREAK_RE.sub("", text)


def _unwrap_linebreaks(text: str) -> str:
    """De-hyphenate and collapse internal line breaks to spaces for regex matching."""
    return _NEWLINE_WS_RE.sub(" ", _dehyphenate_linebreaks(text))


# ---------------------------------------------------------------------------
# Module-level confidence scorer (was PDFProcessor._compute_llm_confidence)
# ---------------------------------------------------------------------------


def compute_llm_confidence(text: str) -> tuple[float, dict[str, bool]]:
    """Score the quality of extracted legal description text.

    Returns ``(confidence, signals)`` where *confidence* is 0.0-1.0
    and *signals* maps signal names to their boolean results.

    Heuristic signals (7 total, weighted):
    - has_pob (+0.20)
    - has_bearing_calls (+0.20)
    - has_closure_language (+0.15)
    - has_distances (+0.15)
    - text_length_reasonable (+0.10)
    - has_plss (+0.10)
    - no_garbled_chars (+0.10)
    """
    match_text = _unwrap_linebreaks(text)
    has_pob = bool(
        re.search(r"(?:POINT\s+OF\s+BEGINNING|BEGINNING\s+at|POB)\b", match_text, re.IGNORECASE)
    )

    bearing_matches = re.findall(
        r"\b(?:North|South|[NS])\s*\d{1,2}\s*(?:°|º|degrees?|deg\.?)",
        match_text,
        re.IGNORECASE,
    )
    has_bearing_calls = len(bearing_matches) >= 3

    has_closure_language = bool(
        re.search(
            r"(?:POINT\s+OF\s+BEGINNING|place\s+of\s+beginning)\s*(?:[.;]|\s*$)",
            match_text,
            re.IGNORECASE,
        )
    )

    has_distances = bool(
        re.search(
            r"\b\d+(?:\.\d+)?\s*(?:feet|foot|ft\.?|poles?|rods?|perch(?:es)?|chains?|links?|varas?|arpents?|toises?|furlongs?|meters?|miles?)\b",
            match_text,
            re.IGNORECASE,
        )
    )

    text_length_reasonable = 50 < len(text) < 50_000

    has_plss = bool(re.search(r"\b(?:Section|Township|Range)\b", match_text, re.IGNORECASE))

    # Non-ASCII ratio excluding common surveying symbols
    allowed_non_ascii = set("\u00b0\u2032\u2033\u2018\u2019\u201c\u201d\u2013\u2014")
    non_ascii_count = sum(1 for ch in text if ord(ch) > 127 and ch not in allowed_non_ascii)
    total_chars = max(len(text), 1)
    no_garbled_chars = (non_ascii_count / total_chars) < 0.05

    signals: dict[str, bool] = {
        "has_pob": has_pob,
        "has_bearing_calls": has_bearing_calls,
        "has_closure_language": has_closure_language,
        "has_distances": has_distances,
        "text_length_reasonable": text_length_reasonable,
        "has_plss": has_plss,
        "no_garbled_chars": no_garbled_chars,
    }

    weights: dict[str, float] = {
        "has_pob": 0.20,
        "has_bearing_calls": 0.20,
        "has_closure_language": 0.15,
        "has_distances": 0.15,
        "text_length_reasonable": 0.10,
        "has_plss": 0.10,
        "no_garbled_chars": 0.10,
    }

    confidence = sum(weights[k] for k, v in signals.items() if v)
    # Clamp to [0.0, 1.0] to be safe with floating point
    confidence = max(0.0, min(1.0, confidence))

    return confidence, signals


# ---------------------------------------------------------------------------
# Stage 3 normalization integrity guard
# ---------------------------------------------------------------------------

_NORM_GUARD_DEG = r"(?:°|º|deg(?:rees?)?\.?|decr(?:ees?)?\.?|(?<=\d)[Dd](?=[\s\d-]))"
_NORM_GUARD_MIN = r"(?:'|\u2018|\u2019|\u2032|`|min(?:utes?)?\.?|(?<=\d)[Mm](?=[\s\d-]))"
_NORM_GUARD_SEC = r'(?:"|\u201c|\u201d|\u2033|\'\'|sec(?:onds?)?\.?|(?<=\d)[Ss](?=[\s\d-]))'
# Possessive whitespace/punctuation quantifiers keep matching strictly O(n) on hostile input.
_NORM_GUARD_SEP = r"(?:\s*+,\s*+and\s++|\s*+,\s*+|\s*+-\s*+|\s++and\s++|\s*+)"
# Single-line-wrap separators permit Stage 3 line unwrapping across one newline without joining blank lines.
_NORM_GUARD_WRAP = r"(?:[ \t]*+(?:\r?\n[ \t]*+)?)"
_NORM_GUARD_WRAP_REQ = r"(?:[ \t]++(?:\r?\n[ \t]*+)?|\r?\n[ \t]*+)"
_NORM_GUARD_UNIT_SEP = r"(?:[ \t-]*+(?:\r?\n[ \t]*+)?)"
_NORM_GUARD_EW = r"(?P<ew>East|West|[EW])\b(?:\.(?!\w))?"
_NORM_GUARD_DIST_UNIT_LOOKAHEAD = (
    r"(?:u\.?s\.?\s+)?survey\s+(?:feet|foot|ft)|"
    r"engineer(?:'s)?\s+(?:chains?|links?)|"
    r"feet|foot|ft|inches?|poles?|rods?|perch(?:es)?|chains?|links?|varas?|"
    r"arpents?|toises?|furlongs?|met(?:er|re)s?|miles?|acres?|sq(?:uare|\.)?\s+(?:feet|foot|ft)"
)

_NORM_GUARD_BEARING_RE = re.compile(
    rf"\b(?:(?P<ns_word>[5S][oO0]uth|N[oO0]rth){_NORM_GUARD_WRAP_REQ}|(?P<ns_abbr>[NS])\.?{_NORM_GUARD_WRAP})"
    rf"(?:"
    rf"(?P<deg>\d{{1,2}}(?:\.\d{{1,6}})?)\s*+{_NORM_GUARD_DEG}"
    rf"(?:{_NORM_GUARD_SEP}"
    rf"(?:"
    rf"(?P<min1>\d{{1,2}})\s*+{_NORM_GUARD_MIN}"
    rf"(?:{_NORM_GUARD_SEP}(?P<sec1>\d{{1,2}}(?:\.\d{{1,6}})?)\s*+{_NORM_GUARD_SEC}?+)?"
    rf"|(?P<min2>\d{{1,2}})[ \t]++(?P<sec2>\d{{1,2}}(?:\.\d{{1,6}})?)(?:\s*+{_NORM_GUARD_SEC})?"
    rf"|(?P<sec_only>\d{{1,2}}(?:\.\d{{1,6}})?)\s*+{_NORM_GUARD_SEC}"
    rf"))?"
    rf"(?:\s*+,\s*+|\s*+){_NORM_GUARD_EW}"
    rf"|(?P<hdeg>\d{{1,2}})-(?P<hmin>\d{{1,2}})(?:-(?P<hsec>\d{{1,2}}(?:\.\d{{1,6}})?))?"
    rf"[ \t]*+(?P<hew>East|West|[EW])\b(?:\.(?!\w))?"
    rf"|(?P<sdeg>\d{{1,2}})[ \t]++(?P<smin>\d{{1,2}})[ \t]++(?P<ssec>\d{{1,2}}(?:\.\d{{1,6}})?)"
    rf"[ \t]++(?P<sew>East|West|[EW])\b(?:\.(?!\w))?"
    rf")",
    re.IGNORECASE,
)

_NORM_GUARD_AXIAL_CARDINAL = r"(?:n[o0]rth|[s5][o0]uth|ea[s5]t|we[s5]t)"
_NORM_GUARD_DUE_CARDINAL_RE = re.compile(
    rf"\bdue{_NORM_GUARD_WRAP_REQ}(?P<due_dir>{_NORM_GUARD_AXIAL_CARDINAL}|[NSEW])\b(?:\.(?!\w))?",
    re.IGNORECASE,
)

_NORM_GUARD_ANGLE_RE = re.compile(
    rf"(?<![A-Za-z0-9.])(?P<deg>\d{{1,3}})\s*+{_NORM_GUARD_DEG}"
    rf"(?:"
    rf"{_NORM_GUARD_SEP}(?P<min>\d{{1,2}})\s*+{_NORM_GUARD_MIN}"
    rf"(?:"
    rf"{_NORM_GUARD_SEP}(?P<sec>\d{{1,2}}(?:\.\d{{1,6}})?)\s*+{_NORM_GUARD_SEC}"
    rf"|[ \t]++(?P<sec_bare>\d{{1,2}}(?:\.\d{{1,6}})?)(?!\d|\.\d)"
    rf"(?!{_NORM_GUARD_UNIT_SEP}(?:{_NORM_GUARD_DIST_UNIT_LOOKAHEAD})\b)(?!\s*['\u2032\u2019])"
    rf")?"
    rf"|[ \t]++(?P<min2>\d{{1,2}})[ \t]++(?P<sec2>\d{{1,2}}(?:\.\d{{1,6}})?)(?!\d|\.\d)"
    rf"(?:\s*+{_NORM_GUARD_SEC}|(?!{_NORM_GUARD_UNIT_SEP}(?:{_NORM_GUARD_DIST_UNIT_LOOKAHEAD})\b)(?!\s*['\u2032\u2019]))"
    rf")",
    re.IGNORECASE,
)

_NORM_GUARD_DEG_ONLY_ANGLE_RE = re.compile(
    rf"(?:\b(?:delta(?:\s+angle)?|central\s+angle|interior\s+angle|deflection\s+angle|arc(?:\s+angle)?)\b|Δ)"
    rf"(?:(?:[ \t]*+of\b)?[ \t]*+[:=]{_NORM_GUARD_WRAP}|(?:{_NORM_GUARD_WRAP_REQ}of)?{_NORM_GUARD_WRAP_REQ})"
    rf"(?P<deg>\d{{1,3}}(?:\.\d{{1,6}})?)\s*+{_NORM_GUARD_DEG}",
    re.IGNORECASE,
)

_UNICODE_FRACTION_VALUES: dict[str, float] = {"¼": 0.25, "½": 0.5, "¾": 0.75}

_NORM_GUARD_DISTANCE_RE = re.compile(
    r"(?<![A-Za-z0-9./,])(?<!\d-)"
    r"(?:(?:(?P<whole>\d{1,12}(?:,\d{3})*)[ \t-]+)?(?P<num>\d{1,12})/(?P<den>\d{1,12})"
    r"|(?:(?P<uwhole>\d{1,12}(?:,\d{3})*)[ \t-]*+)?(?P<ufrac>[¼½¾])"
    r"|(?P<val>\d{1,12}(?:,\d{3})*(?:\.\d{1,8})?|\.\d{1,8}))"
    rf"\.?+{_NORM_GUARD_UNIT_SEP}"
    r"(?P<unit>(?:u\.?s\.?\s+)?survey\s+(?:feet|foot|ft)|"
    r"engineer(?:'s)?\s+(?:chains?|links?)|"
    r"feet|foot|ft|inches?|poles?|rods?|perch(?:es)?|chains?|links?|varas?|"
    r"arpents?|toises?|furlongs?|met(?:er|re)s?|miles?)"
    r"(?:\.(?!\w))?(?!\w|\.\w)",
    re.IGNORECASE,
)

_NORM_GUARD_FOOT_MARK_RE = re.compile(
    r"(?<![A-Za-z0-9./,])(?<!\d-)(?P<ftval>\d{1,9}(?:,\d{3})*(?:\.\d{1,6})?)['\u2032\u2019](?!['\u2032\u2019\w])"
)

_NORM_GUARD_UNITLESS_CURVE_DIM_RE = re.compile(
    rf"\b(?:(?:radius|arc\s+length|chord\s+length|arc|chord)"
    rf"(?:{_NORM_GUARD_WRAP_REQ}of\b)?(?:[ \t]*+[:=])?"
    rf"|(?<![A-Za-z])[RL][ \t]*+=){_NORM_GUARD_WRAP}"
    rf"(?P<cval>\d{{1,9}}(?:,\d{{3}})*(?:\.\d{{1,6}})?)(?!\d|\.\d|,\d)"
    rf"(?!\s*(?:°|º|deg|min|'|\"|\u2032|\u2033))",
    re.IGNORECASE,
)

_NORM_GUARD_AREA_RE = re.compile(
    r"(?<![A-Za-z0-9./,])(?<!\d-)"
    r"(?P<aval>\d{1,12}(?:,\d{3})*(?:\.\d{1,8})?|\.\d{1,8})"
    rf"\.?+{_NORM_GUARD_UNIT_SEP}"
    rf"(?P<aunit>acres?|ac\.?|sq\.{_NORM_GUARD_WRAP}ft\.?|"
    rf"sq(?:uare|\.)?{_NORM_GUARD_WRAP_REQ}(?:feet|foot|ft\.?))"
    r"(?:\.(?!\w))?(?!\w|\.\w)",
    re.IGNORECASE,
)

_NORM_GUARD_CURVE_CUE = r"(?:curv(?:e|ed|ing)|arc|turn(?:ing|ed)?)"
_NORM_GUARD_TURN_SIDE = r"(?:left|right(?!(?:\s*-\s*|\s+)of(?:\s*-\s*|\s+)way\b))"
_NORM_GUARD_CURVE_DIR_RE = re.compile(
    rf"\b{_NORM_GUARD_CURVE_CUE}\b[^.;]{{0,160}}?\b(?P<cdir>{_NORM_GUARD_TURN_SIDE})\b",
    re.IGNORECASE,
)

_NORM_GUARD_CARDINAL_WORD = rf"(?:{_NORM_GUARD_AXIAL_CARDINAL}|(?:north|south)(?:east|west))"
_NORM_GUARD_QUALIFIED_CARDINAL = rf"(?:{_NORM_GUARD_CARDINAL_WORD}(?:erly|wardly)|[NSEW]ly)"
_NORM_GUARD_CARDINAL_TOKEN = (
    rf"(?:{_NORM_GUARD_CARDINAL_WORD}(?:[ \t]*+-{_NORM_GUARD_WRAP}|\s++by\s++){_NORM_GUARD_CARDINAL_WORD}"
    rf"|{_NORM_GUARD_CARDINAL_WORD}|[NS][EW]|[NSEW])"
)
_NORM_GUARD_DIRECTION_WRAP = r"-[ \t]*+(?:\r\n?|\n)[ \t]*+"
_NORM_GUARD_DIRECTION_WRAP_RE = re.compile(_NORM_GUARD_DIRECTION_WRAP)
_NORM_GUARD_WRAPPED_WORD_RE = re.compile(
    rf"\b(?:[A-Za-z0-9]{{1,15}}{_NORM_GUARD_DIRECTION_WRAP})+[A-Za-z0-9]{{1,15}}\b"
)
_NORM_GUARD_COURSE_WORD_RE = re.compile(
    rf"{_NORM_GUARD_QUALIFIED_CARDINAL}|{_NORM_GUARD_CARDINAL_WORD}|[NS][EW]|{_NORM_GUARD_CURVE_CUE}|left|right",
    re.IGNORECASE,
)
_NORM_GUARD_CARDINAL_TAIL = rf"\.?{_NORM_GUARD_WRAP}(?:,{_NORM_GUARD_WRAP})?"
_NORM_GUARD_APPROXIMATION = (
    rf"(?:about|approx(?:imately)?\.?|nearly|roughly|circa"
    rf"|more{_NORM_GUARD_WRAP_REQ}or{_NORM_GUARD_WRAP_REQ}less){_NORM_GUARD_WRAP_REQ}"
)
_NORM_GUARD_DISTANCE_LEAD = (
    rf"(?:for{_NORM_GUARD_WRAP_REQ})?(?:{_NORM_GUARD_APPROXIMATION})?"
    rf"(?:(?:a|the){_NORM_GUARD_WRAP_REQ}(?:total|length|(?:measured{_NORM_GUARD_WRAP_REQ})?distance)"
    rf"(?:{_NORM_GUARD_WRAP_REQ}of\b)?{_NORM_GUARD_WRAP_REQ}(?:{_NORM_GUARD_APPROXIMATION})?)?"
)
_NORM_GUARD_MOVEMENT = r"(?:along|alg|continuing|partly|forming|parallel|between|on|in|upon|with)"
_NORM_GUARD_CURVE_TURN = (
    rf"{_NORM_GUARD_CURVE_CUE}\b\s*+(?:,\s*+)?"
    rf"(?:(?:to|towards?)\s++)?(?:the\s++)?{_NORM_GUARD_TURN_SIDE}\b"
)
# A decimal point can occur in the same course. Stop at a sentence or the next THENCE.
_NORM_GUARD_CURVE_MOVEMENT_RE = re.compile(
    rf"{_NORM_GUARD_CARDINAL_TAIL}(?:{_NORM_GUARD_CURVE_TURN}|"
    rf"(?:{_NORM_GUARD_MOVEMENT}|curving|turning|following|around)\b"
    rf"(?:(?!\bthence\b)[^.;]|\.(?=\d)){{0,160}}?\b{_NORM_GUARD_CURVE_TURN})",
    re.IGNORECASE,
)
_NORM_GUARD_CARDINAL_ONLY_RE = re.compile(
    rf"\b(?P<qualified>{_NORM_GUARD_QUALIFIED_CARDINAL})\b"
    # Bare compass words and initials also appear in addresses and lot labels.
    # Require a course cue and a following measurement or movement clause.
    r"|(?:\b(?:thence|proceeding|running)\b[ \t,:-]*+\s*+|(?:^|[;\n:,])[ \t]*+)"
    r"(?:[*•-][ \t]++)?(?:(?:\((?:\d+|[a-z])\)|(?:\d+|[a-z])[.)])\s*+)?"
    rf"(?P<bare>{_NORM_GUARD_CARDINAL_TOKEN})\b"
    rf"(?={_NORM_GUARD_CARDINAL_TAIL}(?:{_NORM_GUARD_DISTANCE_LEAD}(?:\d|\.\d)"
    rf"|(?:{_NORM_GUARD_MOVEMENT}|to|for|by)\b))"
    rf"|\b(?P<contextual>{_NORM_GUARD_CARDINAL_TOKEN})\b",
    re.IGNORECASE,
)
_NORM_GUARD_CARDINAL_MEASUREMENT_RE = re.compile(
    rf"{_NORM_GUARD_CARDINAL_TAIL}(?:{_NORM_GUARD_MOVEMENT}\b[^.;:\r\n]{{0,160}}?)?"
    rf"{_NORM_GUARD_DISTANCE_LEAD}(?:{_NORM_GUARD_DISTANCE_RE.pattern}|{_NORM_GUARD_FOOT_MARK_RE.pattern})",
    re.IGNORECASE,
)
_NORM_GUARD_CARDINAL_LABEL_RE = re.compile(
    r"(?<!\bthe )(?<!\bsaid )(?<!\bthis )(?<!\bthat )(?<!\bsame )"
    r"\b(?:lots?|blocks?|tracts?|parcels?|routes?|sections?|units?|pages?)\b"
    r"(?: (?:no\b\.?|number\b))?[ :#]*+$",
    re.IGNORECASE,
)
_NORM_GUARD_CARDINAL_ABBR = {
    "north": "n",
    "south": "s",
    "east": "e",
    "west": "w",
    "northeast": "ne",
    "northwest": "nw",
    "southeast": "se",
    "southwest": "sw",
}

_LEGAL_COURSE_CUE_RE = re.compile(r"\b(?:BEGINNING|COMMENCING|THENCE)\b", re.IGNORECASE)
_TRIAGE_BEGIN_RE = re.compile(r"\b(?:BEGINNING|COMMENCING|STARTING)\b", re.IGNORECASE)
_TRIAGE_COURSE_START_RE = re.compile(
    r"\bTHENCE\b|(?:^|[\n;:])\s*(?:\(\d+\)|\d+[.)])\s+",
    re.IGNORECASE,
)
_TRIAGE_RELATED_TO_BEFORE = re.compile(
    r"\b(?:parallel|perpendicular|tangent|radial|adjacent|next|contiguous|corner|"
    r"according|subject|not|right\s+angles?)\s+$",
    re.IGNORECASE,
)
_TRIAGE_TURN_TO_AFTER = re.compile(r"\s+the\s+(?:right|left)\b", re.IGNORECASE)
_TRIAGE_POB_EVIDENCE_RE = re.compile(
    # Match a destination or an appositive identifying it. A point named in a
    # clause such as "100 feet from the point of beginning" is a reference.
    r"(?P<return>(?:(?P<reentry>\b(?:returning|back)\s+)?\b(?P<direct>to|co)\s+"
    r"|\b(?:at|and)\s+|[,(]\s*(?:being\s+)?"
    r"|\b(?:which|that)\s+(?:(?:last[-\s]+mentioned\s+)?(?:point|corner|monument|pin|stake)\s+)?"
    r"(?:is|marks|identifies)\s+)"
    r"(?:(?:the|a)\s+)?(?:said\s+)?(?:first[-\s]+mentioned\s+|true\s+|remote\s+)?"
    r"(?:point\s+(?:(?:and|or)\s+place\s+)?of\s+beginning|place\s+of\s+beginning|"
    r"point\s+of\s+commencement|"
    # Check what "beginning [point/corner]" belongs to before treating it as a return.
    r"beginning(?:\s++(?:point|corner)\b)?+(?!\s++of\b(?!\s++this\s++(?:description|tract|parcel)\b))"
    r"|(?:[TR]\.?\s*)?P\.?\s*O\.?\s*B)\b"
    # An explicit start marker can still identify a curve or course within the boundary.
    r"(?!\.?\s++of\s++(?:(?:a|an|the|this|that|said|another)\s++)?"
    r"(?:(?:next|last|preceding|following|reverse|compound|circular|spiral|"
    r"transition|non[-\s]?tangent)\s++){0,2}(?:curve|course|arc|tangent)\b))"
    r"|(?P<destination>\b(?:to|co)\b)"
    rf"|\b(?P<offset>from|between|near|beyond|short\s+of|not|"
    rf"(?P<directional_offset>(?:{_NORM_GUARD_QUALIFIED_CARDINAL}|{_NORM_GUARD_CARDINAL_TOKEN})\s++of))\b",
    re.IGNORECASE,
)
_TRIAGE_TRAILING_RECITAL_RE = re.compile(
    r"(?:^|(?<=[.;:\n]))\s*"
    r"(?:UNDER\s+AND\s+SUBJECT\s+TO|TOGETHER\s+WITH|SUBJECT\s+TO|"
    r"BEING\s+(?:THE\s+SAME|KNOWN\s+AS|SHOWN\s+AND\s+DESIGNATED)|"
    r"(?:LESS\s+AND\s+|SAVING\s+AND\s+|ALSO\s+)?EXCEPT(?:ING)?(?:\s+THEREOUT|\s+THEREFROM|\s+HEREFROM)?|"
    r"FOR\s+INFORMATION(?:AL)?\s+PURPOSES\s+ONLY)\b",
    re.IGNORECASE,
)
_TRIAGE_NON_OPENER_PREV_RE = re.compile(
    r"\b(?:of|to|from|at|said|the|which|mentioned|true|remote|a|an)\s+$",
    re.IGNORECASE,
)
_TRIAGE_NON_OPENER_NEXT_RE = re.compile(r"\s+point\b", re.IGNORECASE)
_TRIAGE_TRACT_LABEL_RE = re.compile(
    r"^(Tract|Parcel|Lot|Schedule|Exhibit)\s+([A-Za-z0-9-]+)$",
    re.IGNORECASE,
)
_WIDTH_DEPTH_WIDTH_RE = re.compile(
    r"\b(?:in\s+width|width\s+or\s+breadth|front(?:age)?\s+(?:of|along|on))\b",
    re.IGNORECASE,
)
_WIDTH_DEPTH_DEPTH_RE = re.compile(
    r"\b(?:in\s+(?:length\s+(?:or|of)\s+)?depth|between\s+parallel\s+lines)\b",
    re.IGNORECASE,
)


def _is_width_and_depth_pair(boundary_calls: Sequence[Any], text: str = "") -> bool:
    """Return True when two straight calls express a complete width-and-depth rectangular lot."""
    if len(boundary_calls) != 2:
        return False
    if any(getattr(c, "curve_dir", None) or getattr(c, "radius_ft", None) for c in boundary_calls):
        return False
    call_text = " ".join(
        str(getattr(c, field, None) or "")
        for c in boundary_calls
        for field in ("along", "to", "notes")
    )
    combined = _unwrap_linebreaks(f"{call_text} {text}" if text else call_text)
    return bool(_WIDTH_DEPTH_WIDTH_RE.search(combined) and _WIDTH_DEPTH_DEPTH_RE.search(combined))


def _has_too_few_straight_boundary_calls(calls: Sequence[Any], text: str = "") -> bool:
    boundary = [c for c in calls if not getattr(c, "is_tie_in", False)]
    if _is_width_and_depth_pair(boundary, text=text):
        return False
    return len(boundary) < 3 and not any(
        getattr(c, "curve_dir", None) or getattr(c, "radius_ft", None) for c in boundary
    )


def _call_to_closes_at_pob(to_value: str | None) -> bool:
    """Return True when a call's parsed ``to`` field indicates closure back to POB."""
    if not to_value:
        return False
    unwrapped = _unwrap_linebreaks(to_value).strip()
    if not unwrapped:
        return False
    # mp_parse strips the destination's leading "to " from call.to.
    return _has_pob_return(f"to {unwrapped}")


def _has_pob_return(text: str) -> bool:
    """Find an explicit return or an endpoint identified as the starting point."""
    destination_seen = False
    offset_reference = False
    for match in _TRIAGE_POB_EVIDENCE_RE.finditer(text):
        if match.group("direct") or match.group("destination"):
            if _TRIAGE_RELATED_TO_BEFORE.search(text, max(0, match.start() - 48), match.start()):
                continue
            if match.group("direct") and (
                not destination_seen or (match.group("reentry") and not offset_reference)
            ):
                return True
            if not _TRIAGE_TURN_TO_AFTER.match(text, match.end()):
                destination_seen = True
        elif match.group("offset"):
            # "East of Main Street" can qualify the course before its destination.
            if destination_seen or not match.group("directional_offset"):
                offset_reference = True
        elif not offset_reference:
            return True
    return False


def _find_description_openers(text: str) -> list[int]:
    """Return character offsets where a BEGINNING/COMMENCING/STARTING description opens."""
    openers: list[int] = []
    for match in _TRIAGE_BEGIN_RE.finditer(text):
        prev = text[max(0, match.start() - 24) : match.start()]
        after = text[match.end() : match.end() + 16]
        if _TRIAGE_NON_OPENER_PREV_RE.search(prev) or _TRIAGE_NON_OPENER_NEXT_RE.match(after):
            continue
        openers.append(match.start())
    return openers


def _tract_label_pattern(label: str) -> re.Pattern[str] | None:
    match = _TRIAGE_TRACT_LABEL_RE.match(label.strip())
    if match is None:
        return None
    kind, ident = match.group(1), match.group(2)
    core = rf"{re.escape(kind)}(?:\s*(?:NO\.?|#|NUMBER))?\s*{re.escape(ident)}\b"
    not_recital = r"(?![ \t]*[:\-–—]?[ \t]*BEING\s+THE\s+SAME\b)"
    return re.compile(
        rf"(?:(?:^|(?<=[.\n;:]))[ \t*_#>]*{core}{not_recital}"
        rf"|\b{core}{not_recital}(?=[ \t]*[:\n]|[ \t]+(?:BEGINNING|COMMENCING|STARTING)\b))",
        re.IGNORECASE,
    )


def _split_tract_segments(dehyph: str, tracts: Sequence[Any]) -> list[str]:
    """Split de-hyphenated *dehyph* into one text segment per tract in *tracts*."""
    n = len(tracts)
    if n <= 1:
        return [dehyph] * n

    starts: list[int | None] = []
    search_from = 0
    for tract in tracts:
        label = str(getattr(tract, "label", "") or "")
        pat = _tract_label_pattern(label)
        hit = pat.search(dehyph, search_from) if pat is not None else None
        if hit is not None:
            starts.append(hit.start())
            search_from = hit.end()
        else:
            starts.append(None)

    if starts and starts[0] is None and all(pos is not None for pos in starts[1:]):
        starts[0] = 0

    if all(pos is not None for pos in starts):
        offsets = [pos for pos in starts if pos is not None]
        return [
            dehyph[offsets[i] : (offsets[i + 1] if i + 1 < n else len(dehyph))] for i in range(n)
        ]

    openers = _find_description_openers(dehyph)
    if len(openers) >= n:
        return [
            dehyph[openers[i] : (openers[i + 1] if i + 1 < n else len(dehyph))] for i in range(n)
        ]
    if openers:
        return [
            dehyph[openers[i] : (openers[i + 1] if i + 1 < len(openers) else len(dehyph))]
            if i < len(openers)
            else ""
            for i in range(n)
        ]
    return [""] * n


def _segment_has_pob_closure(segment: str, calls: Sequence[Any]) -> bool:
    """Return True if *segment* closes back to POB after its last boundary course start."""
    dehyph = _dehyphenate_linebreaks(segment)
    num_tie_ins = sum(1 for c in calls if getattr(c, "is_tie_in", False))

    for recital in _TRIAGE_TRAILING_RECITAL_RE.finditer(dehyph):
        prefix = dehyph[: recital.start()]
        prefix_courses = list(_TRIAGE_COURSE_START_RE.finditer(prefix))
        if len(prefix_courses) > num_tie_ins:
            tail = _unwrap_linebreaks(prefix[prefix_courses[-1].end() :])
            if _has_pob_return(tail):
                return True

    courses = list(_TRIAGE_COURSE_START_RE.finditer(dehyph))
    if not courses:
        return True
    if len(courses) <= num_tie_ins:
        return False
    tail_raw = dehyph[courses[-1].end() :]
    recital_in_tail = _TRIAGE_TRAILING_RECITAL_RE.search(tail_raw)
    if recital_in_tail is not None:
        tail_raw = tail_raw[: recital_in_tail.start()]
    return _has_pob_return(_unwrap_linebreaks(tail_raw))


def detect_triage_truncation_reason(
    legal_text: str,
    calls: Sequence[Any],
    tracts: Sequence[Any] = (),
    skipped_courses: Sequence[Any] = (),
) -> str | None:
    """Return a short truncation reason if a triaged page subset appears structurally incomplete.

    Uses structural signals only (zero calls, malformed skipped courses, fewer than three
    straight boundary calls without curves or width-and-depth phrasing, or a BEGINNING/THENCE
    description ending without a POB closure phrase) so valid deeds with cardinal-only bearings
    or historical recorded misclosures do not trigger false-positive full-PDF fallbacks.
    """
    if not calls:
        return "no_calls_parsed"
    if skipped_courses:
        return "skipped_courses_present"

    dehyph = _dehyphenate_linebreaks(legal_text)
    unwrapped = _unwrap_linebreaks(legal_text)

    if tracts:
        if any(getattr(tract, "skipped_courses", ()) for tract in tracts):
            return "skipped_courses_present"

        segments = _split_tract_segments(dehyph, tracts)
        for tract, segment in zip(tracts, segments, strict=True):
            kind = tract_kind(tract.tract_type)
            if not (is_boundary_tract(tract.tract_type) or kind == "exception"):
                continue
            if _has_too_few_straight_boundary_calls(tract.calls, text=segment):
                return "insufficient_boundary_calls"

        for tract, segment in zip(tracts, segments, strict=True):
            if not is_boundary_tract(tract.tract_type):
                continue
            boundary = [c for c in tract.calls if not getattr(c, "is_tie_in", False)]
            if _is_width_and_depth_pair(boundary, text=segment):
                continue
            if boundary and _call_to_closes_at_pob(getattr(boundary[-1], "to", None)):
                continue
            if segment:
                if _TRIAGE_BEGIN_RE.search(
                    _unwrap_linebreaks(segment)
                ) and not _segment_has_pob_closure(segment, tract.calls):
                    return "missing_pob_closure"
            elif _TRIAGE_BEGIN_RE.search(unwrapped):
                return "missing_pob_closure"
        return None

    if _has_too_few_straight_boundary_calls(calls, text=unwrapped):
        return "insufficient_boundary_calls"

    boundary = [c for c in calls if not getattr(c, "is_tie_in", False)]
    if _is_width_and_depth_pair(boundary, text=unwrapped):
        return None
    if boundary and _call_to_closes_at_pob(getattr(boundary[-1], "to", None)):
        return None
    if _TRIAGE_BEGIN_RE.search(unwrapped) and not _segment_has_pob_closure(dehyph, calls):
        return "missing_pob_closure"
    return None


def _bridge_located_page_gaps(located_pages: Sequence[int]) -> list[int]:
    """Bridge 1-page interior gaps between located non-cover legal pages (e.g. [3, 5] -> [3, 4, 5])."""
    ordered = sorted({p for p in located_pages if p >= 1})
    bridged: set[int] = set(ordered)
    non_cover = [p for p in ordered if p > 1]
    for prev_page, next_page in zip(non_cover, non_cover[1:], strict=False):
        if next_page - prev_page == 2:
            bridged.add(prev_page + 1)
    return sorted(bridged)


_NORM_GUARD_UNIT_CANONICAL: dict[str, str] = {
    "pole": "poles",
    "rod": "rods",
    "perch": "perches",
    "vara": "varas",
    "arpent": "arpents",
    "toise": "toises",
    "furlong": "furlongs",
    "meter": "meters",
    "metre": "meters",
    "metres": "meters",
    "mile": "miles",
}


def _canonicalize_unit(raw_unit: str) -> str:
    cleaned = " ".join(raw_unit.lower().replace(".", "").split())
    if cleaned.startswith(("engineer ", "engineer's ")):
        if cleaned.endswith(("chains", "chain")):
            return "engineer_chains"
        if cleaned.endswith(("links", "link")):
            return "engineer_links"
    if "survey" in cleaned and cleaned.endswith(("feet", "foot", "ft")):
        return "us_survey_feet"
    if cleaned.endswith(("feet", "foot", "ft")):
        return "feet"
    if cleaned in ("inch", "inches"):
        return "inches"
    if cleaned.endswith(("chains", "chain")):
        return "chains"
    if cleaned.endswith(("links", "link")):
        return "links"
    return _NORM_GUARD_UNIT_CANONICAL.get(cleaned, cleaned)


def _overlaps_sorted(
    start: int, end: int, sorted_spans: Sequence[tuple[int, int]], idx: int
) -> tuple[bool, int]:
    """Advance *idx* over *sorted_spans* and return ``(overlaps, new_idx)`` in amortized O(1)."""
    n = len(sorted_spans)
    while idx < n and sorted_spans[idx][1] <= start:
        idx += 1
    overlaps = idx < n and sorted_spans[idx][0] < end
    return overlaps, idx


def _canonical_ocr_direction(text: str) -> str:
    direction = " ".join(text.lower().replace("0", "o").replace("5", "s").split())
    return re.sub(r"\s*-\s*", "-", direction)


def _extract_bearing_signature(
    text: str,
) -> tuple[list[tuple[str, float, int, float, str]], list[tuple[int, int]]]:
    """Return ordered canonical DMS/due-cardinal bearings and their character spans."""
    entries: list[tuple[int, tuple[str, float, int, float, str], tuple[int, int]]] = []
    for match in _NORM_GUARD_BEARING_RE.finditer(text):
        ns_raw = match.group("ns_word") or match.group("ns_abbr") or ""
        ns = "N" if ns_raw[0].upper() == "N" else "S"
        if match.group("hdeg") is not None:
            ew = "E" if match.group("hew")[0].upper() == "E" else "W"
            deg = float(int(match.group("hdeg")))
            mins = int(match.group("hmin"))
            secs = float(match.group("hsec")) if match.group("hsec") is not None else 0.0
        elif match.group("sdeg") is not None:
            ew = "E" if match.group("sew")[0].upper() == "E" else "W"
            deg = float(int(match.group("sdeg")))
            mins = int(match.group("smin"))
            secs = float(match.group("ssec"))
        else:
            ew = "E" if match.group("ew")[0].upper() == "E" else "W"
            deg_val = float(match.group("deg"))
            if match.group("min1") is not None:
                deg = deg_val
                mins = int(match.group("min1"))
                secs = float(match.group("sec1")) if match.group("sec1") is not None else 0.0
            elif match.group("min2") is not None:
                deg = deg_val
                mins = int(match.group("min2"))
                secs = float(match.group("sec2"))
            elif match.group("sec_only") is not None:
                deg = deg_val
                mins = 0
                secs = float(match.group("sec_only"))
            else:
                deg = deg_val
                mins = 0
                secs = 0.0
        entries.append((match.start(), (ns, round(deg, 6), mins, round(secs, 4), ew), match.span()))

    for match in _NORM_GUARD_DUE_CARDINAL_RE.finditer(text):
        due_dir = _canonical_ocr_direction(match.group("due_dir"))[0].upper()
        entries.append((match.start(), ("DUE", 0.0, 0, 0.0, due_dir), match.span()))

    entries.sort(key=lambda item: item[0])
    out = [item[1] for item in entries]
    spans = [item[2] for item in entries]
    return out, spans


def _extract_standalone_angle_signature(
    text: str, excluded_spans: Sequence[tuple[int, int]]
) -> tuple[list[tuple[float, int, float]], list[tuple[int, int]]]:
    """Return ordered standalone DMS or degree-only curve angles and spans."""
    entries: list[tuple[int, tuple[float, int, float], tuple[int, int]]] = []
    idx = 0
    for match in _NORM_GUARD_ANGLE_RE.finditer(text):
        start, end = match.span()
        overlaps, idx = _overlaps_sorted(start, end, excluded_spans, idx)
        if overlaps:
            continue
        deg = float(int(match.group("deg")))
        if match.group("min") is not None:
            mins = int(match.group("min"))
            sec_raw = match.group("sec") or match.group("sec_bare")
            secs = float(sec_raw) if sec_raw is not None else 0.0
        else:
            mins = int(match.group("min2"))
            secs = float(match.group("sec2"))
        entries.append((start, (round(deg, 6), mins, round(secs, 4)), (start, end)))

    angle_spans_so_far = sorted([*excluded_spans, *(item[2] for item in entries)])
    deg_idx = 0
    for match in _NORM_GUARD_DEG_ONLY_ANGLE_RE.finditer(text):
        start, end = match.span("deg")[0], match.end()
        overlaps, deg_idx = _overlaps_sorted(start, end, angle_spans_so_far, deg_idx)
        if overlaps:
            continue
        entries.append((start, (round(float(match.group("deg")), 6), 0, 0.0), (start, end)))

    entries.sort(key=lambda item: item[0])
    return [item[1] for item in entries], [item[2] for item in entries]


def _extract_distance_signature(
    text: str, excluded_spans: Sequence[tuple[int, int]] = ()
) -> list[tuple[float, str]]:
    """Return ordered canonical ``(value, unit)`` distance and unitless-curve measurement tuples."""
    entries: list[tuple[int, tuple[float, str]]] = []
    dist_spans: list[tuple[int, int]] = []
    for match in _NORM_GUARD_DISTANCE_RE.finditer(text):
        try:
            if match.group("num") is not None:
                den = int(match.group("den"))
                if den == 0:
                    continue
                whole_raw = match.group("whole")
                whole = float(whole_raw.replace(",", "")) if whole_raw is not None else 0.0
                val = whole + (float(match.group("num")) / float(den))
            elif match.group("ufrac") is not None:
                uwhole_raw = match.group("uwhole")
                whole = float(uwhole_raw.replace(",", "")) if uwhole_raw is not None else 0.0
                val = whole + _UNICODE_FRACTION_VALUES[match.group("ufrac")]
            else:
                val = float(match.group("val").replace(",", ""))
        except (ValueError, OverflowError):
            continue
        unit = _canonicalize_unit(match.group("unit"))
        entries.append((match.start(), (round(val, 6), unit)))
        dist_spans.append(match.span())

    idx = 0
    for match in _NORM_GUARD_FOOT_MARK_RE.finditer(text):
        start, end = match.span()
        overlaps, idx = _overlaps_sorted(start, end, excluded_spans, idx)
        if overlaps:
            continue
        try:
            val = float(match.group("ftval").replace(",", ""))
        except (ValueError, OverflowError):
            continue
        entries.append((start, (round(val, 6), "feet")))
        dist_spans.append((start, end))

    all_excluded = sorted([*excluded_spans, *dist_spans])
    cidx = 0
    for match in _NORM_GUARD_UNITLESS_CURVE_DIM_RE.finditer(text):
        vstart, vend = match.span("cval")
        overlaps, cidx = _overlaps_sorted(vstart, vend, all_excluded, cidx)
        if overlaps:
            continue
        try:
            val = float(match.group("cval").replace(",", ""))
        except (ValueError, OverflowError):
            continue
        entries.append((vstart, (round(val, 6), "unitless_curve")))

    entries.sort(key=lambda item: item[0])
    return [item[1] for item in entries]


def _extract_area_signature(text: str) -> list[tuple[float, str]]:
    """Return ordered canonical ``(value, area_unit)`` stated-area tuples."""
    out: list[tuple[float, str]] = []
    for match in _NORM_GUARD_AREA_RE.finditer(text):
        try:
            val = float(match.group("aval").replace(",", ""))
        except (ValueError, OverflowError):
            continue
        raw_u = match.group("aunit").lower().replace(".", "")
        unit = "acres" if raw_u.startswith("ac") else "sq_ft"
        out.append((round(val, 6), unit))
    return out


def _extract_curve_direction_signature(text: str) -> list[str]:
    """Return ordered explicit curve directions (``left``/``right``) in curve clauses."""
    return [match.group("cdir").lower() for match in _NORM_GUARD_CURVE_DIR_RE.finditer(text)]


def _unwrap_normalization_directions(text: str) -> str:
    """Join wrapped compass and turn words without changing wrapped numbers or units."""

    def unwrap(match: re.Match[str]) -> str:
        wrapped = match.group()
        joined = _NORM_GUARD_DIRECTION_WRAP_RE.sub("", wrapped)
        return joined if _NORM_GUARD_COURSE_WORD_RE.fullmatch(joined) else wrapped

    return _NORM_GUARD_WRAPPED_WORD_RE.sub(unwrap, text)


def _extract_cardinal_direction_signature(
    text: str, excluded_spans: Sequence[tuple[int, int]]
) -> list[tuple[int, str, bool]]:
    """Return cardinal directions with their positions among measured bearings."""
    out: list[tuple[int, str, bool]] = []
    idx = 0
    for match in _NORM_GUARD_CARDINAL_ONLY_RE.finditer(text):
        group = match.lastgroup
        assert group is not None
        start, end = match.span(group)
        overlaps, idx = _overlaps_sorted(start, end, excluded_spans, idx)
        if overlaps:
            continue
        if group != "qualified":
            before = " ".join(text[max(0, start - 48) : start].split())
            if _NORM_GUARD_CARDINAL_LABEL_RE.search(before):
                continue
        curve_movement = _NORM_GUARD_CURVE_MOVEMENT_RE.match(text, end)
        if group == "contextual" and not (
            curve_movement or _NORM_GUARD_CARDINAL_MEASUREMENT_RE.match(text, end)
        ):
            continue
        raw_direction = _canonical_ocr_direction(match.group(group))
        if group == "qualified":
            raw_direction = re.sub(r"(?:wardly|erly|ly)$", "", raw_direction)
        direction = _NORM_GUARD_CARDINAL_ABBR.get(raw_direction, raw_direction)
        if curve_movement and group != "qualified" and len(direction) == 1:
            # The curve parser reads "South curving" as a compass cue but omits "S curving".
            direction = raw_direction
        # An axial course such as "North 100 feet" is read as due north;
        # "Northwardly 100 feet" supplies no exact bearing.
        out.append((idx, direction, group == "qualified" and len(direction) == 1))
    return out


def verify_normalization_integrity(
    source_text: str, normalized_text: str
) -> tuple[bool, list[str]]:
    """Verify Stage 3 normalization preserved every bearing, angle, distance, area, and curve dir.

    Stage 3 is a format-only rewrite (symbols, abbreviations, line unwrapping).
    Any reordering, omission, duplication, or numeric change in bearings,
    standalone angles, distance measurements, stated areas, curve directions,
    or cardinal-only directions indicates LLM copy drift and fails this check.
    """
    reasons: list[str] = []
    if source_text.strip() and not normalized_text.strip():
        return False, ["empty_normalized_output"]

    source_text = _unwrap_normalization_directions(source_text)
    normalized_text = _unwrap_normalization_directions(normalized_text)
    src_bearings, src_b_spans = _extract_bearing_signature(source_text)
    norm_bearings, norm_b_spans = _extract_bearing_signature(normalized_text)
    if src_bearings != norm_bearings:
        reasons.append(
            f"bearing_sequence_mismatch (source={len(src_bearings)}, "
            f"normalized={len(norm_bearings)})"
        )

    src_angles, src_a_spans = _extract_standalone_angle_signature(source_text, src_b_spans)
    norm_angles, norm_a_spans = _extract_standalone_angle_signature(normalized_text, norm_b_spans)
    if src_angles != norm_angles:
        reasons.append(
            f"angle_sequence_mismatch (source={len(src_angles)}, normalized={len(norm_angles)})"
        )

    src_excluded = sorted([*src_b_spans, *src_a_spans])
    norm_excluded = sorted([*norm_b_spans, *norm_a_spans])
    src_distances = _extract_distance_signature(source_text, src_excluded)
    norm_distances = _extract_distance_signature(normalized_text, norm_excluded)
    if src_distances != norm_distances:
        reasons.append(
            f"distance_sequence_mismatch (source={len(src_distances)}, "
            f"normalized={len(norm_distances)})"
        )

    src_areas = _extract_area_signature(source_text)
    norm_areas = _extract_area_signature(normalized_text)
    if src_areas != norm_areas:
        reasons.append(
            f"area_sequence_mismatch (source={len(src_areas)}, normalized={len(norm_areas)})"
        )

    src_curves = _extract_curve_direction_signature(source_text)
    norm_curves = _extract_curve_direction_signature(normalized_text)
    if src_curves != norm_curves:
        reasons.append(
            f"curve_direction_mismatch (source={len(src_curves)}, normalized={len(norm_curves)})"
        )

    src_cards = _extract_cardinal_direction_signature(source_text, src_b_spans)
    norm_cards = _extract_cardinal_direction_signature(normalized_text, norm_b_spans)
    if src_cards != norm_cards:
        reasons.append(
            f"cardinal_direction_mismatch (source={len(src_cards)}, normalized={len(norm_cards)})"
        )

    return not reasons, reasons


def has_legal_measurement_signals(text: str) -> bool:
    """Return True if *text* contains bearings or metes-and-bounds course distances.

    Requires at least one DMS/due-cardinal bearing OR a legal course cue
    (``BEGINNING`` / ``COMMENCING`` / ``THENCE``) with at least two distance
    measurements so a stray boilerplate distance on a cover page does not
    suppress all-page fallback.
    """
    bearings, b_spans = _extract_bearing_signature(text)
    if bearings:
        return True
    _, a_spans = _extract_standalone_angle_signature(text, b_spans)
    excluded = sorted([*b_spans, *a_spans])
    return (
        bool(_LEGAL_COURSE_CUE_RE.search(text))
        and len(_extract_distance_signature(text, excluded)) >= 2
    )


def parse_located_pages(
    raw_response: str, total_pages: int, *, allow_empty: bool = False
) -> list[int]:
    """Parse 1-based legal-description page numbers from JSON LLM output.

    Falls back to all pages ``1..total_pages`` whenever the response is
    malformed or non-list. When *allow_empty* is False (single-batch default),
    an empty or out-of-range page list also falls back to ``1..total_pages``;
    when *allow_empty* is True (multi-batch triage), an explicit valid empty
    list ``[]`` / ``{"pages": []}`` returns ``[]`` so non-legal batches are not
    expanded into all pages.
    """
    all_pages = list(range(1, total_pages + 1))
    cleaned = raw_response.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?[ \t]*\r?\n?", "", cleaned, flags=re.IGNORECASE)
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3].rstrip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        logger.warning(
            "Could not parse locate_legal_pages JSON; falling back to all pages",
            total_pages=total_pages,
        )
        return all_pages

    raw_pages: object = parsed.get("pages") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_pages, list):
        logger.warning(
            "locate_legal_pages returned unexpected payload; falling back to all pages",
            total_pages=total_pages,
        )
        return all_pages

    valid_items: list[int] = []
    invalid_count = 0
    for p in raw_pages:
        if isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= total_pages:
            valid_items.append(p)
        else:
            invalid_count += 1
    if invalid_count:
        logger.warning(
            "locate_legal_pages contained invalid/out-of-range page entries",
            invalid_count=invalid_count,
            total_pages=total_pages,
        )
    valid = sorted(set(valid_items))
    if not valid:
        if allow_empty and len(raw_pages) == 0:
            return []
        logger.warning(
            "locate_legal_pages returned no valid page numbers; falling back to all pages",
            total_pages=total_pages,
        )
        return all_pages
    return valid


# ---------------------------------------------------------------------------
# Prior-conveyance pattern compilation
# ---------------------------------------------------------------------------

# Lazy import guard: mp_models may not carry PRIOR_CONVEYANCE_SIGNALS on
# every installation, so fall back gracefully.
try:
    from mp_models import PRIOR_CONVEYANCE_SIGNALS as _SIGNALS
except ImportError:  # pragma: no cover
    _SIGNALS: list[str] = []  # type: ignore[no-redef]

_PRIOR_CONVEYANCE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(sig, re.IGNORECASE) for sig in _SIGNALS
]


# ---------------------------------------------------------------------------
# PDFProcessor class
# ---------------------------------------------------------------------------


class PDFProcessor:
    """Process PDF deeds and extract legal descriptions via LLM."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        provider: str | None = None,
        client: BaseLLMClient | None = None,
        cache: bool | None = None,
        cache_dir: Path | None = None,
        skip_llm_normalize: bool = True,
        triage_primary_pages: bool = False,
    ):
        """Initialize PDF processor with configurable LLM provider.

        Args:
            api_key: Optional API key override for the chosen provider
            provider: LLM provider name ("openai", "gemini", or "openrouter")
            client: Optional pre-constructed LLM client implementation
            cache: Enable/disable LLM response caching (default: True, env: METESPARSER_LLM_CACHE)
            cache_dir: Directory for cached responses (env: METESPARSER_CACHE_DIR)
            skip_llm_normalize: Bypass Stage 3 LLM normalization and rely on deterministic
                mp-parse normalization (default: True; pass False to run Stage 3 LLM normalization)
            triage_primary_pages: Opt-in flag to locate legal-description pages before primary OCR
        """
        self._configured_api_key = api_key
        self._audit_stage_records: list[LLMStageRecord] | None = None
        self.skip_llm_normalize = bool(skip_llm_normalize)
        self.triage_primary_pages = bool(triage_primary_pages)
        self.client = client or self._create_client(provider)
        # Default prompts directory: package-embedded prompts
        self.prompts_dir = Path(__file__).parent / "prompts"

        # Wrap client with caching if enabled
        cache_enabled = (
            cache
            if cache is not None
            else os.getenv("METESPARSER_LLM_CACHE", "true").lower() != "false"
        )
        if cache_enabled:
            resolved_cache_dir = cache_dir or Path(os.getenv("METESPARSER_CACHE_DIR", ".cache/llm"))
            self.client = self._cached_client_class()(
                self._unwrap_client(self.client), cache_dir=resolved_cache_dir
            )

    def _client_classes(self) -> tuple[Any, Any, Any]:
        """Return ``(OpenAIClient, GeminiClient, OpenRouterClient)`` classes."""
        return OpenAIClient, GeminiClient, OpenRouterClient

    def _cached_client_class(self) -> Any:
        """Return the ``CachedLLMClient`` wrapper class."""
        return CachedLLMClient

    def _provider_name_for(self, client: object) -> str:
        """Infer canonical provider name from an unwrapped client instance."""
        openai_cls, gemini_cls, openrouter_cls = self._client_classes()
        for candidate, name in (
            (openai_cls, "openai"),
            (gemini_cls, "gemini"),
            (openrouter_cls, "openrouter"),
        ):
            if isinstance(candidate, type) and isinstance(client, candidate):
                return name
        return "unknown"

    @staticmethod
    def _parse_prompt_yaml(prompt_name: str, prompt_text: str) -> dict[str, Any]:
        """Parse and validate a YAML prompt document as a mapping."""
        prompt_config = yaml.safe_load(prompt_text)
        if not isinstance(prompt_config, dict):
            raise ValueError(f"Prompt file '{prompt_name}' did not contain a mapping")
        return cast(dict[str, Any], prompt_config)

    def _load_prompt(self, prompt_name: str) -> dict[str, Any]:
        """Load a prompt from YAML file.

        Args:
            prompt_name: Name of prompt file (without .yaml extension)

        Returns:
            Dict with prompt configuration
        """
        prompt_file = f"{prompt_name}.yaml"
        candidate_paths = [
            self.prompts_dir / prompt_file,
            Path(__file__).parent / "prompts" / prompt_file,
        ]

        prompt_text: str | None = None
        for prompt_path in candidate_paths:
            if prompt_path.exists():
                prompt_text = prompt_path.read_text(encoding="utf-8")
                break

        if prompt_text is None:
            try:
                from importlib import resources

                packaged_prompt = resources.files("mp_ocr").joinpath("prompts", prompt_file)
                if packaged_prompt.is_file():
                    prompt_text = packaged_prompt.read_text(encoding="utf-8")
            except (ModuleNotFoundError, FileNotFoundError):
                prompt_text = None

        if prompt_text is None:
            raise FileNotFoundError(
                f"Prompt file not found for '{prompt_name}' in configured prompt locations"
            )

        return self._parse_prompt_yaml(prompt_name, prompt_text)

    def extract_text_from_pdf(self, pdf_path: str, *, audit: bool = False) -> str:
        """Extract all text from a PDF using the configured LLM provider."""
        self._audit_stage_records = [] if audit else None
        try:
            prompt_config = self._load_prompt("extract_text_from_pdf")
            system_prompt = prompt_config.get("system_prompt")
            user_prompt = prompt_config["user_prompt_template"]
            prompt_text = (
                f"{system_prompt}\n\n{user_prompt}"
                if isinstance(system_prompt, str) and system_prompt.strip()
                else user_prompt
            )
            response_mime_type = prompt_config.get("response_mime_type")
            response = self.client.generate_text_with_pdf(
                prompt_text, pdf_path, response_mime_type=response_mime_type
            )
        except Exception:
            if audit:
                self._audit_stage_records = None
            raise
        self._record_llm_stage("extract_text_from_pdf", prompt_text, response)
        return response

    def extract_legal_description(self, pdf_path: str, *, audit: bool = False) -> str:
        """Extract legal description from a deed PDF."""
        try:
            self._audit_stage_records = [] if audit else None
            document_text = (
                self.extract_text_from_pdf(pdf_path, audit=True)
                if audit
                else self.extract_text_from_pdf(pdf_path)
            )
            prompt_config = self._load_prompt("extract_legal_description")
            user_prompt = prompt_config["user_prompt_template"].replace(
                "{document_text}", document_text
            )
            combined_prompt = f"{prompt_config['system_prompt']}\n\n{user_prompt}"
            response = self.client.generate_text(combined_prompt)
        except Exception:
            self._audit_stage_records = None
            raise
        self._record_llm_stage("extract_legal_description", combined_prompt, response)
        return response

    def normalize_legal_description(
        self,
        legal_desc_text: str,
        *,
        audit: bool = False,
        skip_llm_normalize: bool | None = None,
    ) -> str:
        """Normalize and clean up legal description text.

        Honors ``self.skip_llm_normalize`` (default ``True``), returning
        *legal_desc_text* unchanged without an LLM call unless
        ``skip_llm_normalize=False`` is configured on the processor or passed
        as a per-call override.
        """
        if not audit:
            self._audit_stage_records = None
        elif (
            not self._audit_stage_records
            or self._audit_stage_records[-1].stage != "extract_legal_description"
        ):
            # Keep an active extract_legal_description -> normalize_legal_description
            # audited chain intact while resetting on repeated standalone calls.
            self._audit_stage_records = []

        effective_skip = (
            self.skip_llm_normalize if skip_llm_normalize is None else bool(skip_llm_normalize)
        )
        if effective_skip:
            return legal_desc_text

        try:
            prompt_config = self._load_prompt("normalize_text")
            user_prompt = prompt_config["user_prompt_template"].replace(
                "{legal_description_text}", legal_desc_text
            )
            combined_prompt = f"{prompt_config['system_prompt']}\n\n{user_prompt}"
            response = self.client.generate_text(combined_prompt)
        except Exception:
            if audit:
                self._audit_stage_records = None
            raise
        self._record_llm_stage("normalize_text", combined_prompt, response)
        ok, reasons = verify_normalization_integrity(legal_desc_text, response)
        if not ok:
            logger.warning(
                "Stage 3 normalization failed measurement integrity check; "
                "preserving Stage 2 legal description text",
                reasons=reasons,
            )
            return legal_desc_text
        return response

    @property
    def supports_images(self) -> bool:
        """Return True if the underlying client implements ``generate_text_with_images``."""
        inner = self._unwrap_client(self.client)
        return callable(getattr(inner, "generate_text_with_images", None))

    def _generate_text_with_images(
        self,
        prompt: str,
        image_paths: Sequence[str | Path],
        *,
        response_mime_type: str | None = None,
        label_images: bool = False,
    ) -> str:
        image_method = getattr(self.client, "generate_text_with_images", None)
        if not callable(image_method):
            raise NotImplementedError(
                f"{type(self.client).__name__} does not support generate_text_with_images"
            )
        kwargs: dict[str, Any] = {"response_mime_type": response_mime_type}
        if label_images:
            try:
                params = inspect.signature(image_method).parameters
            except (TypeError, ValueError):  # pragma: no cover - defensive for C callables
                pass
            else:
                accepts_var_kw = any(
                    p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
                )
                label_param = params.get("label_images")
                accepts_label = (
                    label_param is not None
                    and label_param.kind is not inspect.Parameter.POSITIONAL_ONLY
                )
                if accepts_var_kw or accepts_label:
                    kwargs["label_images"] = True
        return cast(str, image_method(prompt, image_paths, **kwargs))

    def locate_legal_description_pages(
        self,
        pdf_path: str,
        *,
        thumbnail_dpi: int = 100,
        thumbnail_max_dim: int = 900,
        max_pages_per_batch: int = 16,
        audit: bool = False,
    ) -> list[int]:
        """Identify 1-based page numbers in *pdf_path* containing legal descriptions.

        Returns all pages without an LLM call when the PDF has two or fewer pages.
        Renders and submits thumbnail batches per chunk so PDFs larger than
        ``DEFAULT_MAX_RENDER_PAGES`` still paginate cleanly.
        """
        total_pages = count_pdf_pages(pdf_path)
        if total_pages == 0:
            raise ValueError(f"PDF has no pages: {pdf_path}")

        self._audit_stage_records = [] if audit else None
        if total_pages <= 2:
            return list(range(1, total_pages + 1))

        batch_size = max(1, int(max_pages_per_batch))
        prompt_config = self._load_prompt("locate_legal_pages")
        system_prompt = prompt_config.get("system_prompt")
        response_mime_type = prompt_config.get("response_mime_type")

        try:
            located: list[int] = []
            with tempfile.TemporaryDirectory(prefix="mp_ocr_locate_") as tmpdir:
                for batch_start in range(0, total_pages, batch_size):
                    batch_pages = list(
                        range(batch_start + 1, min(batch_start + batch_size, total_pages) + 1)
                    )
                    batch = _resolve_preprocess_pdf_pages()(
                        pdf_path,
                        Path(tmpdir),
                        pages=batch_pages,
                        dpi=thumbnail_dpi,
                        strip_watermark=False,
                        crop_margins=False,
                        max_dim=thumbnail_max_dim,
                    )
                    if len(batch) != len(batch_pages):
                        raise RuntimeError(
                            f"Expected {len(batch_pages)} thumbnail PNG(s) for pages "
                            f"{batch_pages[0]}-{batch_pages[-1]}, got {len(batch)}"
                        )
                    batch_len = len(batch_pages)
                    user_prompt = prompt_config["user_prompt_template"].replace(
                        "{total_pages}", str(batch_len)
                    )
                    if batch_start > 0 or batch_len < total_pages:
                        user_prompt = (
                            f"{user_prompt}\n"
                            f"(Note: these {batch_len} images correspond to PDF pages "
                            f"{batch_pages[0]} through {batch_pages[-1]}; return positions "
                            f"1 through {batch_len} within this batch, ignoring printed headers.)"
                        )
                    combined_prompt = (
                        f"{system_prompt}\n\n{user_prompt}"
                        if isinstance(system_prompt, str) and system_prompt.strip()
                        else user_prompt
                    )
                    response = self._generate_text_with_images(
                        combined_prompt,
                        batch,
                        response_mime_type=response_mime_type,
                        label_images=True,
                    )
                    if audit:
                        self._record_llm_stage("locate_legal_pages", combined_prompt, response)
                    local_pages = parse_located_pages(response, batch_len, allow_empty=True)
                    located.extend(batch_start + p for p in local_pages)
        except Exception:
            if audit:
                self._audit_stage_records = None
            raise

        deduped = sorted(dict.fromkeys(located))
        if not deduped:
            logger.warning(
                "locate_legal_pages returned no pages across all batches; falling back to all pages",
                total_pages=total_pages,
            )
            return list(range(1, total_pages + 1))
        return deduped

    def extract_text_from_images(
        self,
        image_paths: Sequence[str | Path],
        *,
        audit: bool = False,
        stage_name: str = "extract_text_from_images",
        max_images_per_call: int = 16,
        max_bytes_per_call: int = 16 * 1024 * 1024,
        _append_audit: bool = False,
    ) -> str:
        """Extract all text from preprocessed deed page images using Stage 1 prompt."""
        items: list[str | Path] = list(_validate_image_paths(image_paths))
        if not audit:
            self._audit_stage_records = None
        elif not _append_audit or self._audit_stage_records is None:
            self._audit_stage_records = []

        prompt_config = self._load_prompt("extract_text_from_pdf")
        system_prompt = prompt_config.get("system_prompt")
        user_prompt = prompt_config["user_prompt_template"]
        prompt_text = (
            f"{system_prompt}\n\n{user_prompt}"
            if isinstance(system_prompt, str) and system_prompt.strip()
            else user_prompt
        )
        response_mime_type = prompt_config.get("response_mime_type")
        batch_size = max(1, int(max_images_per_call))
        byte_budget = max(1, int(max_bytes_per_call))

        batches: list[list[str | Path]] = []
        current_batch: list[str | Path] = []
        current_bytes = 0
        for item in items:
            try:
                item_size = Path(item).stat().st_size
            except OSError:
                item_size = 0
            if current_batch and (
                len(current_batch) >= batch_size or current_bytes + item_size > byte_budget
            ):
                batches.append(current_batch)
                current_batch = []
                current_bytes = 0
            current_batch.append(item)
            current_bytes += item_size
        if current_batch:
            batches.append(current_batch)

        try:
            if len(batches) <= 1:
                response = self._generate_text_with_images(
                    prompt_text,
                    batches[0] if batches else items,
                    response_mime_type=response_mime_type,
                )
                if audit:
                    self._record_llm_stage(stage_name, prompt_text, response)
                return response

            chunks: list[str] = []
            for batch in batches:
                chunk = self._generate_text_with_images(
                    prompt_text, batch, response_mime_type=response_mime_type
                )
                if audit:
                    self._record_llm_stage(stage_name, prompt_text, chunk)
                if chunk:
                    chunks.append(chunk)
            return "\n\n".join(chunks)
        except Exception:
            if audit:
                self._audit_stage_records = None
            raise

    def pop_audit_stage_records(self) -> list[LLMStageRecord]:
        """Return and clear collected audit stage records on this processor."""
        stages = list(self._audit_stage_records or [])
        self._audit_stage_records = None
        return stages

    def extract_legal_description_from_images(
        self,
        pdf_path: str,
        *,
        pages: Sequence[int] | None = None,
        dpi: int = 300,
        strip_watermark: bool = True,
        crop_margins: bool = True,
        max_dim: int = 2200,
        audit: bool = False,
        stage_prefix: str = "escalation_",
        locator_processor: PDFProcessor | None = None,
        rendered_by_page: dict[int, Path] | None = None,
        work_dir: Path | None = None,
        skip_llm_normalize: bool | None = None,
        _skip_norm_if_no_signals: bool = False,
    ) -> tuple[str, str, list[int]]:
        """Run a blind 2-stage extraction by default, or 3-stage when ``skip_llm_normalize=False``, on preprocessed high-DPI legal-page PNGs.

        Returns ``(legal_desc_text, normalized_text, resolved_pages)``. Never
        receives closure errors or prior extraction guesses, and preserves any
        pre-existing audit records on *locator_processor* without stealing them.
        """
        if rendered_by_page is not None and work_dir is None:
            raise ValueError("work_dir is required when rendered_by_page is provided")

        effective_skip_norm = (
            self.skip_llm_normalize if skip_llm_normalize is None else bool(skip_llm_normalize)
        )
        collected_stages: list[LLMStageRecord] | None = [] if audit else None
        self._audit_stage_records = None

        try:
            total_pages = count_pdf_pages(pdf_path)
            if total_pages == 0:
                raise ValueError(f"PDF has no pages: {pdf_path}")

            if pages is not None:
                resolved_pages = validate_pdf_pages(pages, total_pages)
            else:
                locator = locator_processor or self
                prev_locator_records = locator._audit_stage_records
                try:
                    resolved_pages = _bridge_located_page_gaps(
                        locator.locate_legal_description_pages(pdf_path, audit=audit)
                    )
                    if audit and collected_stages is not None and locator._audit_stage_records:
                        collected_stages.extend(locator._audit_stage_records)
                finally:
                    locator._audit_stage_records = prev_locator_records

            self._audit_stage_records = collected_stages

            owned_tmpdir: tempfile.TemporaryDirectory[str] | None = (
                tempfile.TemporaryDirectory(prefix="mp_ocr_escalate_") if work_dir is None else None
            )
            try:
                active_dir = Path(owned_tmpdir.name) if owned_tmpdir is not None else Path(work_dir)  # type: ignore[arg-type]
                page_cache: dict[int, Path] = (
                    rendered_by_page if rendered_by_page is not None else {}
                )

                def _get_page_pngs(target_pages: list[int]) -> list[Path]:
                    missing = [p for p in target_pages if p not in page_cache]
                    if missing:
                        new_pngs = _resolve_preprocess_pdf_pages()(
                            pdf_path,
                            active_dir,
                            pages=missing,
                            dpi=dpi,
                            strip_watermark=strip_watermark,
                            crop_margins=crop_margins,
                            max_dim=max_dim,
                        )
                        if len(new_pngs) != len(missing):
                            raise RuntimeError(
                                f"Expected {len(missing)} preprocessed PNG(s) for pages "
                                f"{missing}, got {len(new_pngs)}"
                            )
                        for page_num, png_path in zip(missing, new_pngs, strict=True):
                            page_cache[page_num] = png_path
                    return [page_cache[p] for p in target_pages]

                def _run_on_pages(
                    target_pages: list[int],
                    prefix: str,
                    *,
                    skip_norm_if_no_signals: bool = False,
                ) -> tuple[str, str]:
                    clean_pngs = _get_page_pngs(target_pages)
                    raw_text = self.extract_text_from_images(
                        clean_pngs,
                        audit=audit,
                        stage_name=f"{prefix}extract_text_from_images",
                        _append_audit=True,
                    )

                    s2_config = self._load_prompt("extract_legal_description")
                    s2_user = s2_config["user_prompt_template"].replace("{document_text}", raw_text)
                    s2_prompt = f"{s2_config['system_prompt']}\n\n{s2_user}"
                    legal_text = self.client.generate_text(s2_prompt)
                    if audit:
                        self._record_llm_stage(
                            f"{prefix}extract_legal_description", s2_prompt, legal_text
                        )

                    if effective_skip_norm or (
                        skip_norm_if_no_signals and not has_legal_measurement_signals(legal_text)
                    ):
                        return legal_text, legal_text

                    s3_config = self._load_prompt("normalize_text")
                    s3_user = s3_config["user_prompt_template"].replace(
                        "{legal_description_text}", legal_text
                    )
                    s3_prompt = f"{s3_config['system_prompt']}\n\n{s3_user}"
                    raw_norm = self.client.generate_text(s3_prompt)
                    if audit:
                        self._record_llm_stage(f"{prefix}normalize_text", s3_prompt, raw_norm)

                    ok, reasons = verify_normalization_integrity(legal_text, raw_norm)
                    if not ok:
                        logger.warning(
                            "Escalation Stage 3 normalization failed measurement integrity check; "
                            "preserving Stage 2 legal description text",
                            reasons=reasons,
                        )
                        return legal_text, legal_text
                    return legal_text, raw_norm

                can_fallback = pages is None and len(resolved_pages) < total_pages
                legal_desc_text, normalized_text = _run_on_pages(
                    resolved_pages,
                    stage_prefix,
                    skip_norm_if_no_signals=can_fallback or _skip_norm_if_no_signals,
                )
                if can_fallback and not has_legal_measurement_signals(legal_desc_text):
                    all_pages = list(range(1, total_pages + 1))
                    logger.warning(
                        "Escalation on located pages produced no legal measurements; "
                        "retrying across all PDF pages",
                        located_pages=resolved_pages,
                        total_pages=total_pages,
                    )
                    legal_desc_text, normalized_text = _run_on_pages(
                        all_pages, f"{stage_prefix}fallback_"
                    )
                    resolved_pages = all_pages
            finally:
                if owned_tmpdir is not None:
                    owned_tmpdir.cleanup()
        except Exception:
            if audit:
                self._audit_stage_records = None
            raise

        return legal_desc_text, normalized_text, resolved_pages

    def extract_primary_legal_text_with_triage(
        self,
        pdf_path: str,
        *,
        audit: bool = False,
        triage_min_pages: int = 3,
        render_dpi: int = 200,
        skip_llm_normalize: bool | None = None,
    ) -> tuple[str, str, list[int]]:
        """Locate legal-description pages on multi-page PDFs before primary extraction.

        Always retains page 1 so deed metadata (grantor, grantee, recording info)
        on the cover page is preserved, and automatically falls back to full-PDF
        extraction when all pages are needed or triaged text lacks measurement signals.
        """
        validated_dpi = validate_render_dpi(render_dpi, name="render_dpi")
        effective_skip_norm = (
            self.skip_llm_normalize if skip_llm_normalize is None else bool(skip_llm_normalize)
        )
        total_pages = count_pdf_pages(pdf_path)
        if total_pages == 0:
            raise ValueError(f"PDF has no pages: {pdf_path}")

        all_pages = list(range(1, total_pages + 1))

        def _run_full_pdf(
            prior_stages: list[LLMStageRecord] | None = None,
        ) -> tuple[str, str, list[int]]:
            legal_text = self.extract_legal_description(pdf_path, audit=audit)
            if effective_skip_norm:
                norm_text = legal_text
            else:
                norm_text = _call_with_supported_kwargs(
                    self.normalize_legal_description,
                    legal_text,
                    audit=audit,
                    skip_llm_normalize=effective_skip_norm,
                )
            if audit and prior_stages:
                current = list(self._audit_stage_records or [])
                self._audit_stage_records = [*prior_stages, *current]
            return legal_text, norm_text, all_pages

        if total_pages < triage_min_pages:
            return _run_full_pdf()

        if not self.supports_images:
            logger.warning(
                "Primary page triage skipped because client does not support image inputs; using full-PDF extraction",
                total_pages=total_pages,
            )
            return _run_full_pdf()

        located_pages = self.locate_legal_description_pages(pdf_path, audit=audit)
        locator_stages = self.pop_audit_stage_records() if audit else []
        target_pages = sorted({1, *_bridge_located_page_gaps(located_pages)})
        if len(target_pages) >= total_pages:
            return _run_full_pdf(prior_stages=locator_stages)

        legal_text, norm_text, resolved_pages = self.extract_legal_description_from_images(
            pdf_path,
            pages=target_pages,
            dpi=validated_dpi,
            strip_watermark=False,
            crop_margins=False,
            audit=audit,
            stage_prefix="triage_",
            skip_llm_normalize=effective_skip_norm,
            _skip_norm_if_no_signals=True,
        )
        triage_stages = self.pop_audit_stage_records() if audit else []
        combined_stages = [*locator_stages, *triage_stages]

        if not has_legal_measurement_signals(legal_text):
            logger.warning(
                "Triaged pages produced no legal measurements; falling back to full-PDF extraction",
                triaged_pages=resolved_pages,
                total_pages=total_pages,
            )
            return _run_full_pdf(prior_stages=combined_stages)

        if audit:
            self._audit_stage_records = combined_stages
        return legal_text, norm_text, resolved_pages

    def _record_llm_stage(self, stage: str, prompt: str, response: str) -> None:
        """Capture provenance only while an audited caller has enabled collection."""
        if self._audit_stage_records is None:
            return
        inner = self._unwrap_client(self.client)
        provider = self._provider_name_for(inner)
        requested_model = self.model_name
        model = response.model if isinstance(response, _ResponseText) else requested_model
        self._audit_stage_records.append(
            LLMStageRecord(
                stage=stage,
                prompt=prompt,
                prompt_sha256=sha256(prompt.encode("utf-8")).hexdigest(),
                response=response,
                response_sha256=sha256(response.encode("utf-8")).hexdigest(),
                provider=provider,
                model=model or "unknown",
                requested_model=requested_model,
            )
        )

    def extract_calls_ai(self, legal_desc_text: str) -> list[dict[str, Any]]:
        """Extract calls using the configured LLM (experimental)."""
        prompt_config = self._load_prompt("extract_calls")

        user_prompt = prompt_config["user_prompt_template"].replace(
            "{legal_description_text}", legal_desc_text
        )
        combined_prompt = f"{prompt_config['system_prompt']}\n\n{user_prompt}"

        raw_response = self.client.generate_text(
            combined_prompt, response_mime_type="application/json"
        )

        try:
            payload = raw_response or "{}"
            fenced = re.fullmatch(
                r"\x60{3}(?:json)?[ \t]*\r?\n(.*?)\r?\n\x60{3}",
                payload.strip(),
                re.IGNORECASE | re.DOTALL,
            )
            result = json.loads(fenced.group(1) if fenced else payload)
        except json.JSONDecodeError as exc:  # pragma: no cover - defensive
            raise ValueError("LLM returned invalid JSON when extracting calls") from exc

        if not isinstance(result, dict):
            raise ValueError("LLM returned a non-object JSON payload for calls extraction")

        calls = result.get("calls", [])
        if not isinstance(calls, list):
            raise ValueError("LLM returned malformed calls payload (expected list)")

        return cast(list[dict[str, Any]], calls)

    # -- Audit helpers ----------------------------------------------------------

    def _build_audit_context(
        self,
        *,
        pdf_path: str,
        legal_desc_text: str,
        normalized_text: str,
        distance_unit: str,
        parser_version: str = "unknown",
        llm_stages: Sequence[LLMStageRecord] | None = None,
        skip_llm_normalize: bool | None = None,
    ) -> Any:
        """Build an ``AuditContext`` populated with run metadata and extraction record.

        Args:
            pdf_path: Path to the source PDF.
            legal_desc_text: Raw LLM-extracted legal description text.
            normalized_text: Normalised legal description text.
            distance_unit: Resolved distance unit string.
            parser_version: Caller-provided version string (e.g. ``metesparser.__version__``).
            llm_stages: Optional explicit stage records (defaults to collected processor stages).
            skip_llm_normalize: Optional explicit override for recorded Stage 3 bypass provenance;
                when omitted, inferred from *llm_stages* before falling back to
                ``self.skip_llm_normalize``.
        """
        from mp_models import AuditContext, ExtractionRecord, RunMetadata

        stages = (
            list(llm_stages) if llm_stages is not None else list(self._audit_stage_records or [])
        )
        if skip_llm_normalize is not None:
            effective_skip_norm = bool(skip_llm_normalize)
        elif any(stage.stage.endswith("normalize_text") for stage in stages):
            effective_skip_norm = False
        elif any(stage.stage.endswith("extract_legal_description") for stage in stages):
            effective_skip_norm = True
        else:
            effective_skip_norm = self.skip_llm_normalize

        inner = self._unwrap_client(self.client)
        llm_provider = self._provider_name_for(inner)
        llm_model = self._get_model_name()
        prompt_hash = self._compute_prompt_hash(
            "extract_legal_description" if effective_skip_norm else "normalize_text"
        )
        log_level = os.getenv("METESPARSER_LOG_LEVEL") or os.getenv("LOG_LEVEL") or "INFO"
        cached_cls = self._cached_client_class()
        cache_enabled = isinstance(cached_cls, type) and isinstance(self.client, cached_cls)

        config: dict[str, float | str | bool] = {
            "closure_tolerance_ft": 0.01,
            "distance_unit": distance_unit,
            "log_level": log_level,
            "skip_llm_normalize": effective_skip_norm,
        }
        if self.triage_primary_pages:
            config["triage_primary_pages"] = True

        run_metadata = RunMetadata(
            parser_version=parser_version,
            llm_provider=llm_provider,
            llm_model=llm_model,
            prompt_hash=prompt_hash,
            timestamp_utc=datetime.now(UTC),
            source_pdf=Path(pdf_path).name,
            cache_enabled=cache_enabled,
            config=config,
        )

        ctx = AuditContext(run_metadata=run_metadata)

        llm_confidence, confidence_signals = compute_llm_confidence(normalized_text)

        ctx.extraction_record = ExtractionRecord(
            raw_llm_response=legal_desc_text,
            normalized_text=normalized_text,
            llm_confidence=llm_confidence,
            confidence_signals=confidence_signals,
            llm_stages=stages,
        )
        self._audit_stage_records = None

        return ctx

    @property
    def model_name(self) -> str | None:
        """Return the LLM model name from the underlying client, if available."""
        inner = self._unwrap_client(self.client)
        for candidate in (self.client, inner):
            model: object = getattr(candidate, "model", None)
            if isinstance(model, str) and model:
                return model
            wrapped: object = getattr(candidate, "model_name", None)
            if isinstance(wrapped, str) and wrapped:
                return wrapped
        return None

    def _get_model_name(self) -> str:
        """Return the LLM model name from the underlying client."""
        return self.model_name or "unknown"

    def _compute_prompt_hash(self, prompt_name: str) -> str:
        """Return SHA-256 hex digest of a prompt template's content."""
        try:
            prompt_config = self._load_prompt(prompt_name)
            content = yaml.dump(prompt_config, sort_keys=True)
            return hashlib.sha256(content.encode()).hexdigest()
        except FileNotFoundError:
            return "unknown"

    @staticmethod
    def _unwrap_client(client: BaseLLMClient) -> BaseLLMClient:
        """Unwrap already-cached client layers to avoid double-wrapping."""
        return _unwrap_client_chain(client)

    def _create_client(self, provider: str | None) -> BaseLLMClient:
        provider_name = (provider or os.getenv("METESPARSER_LLM_PROVIDER") or "openai").lower()
        openai_cls, gemini_cls, openrouter_cls = self._client_classes()

        try:
            if provider_name == "openai":
                return cast(BaseLLMClient, openai_cls(api_key=self._configured_api_key))
            if provider_name == "gemini":
                return cast(BaseLLMClient, gemini_cls(api_key=self._configured_api_key))
            if provider_name == "openrouter":
                openrouter_kwargs: dict[str, Any] = {"api_key": self._configured_api_key}
                if or_model := (os.getenv("OPENROUTER_MODEL") or "").strip():
                    openrouter_kwargs["model"] = or_model
                if "OPENROUTER_FALLBACK_MODEL" in os.environ:
                    or_fallback = os.environ["OPENROUTER_FALLBACK_MODEL"].strip()
                    if not or_fallback or or_fallback.lower() in {"none", "off", "disabled"}:
                        openrouter_kwargs["fallback_model"] = None
                    else:
                        openrouter_kwargs["fallback_model"] = or_fallback
                if or_pdf_engine := (os.getenv("OPENROUTER_PDF_ENGINE") or "").strip():
                    openrouter_kwargs["pdf_engine"] = or_pdf_engine
                if "OPENROUTER_REASONING_EFFORT" in os.environ:
                    or_effort = os.environ["OPENROUTER_REASONING_EFFORT"].strip()
                    if not or_effort or or_effort.lower() in {"off", "disabled"}:
                        openrouter_kwargs["reasoning_effort"] = None
                    else:
                        openrouter_kwargs["reasoning_effort"] = or_effort
                return cast(BaseLLMClient, openrouter_cls(**openrouter_kwargs))
        except LLMClientError as exc:
            raise ValueError(str(exc)) from exc

        raise ValueError(
            f"Unsupported LLM provider '{provider_name}'. Choose from: openai, gemini, openrouter."
        )

    def check_prior_conveyance(self, text: str) -> list[str]:
        """Return matched prior conveyance patterns in the given text."""
        return [p.pattern for p in _PRIOR_CONVEYANCE_PATTERNS if p.search(text)]
