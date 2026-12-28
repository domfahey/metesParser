"""Stage CSV exports and retire only intact artifacts recorded by the previous run."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_INVENTORY = b"\n\nPublished files (SHA-256)\n"
_RAW_INVENTORY = b"\n\nPublished unverified files (SHA-256)\n"
_DERIVED_SUFFIX = re.compile(r"(?:_verified(?:_tract\d+)?)+$", re.IGNORECASE)


def csv_namespace_keys(stem: str) -> tuple[str, str]:
    """Return the case-insensitive stem and family shared by raw and derived files."""
    stem = _filename_key(stem)
    family = _DERIVED_SUFFIX.sub("", stem) or "unverified"
    return stem, family


def _filename_key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def raw_audit_stem(output: Path) -> str:
    """Keep raw audit files visibly separate from verified sidecars."""
    stem = output.stem if output.suffix.lower() == ".csv" else output.name
    while stem.endswith("_verified"):
        stem = stem.removesuffix("_verified")
    return stem or "unverified"


def _verified_base(output: Path) -> Path:
    return (
        output if output.stem.endswith("_verified") else output.with_stem(f"{output.stem}_verified")
    )


def _artifact_names(base: Path, *, raw: bool, casefold: bool = False) -> re.Pattern[str]:
    def literal(name: str) -> str:
        # Derive names first. Only the exact lowercase suffix changes the raw audit stem.
        return re.escape(_filename_key(name) if casefold else name)

    if raw:
        return re.compile(
            rf"{literal(base.name)}|{literal(raw_audit_stem(base))}\.audit\.(?:json|html)"
        )
    return re.compile(
        literal(base.stem)
        + rf"(?:(?:_tract[1-9][0-9]*)?{literal(base.suffix)}|\.metadata\.txt|\.audit\.(?:json|html))"
    )


def is_csv_artifact(output: Path, name: str) -> bool:
    """Is a same-directory filename reserved for this batch item's possible outputs?"""
    base = _verified_base(output)
    name = _filename_key(name)
    for path, raw in ((output, True), (base, False)):
        record_suffix = ".metadata.txt" if raw else ".verification.txt"
        if name == _filename_key(path.with_suffix(record_suffix).name) or _artifact_names(
            path, raw=raw, casefold=True
        ).fullmatch(name):
            return True
    return False


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _inventory_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    entries = dict(pairs)
    if len(entries) != len(pairs):
        raise ValueError("Duplicate filename in export inventory")
    return entries


def _previous_files(base: Path, record: Path, *, raw: bool) -> set[Path]:
    """Require both an allowed filename and an exact hash before retiring a file."""
    if record.is_symlink() or (record.exists() and not record.is_file()):
        raise ValueError(f"Refusing non-regular output: {record}")
    if not record.exists():
        return set()
    body, marker, inventory = record.read_bytes().rpartition(_RAW_INVENTORY if raw else _INVENTORY)
    if not marker:
        if raw:
            # Ordinary metadata is not a CLI publication record.
            return set()
        raise ValueError(f"Cannot establish ownership of {record}. Use a new output name.")

    try:
        hashes = json.loads(inventory, object_pairs_hook=_inventory_object)
    except RecursionError as error:
        raise ValueError(f"Invalid export inventory in {record}") from error
    if not isinstance(hashes, dict) or len(hashes) < 2:
        raise ValueError(f"Invalid export inventory in {record}")
    if hashes.pop(record.name, None) != hashlib.sha256(body).hexdigest():
        raise ValueError(f"Previously exported file was modified: {record}. Use a new output name.")

    allowed = _artifact_names(base, raw=raw)
    previous = {record}
    for name, digest in hashes.items():
        if not allowed.fullmatch(name):
            raise ValueError(f"Unexpected artifact name in {record}")
        path = base.with_name(name)
        if path.is_symlink() or (path.exists() and (not path.is_file() or _digest(path) != digest)):
            raise ValueError(
                f"Previously exported file was modified: {path}. Use a new output name."
            )
        if path.exists():
            previous.add(path)
    return previous


def _replace_files(artifacts: list[Path], previous: set[Path], summary: Path) -> None:
    """Remove the old verification claim first and publish the new record last."""
    staged = artifacts[0].parent
    backup = staged / "previous"
    backup.mkdir()
    try:
        for path in sorted(previous, key=lambda path: path != summary):
            path.replace(backup / path.name)
        for path in artifacts:
            path.replace(summary.with_name(path.name))
    except BaseException:
        # A signal can arrive after a rename but before Python records its return.
        for path in reversed(artifacts):
            if not path.exists():
                summary.with_name(path.name).replace(path)
        for path in sorted(backup.iterdir(), key=lambda path: path.name == summary.name):
            path.replace(summary.with_name(path.name))
        # Only a completed rollback can release the staging directory for cleanup.
        backup.rmdir()
        raise


def _publish(output: Path, base: Path, staged: Path, verified: bool) -> None:
    summary = base.with_suffix(".verification.txt")
    metadata = output.with_suffix(".metadata.txt")
    record = summary if verified else metadata
    artifacts = sorted(p for p in staged.iterdir() if p.name != record.name)
    staged_record = staged / record.name
    hashes = {p.name: _digest(p) for p in [*artifacts, staged_record]}
    with staged_record.open("ab") as stream:
        stream.write(_INVENTORY if verified else _RAW_INVENTORY)
        stream.write(json.dumps(hashes, indent=2).encode("utf-8") + b"\n")
    artifacts.append(staged_record)

    previous = _previous_files(base, summary, raw=False)
    previous.update(_previous_files(output, metadata, raw=True))
    for path in artifacts:
        target = output.with_name(path.name)
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise ValueError(f"Refusing non-regular output: {target}")
        if target.exists() and target not in previous:
            raise ValueError(f"Cannot establish ownership of {target}. Use a new output name.")
    _replace_files(artifacts, previous, summary)


@contextmanager
def csv_publication(output: Path, *, verified: bool) -> Iterator[Path]:
    """Serialize writers for the same basename, staging on the destination filesystem."""
    base = _verified_base(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    _, family = csv_namespace_keys(base.stem)
    key = hashlib.sha256(os.fsencode(family)).hexdigest()[:20]
    staged = output.parent / f".metes-csv-{key}"
    try:
        staged.mkdir(mode=0o700)
    except FileExistsError as error:
        raise ValueError(f"Export already in progress or interrupted. Inspect {staged}") from error

    try:
        yield staged / (base.name if verified else output.name)
        _publish(output, base, staged, verified)
    except BaseException as error:
        backup = staged / "previous"
        if backup.is_dir():
            message = f"CSV rollback failed. Recover prior files from {backup}"
            if isinstance(error, OSError):
                raise OSError(message) from error
            error.add_note(message)
        else:
            shutil.rmtree(staged)
        raise
    else:
        shutil.rmtree(staged)
