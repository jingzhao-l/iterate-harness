"""Controlled removal of one saved session snapshot.

Removal is deliberately narrow: it deletes exactly ``session-<id>.json`` and
``latest.json`` (only when ``latest.json`` resolves to the same session id).
Symlinks and non-regular files are refused before anything is unlinked, other
snapshots are never touched, and the session directory is resolved read-only
(removal never creates directories).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from iterate_harness.services.session_storage import resolve_project_session_dir

_ID_RE = re.compile(r"[A-Za-z0-9_\-]+")


class SessionsStoreError(Exception):
    """Base error for unsafe or impossible session-store mutations."""


class InvalidSessionIdError(SessionsStoreError):
    """The supplied session id is empty, reserved or contains unsafe chars."""


class SessionNotFoundError(SessionsStoreError):
    """No session snapshot matches the supplied id."""


def _is_regular(path: Path) -> bool:
    """True only for an existing regular file that is not a symlink."""
    return not path.is_symlink() and path.is_file()


def _latest_matches(latest: Path, session_id: str) -> bool:
    """Return True when ``latest.json`` is a regular file for ``session_id``."""
    if not _is_regular(latest):
        return False
    try:
        parsed = json.loads(latest.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return False
    if not isinstance(parsed, dict):
        return False
    declared = parsed.get("session_id")
    return isinstance(declared, str) and declared.strip() == session_id


def remove_session(project_root: str | Path, session_id: str) -> dict[str, Any]:
    """Remove one saved session snapshot (and matching ``latest.json``).

    Raises:
        InvalidSessionIdError: id is malformed or the reserved name ``latest``.
        SessionNotFoundError: project root/session directory/id does not exist.
        SessionsStoreError: a target is a symlink/non-regular file or unlink
            failed. Nothing is deleted when this is raised.
    """
    root = Path(project_root).expanduser()
    if not root.is_dir():
        raise SessionNotFoundError(f"Project root not found: {root}")
    sid = session_id.strip() if isinstance(session_id, str) else ""
    if not sid or sid == "latest" or not _ID_RE.fullmatch(sid):
        raise InvalidSessionIdError(
            f"invalid session id: {session_id!r} "
            "(use the concrete id from `ih sessions list`; letters, digits, '-' and '_' only)"
        )

    session_dir = resolve_project_session_dir(root)
    if session_dir.is_symlink():
        raise SessionsStoreError(
            f"refusing to modify sessions through a symlinked directory: {session_dir}"
        )
    if not session_dir.is_dir():
        raise SessionNotFoundError(f"session not found: {sid}")

    named = session_dir / f"session-{sid}.json"
    latest = session_dir / "latest.json"
    named_present = named.exists() or named.is_symlink()
    if named_present and not _is_regular(named):
        raise SessionsStoreError(
            f"refusing to remove non-regular session file: {named.name}"
        )
    if (latest.exists() or latest.is_symlink()) and not _is_regular(latest):
        # A symlinked/directory/FIFO latest.json is never unlinked or silently
        # left behind: refuse the whole operation before deleting anything.
        raise SessionsStoreError(
            "refusing to remove session while latest.json is not a regular file"
        )
    latest_matches = _latest_matches(latest, sid)

    if not named_present and not latest_matches:
        raise SessionNotFoundError(f"session not found: {sid}")

    removed_files: list[str] = []
    try:
        if named_present:
            named.unlink()
            removed_files.append(named.name)
        if latest_matches:
            latest.unlink()
            removed_files.append(latest.name)
    except OSError as exc:
        raise SessionsStoreError(f"failed to remove session {sid}: {exc}") from exc

    latest_removed = latest.name in removed_files
    message = f"已删除会话 {sid}"
    if latest_removed:
        message += "（同时移除指向它的 latest.json）"
    return {
        "removed": True,
        "session_id": sid,
        "file": str(named if named_present else latest),
        "session_file_removed": named_present,
        "latest_removed": latest_removed,
        "removed_files": removed_files,
        "message": message,
    }


__all__ = [
    "InvalidSessionIdError",
    "SessionNotFoundError",
    "SessionsStoreError",
    "remove_session",
]
