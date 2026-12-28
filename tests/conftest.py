"""Shared pytest fixtures and configuration for test suite."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import mp_models.logging as mp_logging
import pytest
import structlog

from metesparser.models import DeedCall


@pytest.fixture
def isolate_logging_state() -> Iterator[None]:
    """Detach existing handlers so reconfiguration cannot close the caller's streams."""
    loggers = [logging.getLogger(), *map(logging.getLogger, mp_logging._PACKAGE_LOGGER_NAMES)]
    saved = [(log, log.handlers, log.level, log.propagate) for log in loggers]
    config = structlog.get_config()
    log_format = mp_logging._CURRENT_FORMAT
    owns_warnings = mp_logging._OWNS_WARNING_CAPTURE
    captured = getattr(logging, "_warnings_showwarning", None) is not None
    for log in loggers:
        log.handlers = []
    try:
        yield
    finally:
        for handler in {h for log in loggers for h in log.handlers}:
            handler.close()
        for log, handlers, level, propagate in saved:
            log.handlers = handlers
            log.setLevel(level)
            log.propagate = propagate
        structlog.configure(**config)
        mp_logging._CURRENT_FORMAT = log_format
        mp_logging._OWNS_WARNING_CAPTURE = owns_warnings
        logging.captureWarnings(captured)


@pytest.fixture
def deed_call_factory():
    """Factory to create DeedCall objects with sensible defaults."""

    def _create(
        course: int = 1,
        direction_text: str = "North",
        bearing_quadrant: str | None = None,
        bearing_azimuth_deg_from_north: float | None = 0.0,
        distance_ft: float = 100.0,
        **kwargs,
    ) -> DeedCall:
        return DeedCall(
            course=course,
            direction_text=direction_text,
            bearing_quadrant=bearing_quadrant,
            bearing_azimuth_deg_from_north=bearing_azimuth_deg_from_north,
            distance_ft=distance_ft,
            **kwargs,
        )

    return _create


@pytest.fixture
def sample_legal_text() -> str:
    """Sample legal description text for parsing tests."""
    return """
    BEGINNING at a point in the division line between Lots 46 and 47;
    THENCE South 33 degrees 20 minutes East 60.00 feet along said
    southwesterly line of Concord Drive to a point;
    THENCE South 56 degrees 40 minutes West 125.00 feet along the
    division line to the corner;
    THENCE North 33 degrees 20 minutes West 60.00 feet along the
    division line;
    THENCE North 56 degrees 40 minutes East 125.00 feet to the
    POINT OF BEGINNING.
    """
