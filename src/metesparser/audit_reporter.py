"""HTML audit report generator (``mp_export.audit_html`` facade).

Renders AuditContext as a self-contained HTML report with embedded CSS.
Monolith ``AuditContext`` instances are mirrored through ``package_bridge``
while package ``mp_models.AuditContext`` instances pass straight through.
"""

from __future__ import annotations

from pathlib import Path

import mp_export.audit_html as package_audit_html
import mp_models

from .models import AuditContext
from .package_bridge import package_audit_context


def _to_package_context(ctx: AuditContext | mp_models.AuditContext) -> mp_models.AuditContext:
    if isinstance(ctx, mp_models.AuditContext):
        return ctx
    return package_audit_context(ctx)


class AuditReporter:
    """Generate HTML audit reports from AuditContext (package facade)."""

    @staticmethod
    def _confidence_class(score: float) -> str:
        """Return CSS class name for a confidence score."""
        return package_audit_html._confidence_class(score)

    @staticmethod
    def _css() -> str:
        """Return embedded CSS for the report."""
        return package_audit_html._css()

    @classmethod
    def generate_html(cls, ctx: AuditContext | mp_models.AuditContext) -> str:
        """Generate a self-contained HTML audit report."""
        return package_audit_html.generate_html(_to_package_context(ctx))

    @classmethod
    def write_report(cls, ctx: AuditContext | mp_models.AuditContext, path: Path) -> None:
        """Write HTML audit report to file."""
        package_audit_html.write_report(_to_package_context(ctx), path)
