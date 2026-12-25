"""Sessions & recovery workbench routes (design §17.3 P26).

Read-only console projection of the CLI inventory (``ih sessions
status|validate|show|export``) plus one narrowly-scoped recovery action:
removing a single saved session snapshot (and the matching ``latest.json``).
Removal requires ``confirm=true``, refuses symlinks/non-regular files, never
touches other snapshots and is recorded in the audit log.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query, Request

from ...services.session_storage import load_session_by_id
from ...sessions.inventory import (
    build_session_detail,
    build_sessions_inventory,
)
from ...sessions.store import (
    InvalidSessionIdError,
    SessionNotFoundError,
    SessionsStoreError,
    remove_session,
)
from ..roots import resolve_project_root
from ..schemas import OperationResult, SessionDetailView, SessionsView
from ..security import AuditLog

router = APIRouter(tags=["sessions"])

_SESSION_ID_RE = re.compile(r"[A-Za-z0-9_\-]+")


def _suggestions(root: str) -> str:
    """List addressable session ids for a 404 remedy (never raises)."""
    try:
        inventory = build_sessions_inventory(root)
    except Exception:  # noqa: BLE001 - suggestions are best-effort
        return ""
    ids = [
        str(row.get("session_id") or "")
        for row in inventory.get("sessions") or []
        if row.get("session_id")
    ]
    if not ids:
        return "当前项目没有已保存的会话（`ih sessions list` 可查看会话目录）。"
    return "可用会话：" + ", ".join(ids[:8]) + (" …" if len(ids) > 8 else "")


@router.get("/sessions", response_model=SessionsView)
def get_sessions(
    request: Request,
    project_root: str = "",
) -> SessionsView:
    """Read the sessions & recovery inventory (read-only, never creates dirs)."""
    root = resolve_project_root(request, project_root)
    inventory = build_sessions_inventory(root)
    return SessionsView(**inventory)


@router.get("/sessions/detail", response_model=SessionDetailView)
def get_session_detail(
    request: Request,
    session_id: str = Query(..., min_length=1),
    project_root: str = "",
) -> SessionDetailView:
    """Describe one saved session snapshot (roles, tools, preview, resume cmd)."""
    root = resolve_project_root(request, project_root)
    sid = session_id.strip()
    if sid != "latest" and not _SESSION_ID_RE.fullmatch(sid):
        raise HTTPException(
            status_code=422,
            detail="invalid session id (letters, digits, '-' and '_' only)",
        )
    snapshot = load_session_by_id(str(root), sid)
    if snapshot is None:
        raise HTTPException(
            status_code=404,
            detail=f"找不到会话 {sid!r}。{_suggestions(str(root))}",
        )
    detail = build_session_detail(snapshot, session_id=sid)
    resolved_sid = str(detail.get("session_id") or sid)
    if not detail.get("resume_command") and resolved_sid:
        detail["resume_command"] = f"ih iterate resume --session {resolved_sid}"
        detail["show_command"] = f"ih sessions show {resolved_sid}"
    return SessionDetailView(project_root=str(root), **detail)


@router.delete("/sessions", response_model=OperationResult)
def delete_session(
    request: Request,
    session_id: str = Query(..., min_length=1),
    project_root: str = "",
    confirm: bool = False,
) -> OperationResult:
    """Remove one saved session snapshot (mutating, audited, confirm=true)."""
    if not confirm:
        raise HTTPException(
            status_code=422,
            detail="session removal requires confirm=true (secondary confirmation)",
        )
    root = resolve_project_root(request, project_root)
    try:
        result = remove_session(root, session_id)
    except InvalidSessionIdError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"{exc}. {_suggestions(str(root))}",
        ) from exc
    except SessionsStoreError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    removed_files = list(result.get("removed_files") or [])
    AuditLog(root).record(
        "sessions.remove",
        result["session_id"],
        summary={
            "removed_files": removed_files,
            "latest_removed": bool(result.get("latest_removed")),
        },
    )
    return OperationResult(
        status="ok",
        message=str(result.get("message") or "已删除会话"),
        target=removed_files[0] if removed_files else result["session_id"],
        detail={
            "session_id": result["session_id"],
            "removed_files": removed_files,
            "session_file_removed": bool(result.get("session_file_removed")),
            "latest_removed": bool(result.get("latest_removed")),
        },
    )
