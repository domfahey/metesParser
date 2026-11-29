"""Shared path safety checks and atomic file writes for deterministic review stages."""

from __future__ import annotations

import errno
import os
import stat
import tempfile
from pathlib import Path

_NON_REGULAR_OPEN_ERRNOS = frozenset(
    code
    for code in (
        errno.EISDIR,
        errno.ENXIO,
        getattr(errno, "EOPNOTSUPP", None),
        getattr(errno, "ENOTSUP", None),
    )
    if code is not None
)


def _is_macos_system_alias(path: Path) -> bool:
    return (
        len(path.parts) == 2
        and path.parts[0] == os.sep
        and path.name in {"tmp", "var", "etc"}
        and path.resolve() == Path("/private") / path.name
    )


def require_safe_dir(path: Path, label: str = "Directory") -> Path:
    """Validate that ``path`` is a regular, non-symlink directory.

    Only ``path`` itself is checked for ``is_symlink()`` so legitimate OS-level
    ancestor symlinks (such as macOS ``/tmp -> /private/tmp``) remain usable.
    """
    candidate = Path(path)
    if ".." in candidate.parts:
        raise ValueError(f"{label} must not traverse parent components: {candidate}")
    if candidate.is_symlink():
        raise ValueError(
            f"{label} must be a regular, intact directory (symlink refused): {candidate}"
        )
    if not candidate.is_dir():
        raise ValueError(f"{label} must be a regular, intact directory: {candidate}")
    return candidate


def _check_relative_components(path: Path, root: Path, resolved_root: Path, label: str) -> None:
    if ".." in path.parts:
        raise ValueError(f"{label} must not traverse parent components below {root}: {path}")
    cwd = Path.cwd()
    current = path if path.is_absolute() else cwd / path
    anchor_root = root if root.is_absolute() else cwd / root
    while True:
        if current == anchor_root:
            return
        if current.name == "..":
            raise ValueError(f"{label} must not traverse parent components below {root}: {path}")
        if current.is_symlink() and not _is_macos_system_alias(current):
            raise ValueError(
                f"{label} must be a regular, intact file (symlink component refused): {current}"
            )
        if current.resolve() == resolved_root:
            return
        parent = current.parent
        if parent == current:
            raise ValueError(f"{label} must be within {root}: {path}")
        current = parent


def require_safe_file(path: Path, label: str = "File", *, root: Path | None = None) -> Path:
    """Validate that ``path`` is a regular, non-symlink file, optionally contained in ``root``."""
    candidate = Path(path)
    if ".." in candidate.parts:
        raise ValueError(f"{label} must not traverse parent components: {candidate}")
    if candidate.is_symlink():
        raise ValueError(f"{label} must be a regular, intact file (symlink refused): {candidate}")
    if root is not None:
        root_path = Path(root)
        resolved_root = root_path.resolve()
        if candidate.is_relative_to(root_path):
            _check_relative_components(candidate, root_path, resolved_root, label)
        resolved_candidate = candidate.resolve()
        if (
            not resolved_candidate.is_relative_to(resolved_root)
            or resolved_candidate == resolved_root
        ):
            raise ValueError(f"{label} must be within {root_path}: {candidate}")
        if not candidate.is_relative_to(root_path):
            _check_relative_components(candidate, root_path, resolved_root, label)
    if not candidate.is_file():
        raise ValueError(f"{label} must be a regular, intact file: {candidate}")
    return candidate


def read_safe_bytes(path: Path, label: str = "File", *, root: Path | None = None) -> bytes:
    """Validate ``path`` via ``require_safe_file`` and read bytes without following leaf symlinks."""
    safe_path = require_safe_file(path, label=label, root=root)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        fd = os.open(safe_path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(
                f"{label} must be a regular, intact file (symlink refused): {safe_path}"
            ) from exc
        if (
            isinstance(exc, IsADirectoryError)
            or exc.errno in _NON_REGULAR_OPEN_ERRNOS
            or (isinstance(exc, PermissionError) and safe_path.is_dir())
        ):
            raise ValueError(f"{label} must be a regular file: {safe_path.name}") from None
        raise
    try:
        stream = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"{label} must be a regular, intact file: {safe_path}")
        return stream.read()


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Atomically write ``data`` to ``path`` via a sibling temp file, refusing symlink targets."""
    target = Path(path)
    if target.is_symlink():
        raise ValueError(f"Refusing symlink output: {target.name}")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def require_safe_output_dir(path: Path, *, exist_ok: bool = False) -> Path:
    """Validate target/ancestor symlinks and create ``path`` safely."""
    target = Path(path)
    if ".." in target.parts:
        raise ValueError(f"Output directory must not traverse parent components: {target}")
    if target.is_symlink():
        raise ValueError(f"Output directory must not be a symlink: {target}")
    current = target.parent
    while current != current.parent:
        if current.is_symlink() and not _is_macos_system_alias(current):
            raise ValueError(f"Output directory ancestor must not be a symlink: {current}")
        current = current.parent
    target.mkdir(parents=True, exist_ok=exist_ok)
    if target.is_symlink() or not target.is_dir():
        raise ValueError(f"Output directory must be a regular directory: {target}")
    return target
