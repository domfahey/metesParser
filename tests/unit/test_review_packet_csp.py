"""Tests for strict Content-Security-Policy headers in review_packet HTML output."""

from __future__ import annotations

from html.parser import HTMLParser

from metesparser.review_packet import generate_review_html


class _CspMetaParser(HTMLParser):
    """Collect Content-Security-Policy attribute values from HTML <meta> tags."""

    def __init__(self) -> None:
        super().__init__()
        self.policies: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "meta":
            return
        attr_map = {k.lower(): v for k, v in attrs}
        if (attr_map.get("http-equiv") or "").lower() == "content-security-policy":
            content = attr_map.get("content")
            if content is not None:
                self.policies.append(content)


def _parse_csp(html_doc: str) -> dict[str, list[str]]:
    parser = _CspMetaParser()
    parser.feed(html_doc)
    assert len(parser.policies) == 1, (
        f"Expected exactly 1 Content-Security-Policy <meta> tag, found {len(parser.policies)}"
    )
    directives: dict[str, list[str]] = {}
    for raw_part in parser.policies[0].split(";"):
        part = raw_part.strip()
        if not part:
            continue
        tokens = part.split()
        directives[tokens[0].lower()] = tokens[1:]
    return directives


def test_review_packet_html_emits_strict_scriptless_csp() -> None:
    """Static review packet HTML sets strict default-src 'none' and script-src 'none' CSP."""
    gt = {
        "deed_info": {"address": "18 Pennbrook Drive"},
        "expected_calls": [
            {
                "course": 1,
                "direction_text": "N 00°00'00\" E",
                "bearing_azimuth_deg_from_north": 0.0,
                "distance_ft": 100.0,
            }
        ],
        "expected_closure": {"closure_passed": True, "misclosure_ft": 0.0},
        "expected_legal_description": "BEGINNING at a point...",
        "expected_pob": "a point",
        "raw_ocr_text": "BEGINNING at a point...",
    }
    html_doc = generate_review_html(gt, "18_pennbrook.pdf")
    csp = _parse_csp(html_doc)
    assert csp == {
        "default-src": ["'none'"],
        "style-src": ["'unsafe-inline'"],
        "script-src": ["'none'"],
        "base-uri": ["'none'"],
        "form-action": ["'none'"],
        "object-src": ["'none'"],
    }
