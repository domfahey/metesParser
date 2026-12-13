"""Track original character ranges through deterministic text edits."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import SupportsIndex

_Origin = tuple[int, int] | None


class _SourceText(str):
    """Working text with original ranges for normalized characters.

    Inserted field separators have no range. They separate source wording that
    the parser keeps on either side of an omitted measurement or record call.
    """

    source: str
    origins: tuple[_Origin, ...]

    def __new__(
        cls, text: str, source: str | None = None, origins: Sequence[_Origin] | None = None
    ) -> _SourceText:
        result = super().__new__(cls, text)
        result.source = text if source is None else source
        result.origins = (
            tuple((i, i + 1) for i in range(len(text))) if origins is None else tuple(origins)
        )
        return result

    def __getitem__(self, key: SupportsIndex | slice) -> str:
        value = super().__getitem__(key)
        if isinstance(key, slice):
            return _SourceText(value, self.source, self.origins[key])
        return value

    def __add__(self, other: str, /) -> _SourceText:
        origins = other.origins if isinstance(other, _SourceText) else (None,) * len(other)
        return _SourceText(super().__add__(other), self.source, self.origins + origins)

    def __radd__(self, other: str, /) -> _SourceText:
        return _SourceText(other + str(self), self.source, (None,) * len(other) + self.origins)

    def lstrip(self, chars: str | None = None, /) -> str:
        return self[len(self) - len(super().lstrip(chars)) :]

    def rstrip(self, chars: str | None = None, /) -> str:
        return self[: len(super().rstrip(chars))]

    def strip(self, chars: str | None = None, /) -> str:
        return self.lstrip(chars).rstrip(chars)

    def excerpt(self) -> str:
        """The contiguous source excerpt enclosing all ranges in this span."""
        origins = [origin for origin in self.origins if origin is not None]
        if not origins:
            return ""
        return self.source[min(start for start, _ in origins) : max(end for _, end in origins)]

    def wording(self) -> str:
        """Original wording of the kept spans, separated by the parser's inserted spaces."""
        pieces = []
        start = end = None
        for char, origin in zip(str(self), self.origins, strict=True):
            if origin is None:
                if start is not None:
                    pieces.append(self.source[start:end])
                    start = end = None
                pieces.append(char)
                continue
            left, right = origin
            if start is None:
                start, end = origin
            elif left < start:
                pieces.append(self.source[start:end])
                start, end = origin
            else:
                end = max(end or 0, right)
        if start is not None:
            pieces.append(self.source[start:end])
        return "".join(pieces).strip()

    def substitute(self, start: int, end: int, replacement: str) -> tuple[_Origin, ...]:
        """Carry the changed portion's source range over a normalization edit."""
        if isinstance(replacement, _SourceText):
            return replacement.origins
        old = super().__getitem__(slice(start, end))
        if old == replacement:
            return self.origins[start:end]
        if not replacement:
            return ()
        if replacement.isspace() and None in self.origins[start:end]:
            return (None,) * len(replacement)
        # If a replacement has an unchanged edge, keep those characters' narrower
        # ranges. For example, the distance after a generated "due North" is kept.
        prefix = 0
        limit = min(len(old), len(replacement))
        while prefix < limit and old[prefix] == replacement[prefix]:
            prefix += 1
        suffix = 0
        while suffix < limit - prefix and old[-suffix - 1] == replacement[-suffix - 1]:
            suffix += 1
        edited = [origin for origin in self.origins[start + prefix : end - suffix] if origin]
        origin = (
            (min(left for left, _ in edited), max(right for _, right in edited)) if edited else None
        )
        return (
            self.origins[start : start + prefix]
            + (origin,) * (len(replacement) - prefix - suffix)
            + self.origins[end - suffix : end]
        )


def _sub(
    pattern: str | re.Pattern[str],
    replacement: str | Callable[[re.Match[str]], str],
    text: str,
    *,
    flags: int = 0,
) -> str:
    """Regex substitution which retains source ranges when applied to tracked text."""
    if not isinstance(text, _SourceText):
        return re.sub(pattern, replacement, text, flags=flags)
    plain = str(text)
    parts: list[str] = []
    origins: list[_Origin] = []
    cursor = 0
    for match in re.finditer(pattern, text, flags=flags):
        value = replacement(match) if callable(replacement) else match.expand(replacement)
        parts.extend((plain[cursor : match.start()], str(value)))
        origins.extend(text.origins[cursor : match.start()])
        origins.extend(text.substitute(match.start(), match.end(), value))
        cursor = match.end()
    if not parts:
        return text
    parts.append(plain[cursor:])
    origins.extend(text.origins[cursor:])
    return _SourceText("".join(parts), text.source, origins)


def _verbatim_wording(text: str) -> str:
    return text.wording() if isinstance(text, _SourceText) else text


def _source_excerpt(text: str, *, fallback: str | None = None) -> str:
    if isinstance(text, _SourceText):
        return text.excerpt() or text.source
    return text if fallback is None or text in fallback else fallback


def _split(pattern: re.Pattern[str], text: str) -> list[str]:
    """Split at a separator regex without capturing groups, keeping source ranges."""
    if not isinstance(text, _SourceText):
        return pattern.split(text)
    parts = []
    start = 0
    for match in pattern.finditer(text):
        parts.append(text[start : match.start()])
        start = match.end()
    parts.append(text[start:])
    return parts


def _join(separator: str, parts: Sequence[str]) -> str:
    joined = separator.join(parts)
    tracked = next((part for part in parts if isinstance(part, _SourceText)), None)
    if tracked is None:
        return joined
    origins: list[_Origin] = []
    for index, part in enumerate(parts):
        if index:
            origins.extend((None,) * len(separator))
        origins.extend(part.origins if isinstance(part, _SourceText) else (None,) * len(part))
    return _SourceText(joined, tracked.source, origins)
