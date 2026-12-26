"""Teams & Swarm collaboration workbench routes (design §17.3 P27).

Read-only console projection of the CLI inventory (``ih teams
list|show|validate|export``) plus one narrowly-scoped destructive action:
removing a persisted team directory (``~/.iterate-harness/teams/<name>``).
Removal requires ``confirm=true``, refuses symlinks/non-directories and teams
with running background tasks (409), and is recorded in the audit log.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ...swarm.mailbox import validate_team_name
from ...swarm.teams_inventory import build_team_detail, build_teams_inventory
from ...swarm.teams_store import (
    InvalidTeamNameError,
    TeamActiveError,
    TeamNotFoundError,
    TeamsStoreError,
    remove_team,
)
from ..roots import resolve_project_root
from ..schemas import OperationResult, TeamDetailView, TeamsView
from ..security import AuditLog

router = APIRouter(tags=["teams"])


def _team_suggestions() -> str:
    """List persisted team names for a 404 remedy (never raises)."""
    try:
        inventory = build_teams_inventory()
    except Exception:  # noqa: BLE001 - suggestions are best-effort
        return ""
    names = [
        str(row.get("name") or "")
        for row in inventory.get("teams") or []
        if row.get("name")
    ]
    if not names:
        return "当前没有任何持久化团队（`ih teams list` 可查看团队目录）。"
    return "可用团队：" + ", ".join(names[:8]) + (" …" if len(names) > 8 else "")


@router.get("/teams", response_model=TeamsView)
def get_teams(
    request: Request,
    project_root: str = "",
) -> TeamsView:
    """Read the Teams & Swarm inventory (read-only, never creates dirs)."""
    resolve_project_root(request, project_root)
    inventory = build_teams_inventory()
    return TeamsView(**inventory)


@router.get("/teams/detail", response_model=TeamDetailView)
def get_team_detail(
    request: Request,
    name: str = Query(..., min_length=1),
    project_root: str = "",
) -> TeamDetailView:
    """Describe one persisted team (members, permissions, inboxes, problems)."""
    resolve_project_root(request, project_root)
    team_name = name.strip()
    try:
        validate_team_name(team_name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"invalid team name: {exc}") from exc
    detail = build_team_detail(team_name)
    if detail is None:
        raise HTTPException(
            status_code=404,
            detail=f"找不到团队 {team_name!r}。{_team_suggestions()}",
        )
    return TeamDetailView(**detail)


@router.delete("/teams", response_model=OperationResult)
def delete_team(
    request: Request,
    name: str = Query(..., min_length=1),
    project_root: str = "",
    confirm: bool = False,
) -> OperationResult:
    """Remove one persisted team directory (mutating, audited, confirm=true)."""
    if not confirm:
        raise HTTPException(
            status_code=422,
            detail="team removal requires confirm=true (secondary confirmation)",
        )
    root = resolve_project_root(request, project_root)
    team_name = name.strip()
    try:
        result = remove_team(team_name)
    except InvalidTeamNameError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except TeamNotFoundError as exc:
        raise HTTPException(
            status_code=404,
            detail=f"{exc}。{_team_suggestions()}",
        ) from exc
    except TeamActiveError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except TeamsStoreError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    removed_files = list(result.get("removed_files") or [])
    removed_file_count = int(result.get("removed_file_count") or 0)
    AuditLog(root).record(
        "teams.remove",
        str(result["team"]),
        summary={
            "removed_files": removed_files,
            "removed_file_count": removed_file_count,
        },
    )
    return OperationResult(
        status="ok",
        message=str(result.get("message") or "已删除团队"),
        target=str(result.get("dir") or result["team"]),
        detail={
            "team": result["team"],
            "dir": result["dir"],
            "removed_files": removed_files,
            "removed_file_count": removed_file_count,
        },
    )
