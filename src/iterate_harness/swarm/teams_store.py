"""Controlled removal of one persisted swarm team directory.

Removal is deliberately narrow: it deletes exactly
``~/.iterate-harness/teams/<name>/`` and nothing else. Symlinks (the teams
root or team dir) and non-directory entries are refused before anything is
deleted, the resolved path must stay inside the teams root, and a team that
still has a running background task is refused so removal can never orphan a
live worker process.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from iterate_harness.swarm.mailbox import validate_team_name
from iterate_harness.swarm.teams_inventory import teams_root
from iterate_harness.tasks.manager import get_task_manager


class TeamsStoreError(Exception):
    """Base error for unsafe or impossible team-store mutations."""


class InvalidTeamNameError(TeamsStoreError):
    """The supplied team name is empty or contains unsafe path characters."""


class TeamNotFoundError(TeamsStoreError):
    """No persisted team directory matches the supplied name."""


class TeamActiveError(TeamsStoreError):
    """A running background task still belongs to this team."""


def _active_task_for_team(team_name: str) -> str | None:
    """Return the id of a running task owned by *team_name*, if any."""
    try:
        tasks = get_task_manager().list_tasks()
    except Exception as exc:  # noqa: BLE001 - uncertain state must refuse removal
        raise TeamsStoreError(
            f"could not check running tasks before removing team {team_name}: {exc}"
        ) from exc
    suffix = f"@{team_name}"
    for task in tasks:
        if getattr(task, "status", None) != "running":
            continue
        metadata = getattr(task, "metadata", None)
        if not isinstance(metadata, dict):
            continue
        if metadata.get("team") == team_name:
            return str(getattr(task, "id", "") or "unknown")
        agent_id = metadata.get("agent_id")
        if isinstance(agent_id, str) and agent_id.endswith(suffix):
            return str(getattr(task, "id", "") or "unknown")
    return None


def _relative_files(team_dir: Path) -> list[str]:
    """List file and symlink entries under *team_dir* without following links."""
    entries: list[str] = []
    for dirpath, dirnames, filenames in os.walk(team_dir, followlinks=False):
        base = Path(dirpath)
        for dirname in sorted(dirnames):
            candidate = base / dirname
            if candidate.is_symlink():
                entries.append(candidate.relative_to(team_dir).as_posix())
        for filename in sorted(filenames):
            entries.append((base / filename).relative_to(team_dir).as_posix())
    entries.sort()
    return entries


def remove_team(team_name: str) -> dict[str, Any]:
    """Remove one persisted team directory (``~/.iterate-harness/teams/<name>``).

    Raises:
        InvalidTeamNameError: name is empty, reserved or contains separators.
        TeamNotFoundError: teams root or team directory does not exist.
        TeamActiveError: a running task still references the team.
        TeamsStoreError: a target is a symlink/non-directory, escapes the
            teams root, or removal failed. Nothing is deleted when raised
            before ``rmtree``.
    """
    if not isinstance(team_name, str):
        raise InvalidTeamNameError("invalid team name: expected a string")
    try:
        name = validate_team_name(team_name)
    except ValueError as exc:
        raise InvalidTeamNameError(f"invalid team name: {team_name!r}: {exc}") from exc

    root = teams_root()
    if root.is_symlink():
        raise TeamsStoreError(
            f"refusing to remove team through a symlinked teams root: {root}"
        )
    if not root.exists():
        raise TeamNotFoundError(f"team not found: {name}")
    if not root.is_dir():
        raise TeamsStoreError(
            f"refusing to remove team: teams root is not a directory: {root}"
        )
    team_dir = root / name
    if team_dir.is_symlink():
        raise TeamsStoreError(f"refusing to remove symlinked team directory: {name}")
    if not team_dir.exists():
        raise TeamNotFoundError(f"team not found: {name}")
    if not team_dir.is_dir():
        raise TeamsStoreError(
            f"refusing to remove non-directory team path: {name}"
        )
    try:
        resolved_root = root.resolve(strict=True)
        resolved_dir = team_dir.resolve(strict=True)
    except OSError as exc:
        raise TeamsStoreError(f"could not resolve team directory: {exc}") from exc
    if resolved_dir.parent != resolved_root:
        raise TeamsStoreError(
            f"refusing to remove path outside teams root: {resolved_dir}"
        )
    active_task_id = _active_task_for_team(name)
    if active_task_id is not None:
        raise TeamActiveError(
            f"refusing to remove team {name}: background task {active_task_id} is still running; "
            "stop it first (`ih agents stop` or the WebUI 团队页)"
        )
    entries = _relative_files(team_dir)
    try:
        shutil.rmtree(team_dir)
    except OSError as exc:
        raise TeamsStoreError(f"failed to remove team {name}: {exc}") from exc
    removed_files = entries[:200]
    return {
        "removed": True,
        "team": name,
        "dir": str(team_dir),
        "removed_files": removed_files,
        "removed_file_count": len(entries),
        "message": f"已删除团队 {name}（{len(entries)} 个文件）",
    }


__all__ = [
    "InvalidTeamNameError",
    "TeamActiveError",
    "TeamNotFoundError",
    "TeamsStoreError",
    "remove_team",
]
