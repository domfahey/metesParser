"""Deterministic drafts and immutable, retryable local revision publication.

No mutable latest pointer exists: completion can only publish its own revision ID.
A manifest is the commit record, written after every content-bound artifact.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mp_models.dashboard import DashboardBundle
from mp_models.revisions import (
    DashboardRevision,
    PreparedRevision,
    PreparedRevisionCorridor,
    RevisionComparison,
    RevisionError,
    RevisionGeometry,
    RevisionManifest,
    RevisionPreparedCall,
    RevisionSourceChange,
)
from mp_verify.plot import prepare_plot

from .revision_import import (
    _comparisons as _comparisons,
)
from .revision_import import (
    _corridor_identity as _corridor_identity,
)
from .revision_import import (
    _parse_corridor_request as _parse_corridor_request,
)
from .revision_import import (
    _parse_revision_envelope as _parse_revision_envelope,
)
from .revision_import import (
    _plots as _import_plots,
)
from .revision_import import (
    _prepare_corridors as _prepare_corridors,
)
from .revision_import import (
    _validate_corridor_inventory as _validate_corridor_inventory,
)
from .revision_import import (
    _validate_identities as _validate_identities,
)
from .revision_import import (
    import_revision as _import_revision_impl,
)
from .revision_store import (
    _artifacts as _artifacts,
)
from .revision_store import (
    _prepared_revision_payload as _prepared_revision_payload,
)
from .revision_store import (
    _revision_payload as _revision_payload,
)
from .revision_store import (
    _write_once as _write_once,
)
from .revision_store import (
    load_revision as _store_load_revision,
)
from .revision_store import (
    load_revision_with_bytes as _store_load_revision_with_bytes,
)
from .revision_store import (
    publish_revision as _store_publish_revision,
)
from .revision_structured import (
    _angle as _angle,
)
from .revision_structured import (
    _distance as _distance,
)
from .revision_structured import (
    _number as _number,
)
from .revision_structured import (
    _prepare_calls as _prepare_calls,
)
from .revision_structured import (
    _quadrant_text as _quadrant_text,
)
from .revision_structured import (
    _step_tangent as _step_tangent,
)
from .revision_structured import (
    _structured_call as _structured_call,
)
from .revision_structured import (
    _supported_geometry as _supported_geometry,
)

__all__ = [
    "DashboardRevision",
    "PreparedRevision",
    "PreparedRevisionCorridor",
    "RevisionComparison",
    "RevisionError",
    "RevisionGeometry",
    "RevisionManifest",
    "RevisionPreparedCall",
    "RevisionSourceChange",
    "import_revision",
    "load_revision",
    "load_revision_with_bytes",
    "publish_revision",
]


def _plots(
    bundle: DashboardBundle,
    revision: DashboardRevision | None,
    values: dict[str, dict[str, Any]],
    prepared_calls: tuple[RevisionPreparedCall, ...] = (),
) -> tuple[RevisionGeometry, ...]:
    return _import_plots(
        bundle,
        revision,
        values,
        prepared_calls,
        prepare_plot_fn=prepare_plot,
    )


def import_revision(
    bundle: DashboardBundle,
    payload: DashboardRevision | dict[str, Any] | str | bytes,
    *,
    expected_revision_id: str | None = None,
    expected_generation: int | None = None,
    last_valid: PreparedRevision | None = None,
) -> PreparedRevision:
    """Validate an envelope; domain-invalid form values remain an exact recoverable draft."""
    return _import_revision_impl(
        bundle,
        payload,
        expected_revision_id=expected_revision_id,
        expected_generation=expected_generation,
        last_valid=last_valid,
        prepare_plot_fn=prepare_plot,
    )


def publish_revision(
    bundle: DashboardBundle,
    payload: DashboardRevision | dict[str, Any] | str | bytes,
    output_dir: Path | str,
    *,
    expected_revision_id: str | None = None,
    expected_generation: int | None = None,
) -> dict[str, Any]:
    """Publish an immutable revision; failed/incomplete attempts can retry exact input."""
    return _store_publish_revision(
        bundle,
        payload,
        output_dir,
        expected_revision_id=expected_revision_id,
        expected_generation=expected_generation,
        _parse_envelope_fn=_parse_revision_envelope,
        _import_fn=import_revision,
        _load_fn=load_revision,
        _write_once_fn=_write_once,
    )


def load_revision_with_bytes(
    bundle: DashboardBundle, directory: Path | str, *, _visited: frozenset[str] = frozenset()
) -> tuple[PreparedRevision, bytes, bytes]:
    """Require a complete manifest, replay from baseline, and return validated raw bytes."""
    return _store_load_revision_with_bytes(
        bundle,
        directory,
        _visited=_visited,
        _import_fn=import_revision,
    )


def load_revision(
    bundle: DashboardBundle, directory: Path | str, *, _visited: frozenset[str] = frozenset()
) -> PreparedRevision:
    """Require a complete manifest and replay every artifact from the baseline."""
    return _store_load_revision(
        bundle,
        directory,
        _visited=_visited,
        _import_fn=import_revision,
    )
