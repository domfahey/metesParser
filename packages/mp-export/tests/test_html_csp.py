"""Tests for strict Content-Security-Policy headers in mp_export standalone HTML generators."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from html.parser import HTMLParser

from mp_export.audit_html import generate_html
from mp_export.plot_html import render_plot
from mp_export.raster_picker import render_raster_picker
from mp_models import AuditContext, RunMetadata
from mp_models.deed_call import DeedCall
from mp_models.plot_request import PlotCall, PlotRequest
from mp_verify.plot import prepare_plot
from PIL import Image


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


def test_plot_html_emits_strict_csp() -> None:
    """Interactive local plot HTML sets strict default-src 'none' CSP."""
    req = PlotRequest(
        title="CSP test plot",
        calls=(
            PlotCall(
                id="call-1",
                call=DeedCall(
                    course=1,
                    direction_text="N 00°00'00\" E",
                    bearing_azimuth_deg_from_north=0.0,
                    distance_ft=100.0,
                ),
                quote="North 100 feet",
            ),
        ),
    )
    html_doc = render_plot(prepare_plot(req))
    csp = _parse_csp(html_doc)
    assert csp == {
        "default-src": ["'none'"],
        "style-src": ["'unsafe-inline'"],
        "script-src": ["'unsafe-inline'"],
        "base-uri": ["'none'"],
        "form-action": ["'none'"],
        "object-src": ["'none'"],
    }


def test_raster_picker_emits_strict_csp_with_data_img() -> None:
    """Interactive raster picker allows data: images and inline script/style only."""
    image = Image.new("RGB", (4, 4), color=(1, 2, 3))
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    config = {
        "scene": {"id": "scene-1", "name": "Test scan"},
        "controls": [{"id": "c1", "role": "fit", "pixel": [1, 1], "scene": [0, 0]}],
    }
    html_doc = render_raster_picker(stream.getvalue(), config, controls_sha256="a" * 64)
    csp = _parse_csp(html_doc)
    assert csp == {
        "default-src": ["'none'"],
        "img-src": ["data:"],
        "style-src": ["'unsafe-inline'"],
        "script-src": ["'unsafe-inline'"],
        "base-uri": ["'none'"],
        "form-action": ["'none'"],
        "object-src": ["'none'"],
    }


def test_audit_html_emits_strict_scriptless_csp() -> None:
    """Static audit HTML report blocks all scripts and external resources."""
    ctx = AuditContext(
        run_metadata=RunMetadata(
            parser_version="1.0.0",
            llm_provider="openai",
            llm_model="gpt-5",
            prompt_hash="abc123",
            timestamp_utc=datetime.now(UTC),
            source_pdf="deed.pdf",
            cache_enabled=False,
        )
    )
    html_doc = generate_html(ctx)
    csp = _parse_csp(html_doc)
    assert csp == {
        "default-src": ["'none'"],
        "style-src": ["'unsafe-inline'"],
        "script-src": ["'none'"],
        "base-uri": ["'none'"],
        "form-action": ["'none'"],
        "object-src": ["'none'"],
    }
