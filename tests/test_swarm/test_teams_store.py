"""Tests for controlled removal of persisted swarm teams (design §17.3 P27).

Removal must delete exactly ``~/.iterate-harness/teams/<name>`` and nothing
else: reject invalid names, symlinks and non-directories before touching the
filesystem, refuse teams that still own a running background task, and report
per-file removal metadata for auditing.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from iterate_harness.swarm import teams_store
from iterate_harness.swarm.teams_store import (
    InvalidTeamNameError,
    TeamActiveError,
    TeamNotFoundError,
    TeamsStoreError,
    remove_team,
)
from iterate_harness.tasks.manager import get_task_manager, reset_task_manager


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    reset_task_manager()
    yield tmp_path
    reset_task_manager()


def _root(home: Path) -> Path:
    return home / ".iterate-harness" / "teams"


def _write(path: Path, text: str = "{}") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _make_team(home: Path, name: str) -> Path:
    team_dir = _root(home) / name
    _write(team_dir / "team.json", '{"name": "%s"}' % name)
    _write(team_dir / "permissions" / "pending" / "req-1.json", "{}")
    _write(team_dir / "agents" / "worker@team" / "inbox" / "m1.json", "{}")
    return team_dir


def _spawn_task(
    task_id: str,
    *,
    team: str = "",
    agent_id: str = "",
    status: str = "running",
) -> Any:
    manager = get_task_manager()
    record = manager.register_in_process_task(
        task_id,
        task_type="in_process_teammate",
        description="teammate",
        cwd=str(Path.cwd()),
        prompt="kickoff",
        agent_id=agent_id,
        team=team,
    )
    record.status = status
    return record


# ---------------------------------------------------------------------------
# Successful removal
# ---------------------------------------------------------------------------


def test_remove_team_deletes_only_that_directory(isolated_home: Path) -> None:
    alpha = _make_team(isolated_home, "alpha")
    beta = _make_team(isolated_home, "beta")
    # Sibling whose name only shares a prefix must never be affected.
    _write(_root(isolated_home) / "alpha2" / "keep.txt")
    # Symlink inside the removed team is listed but the target is untouched.
    victim = isolated_home / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    (alpha / "link.txt").symlink_to(victim)

    result = remove_team("alpha")

    assert result["removed"] is True
    assert result["team"] == "alpha"
    assert result["dir"] == str(alpha)
    assert result["removed_file_count"] == len(result["removed_files"])
    assert result["removed_files"] == sorted(result["removed_files"])
    assert result["removed_files"] == [
        "agents/worker@team/inbox/m1.json",
        "link.txt",
        "permissions/pending/req-1.json",
        "team.json",
    ]
    assert "alpha" in result["message"]
    assert "4" in result["message"]
    assert not alpha.exists()
    assert beta.exists() and (beta / "team.json").exists()
    assert (_root(isolated_home) / "alpha2" / "keep.txt").exists()
    assert victim.read_text(encoding="utf-8") == "keep me"
    assert _root(isolated_home).is_dir()


def test_remove_team_reports_capped_file_list_but_full_count(
    isolated_home: Path,
) -> None:
    team_dir = _root(isolated_home) / "many"
    for index in range(205):
        _write(team_dir / "files" / f"f{index:03d}.txt", "x")

    result = remove_team("many")

    assert result["removed_file_count"] == 205
    assert len(result["removed_files"]) == 200
    assert result["removed_files"][0] == "files/f000.txt"
    assert result["removed_files"][-1] == "files/f199.txt"
    assert not team_dir.exists()


def test_remove_team_counts_symlinked_directories_without_following(
    isolated_home: Path,
) -> None:
    team_dir = _root(isolated_home) / "linked"
    _write(team_dir / "team.json", "{}")
    outside = isolated_home / "outside-dir"
    _write(outside / "secret.txt", "keep")
    (team_dir / "linked-dir").symlink_to(outside, target_is_directory=True)

    result = remove_team("linked")

    assert result["removed_files"] == ["linked-dir", "team.json"]
    assert result["removed_file_count"] == 2
    assert not team_dir.exists()
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "keep"


def test_remove_team_accepts_safe_names_with_spaces(isolated_home: Path) -> None:
    team_dir = _make_team(isolated_home, "team one")
    result = remove_team("team one")
    assert result["team"] == "team one"
    assert result["removed"] is True
    assert not team_dir.exists()


# ---------------------------------------------------------------------------
# Validation and missing targets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_name",
    ["", ".", "..", "../etc", "a/b", "a\\b", "a\x00b"],
)
def test_invalid_team_names_are_rejected_without_deleting(
    isolated_home: Path, bad_name: str
) -> None:
    victim = _make_team(isolated_home, "alpha")

    with pytest.raises(InvalidTeamNameError):
        remove_team(bad_name)

    assert victim.exists()


@pytest.mark.parametrize("bad_name", [None, 1, ["alpha"], {"name": "alpha"}])
def test_non_string_team_names_are_rejected(
    isolated_home: Path, bad_name: Any
) -> None:
    victim = _make_team(isolated_home, "alpha")
    with pytest.raises(InvalidTeamNameError):
        remove_team(bad_name)
    assert victim.exists()


def test_missing_root_and_missing_team_raise_not_found(isolated_home: Path) -> None:
    with pytest.raises(TeamNotFoundError):
        remove_team("alpha")
    assert not (isolated_home / ".iterate-harness").exists()

    _make_team(isolated_home, "beta")
    with pytest.raises(TeamNotFoundError) as excinfo:
        remove_team("alpha")
    assert "alpha" in str(excinfo.value)
    assert (_root(isolated_home) / "beta").exists()
    # A lookup with an invalid name is still an invalid-name error first.
    with pytest.raises(InvalidTeamNameError):
        remove_team("../beta")


# ---------------------------------------------------------------------------
# Symlink / non-directory protections
# ---------------------------------------------------------------------------


def test_symlinked_teams_root_is_refused(isolated_home: Path) -> None:
    real = isolated_home / "real-teams"
    victim = real / "alpha"
    _write(victim / "team.json", "{}")
    root = _root(isolated_home)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.symlink_to(real, target_is_directory=True)

    with pytest.raises(TeamsStoreError, match="symlinked teams root"):
        remove_team("alpha")

    assert (victim / "team.json").exists()
    assert root.is_symlink()


def test_non_directory_teams_root_is_refused(isolated_home: Path) -> None:
    root = _root(isolated_home)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.write_text("file", encoding="utf-8")

    with pytest.raises(TeamsStoreError, match="not a directory"):
        remove_team("alpha")

    assert root.read_text(encoding="utf-8") == "file"


def test_symlinked_team_directory_is_refused(isolated_home: Path) -> None:
    real = isolated_home / "real-alpha"
    victim = _write(real / "team.json", "{}")
    root = _root(isolated_home)
    root.mkdir(parents=True)
    link = root / "alpha"
    link.symlink_to(real, target_is_directory=True)

    with pytest.raises(TeamsStoreError, match="symlinked team"):
        remove_team("alpha")

    assert victim.exists()
    assert link.is_symlink()
    assert root.is_dir()


def test_file_at_team_path_is_refused(isolated_home: Path) -> None:
    root = _root(isolated_home)
    root.mkdir(parents=True)
    target = root / "alpha"
    target.write_text("not a team", encoding="utf-8")

    with pytest.raises(TeamsStoreError, match="non-directory"):
        remove_team("alpha")

    assert target.is_file()
    assert target.read_text(encoding="utf-8") == "not a team"


def test_resolution_failure_is_wrapped(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_team(isolated_home, "alpha")
    original_resolve = Path.resolve

    def failing_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "alpha":
            raise OSError("boom")
        return original_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", failing_resolve)

    with pytest.raises(TeamsStoreError, match="could not resolve"):
        remove_team("alpha")

    assert (_root(isolated_home) / "alpha" / "team.json").exists()


def test_resolved_path_outside_teams_root_is_refused(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team_dir = _make_team(isolated_home, "alpha")
    outside = isolated_home / "outside"
    outside.mkdir()
    original_resolve = Path.resolve

    def redirected_resolve(self: Path, strict: bool = False) -> Path:
        if self == team_dir:
            return outside
        return original_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", redirected_resolve)

    with pytest.raises(TeamsStoreError, match="outside teams root"):
        remove_team("alpha")

    assert team_dir.exists()
    assert outside.is_dir()


# ---------------------------------------------------------------------------
# Running-task guard
# ---------------------------------------------------------------------------


def test_running_task_with_team_reference_blocks_removal(isolated_home: Path) -> None:
    team_dir = _make_team(isolated_home, "alpha")
    _spawn_task("task-team", team="alpha", status="running")

    with pytest.raises(TeamActiveError) as excinfo:
        remove_team("alpha")

    assert "task-team" in str(excinfo.value)
    assert "alpha" in str(excinfo.value)
    assert team_dir.exists()


def test_running_task_with_agent_suffix_blocks_removal(isolated_home: Path) -> None:
    team_dir = _make_team(isolated_home, "alpha")
    _spawn_task("task-agent", agent_id="worker@alpha", status="running")

    with pytest.raises(TeamActiveError, match="task-agent"):
        remove_team("alpha")

    assert team_dir.exists()


def test_running_task_matching_similar_team_or_agent_does_not_block(
    isolated_home: Path,
) -> None:
    alpha = _make_team(isolated_home, "alpha")
    _spawn_task("task-other", team="alpha2")
    _spawn_task("task-other-agent", agent_id="worker@alpha2")
    _spawn_task("task-no-team", team="")

    result = remove_team("alpha")

    assert result["removed"] is True
    assert not alpha.exists()


def test_completed_or_killed_task_does_not_block_removal(isolated_home: Path) -> None:
    team_dir = _make_team(isolated_home, "alpha")
    _spawn_task("task-done", team="alpha", status="completed")
    _spawn_task("task-killed", agent_id="worker@alpha", status="killed")

    result = remove_team("alpha")

    assert result["removed"] is True
    assert not team_dir.exists()


def test_task_manager_failure_blocks_removal(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team_dir = _make_team(isolated_home, "alpha")

    def broken_manager() -> Any:
        raise RuntimeError("task store unavailable")

    monkeypatch.setattr(teams_store, "get_task_manager", broken_manager)

    with pytest.raises(TeamsStoreError, match="could not check running tasks"):
        remove_team("alpha")

    assert team_dir.exists()


def test_task_with_non_dict_metadata_is_ignored(isolated_home: Path) -> None:
    team_dir = _make_team(isolated_home, "alpha")
    record = _spawn_task("task-weird", team="")
    record.metadata = "not-a-dict"  # type: ignore[assignment]

    result = remove_team("alpha")

    assert result["removed"] is True
    assert not team_dir.exists()


# ---------------------------------------------------------------------------
# Failure handling
# ---------------------------------------------------------------------------


def test_rmtree_failure_is_wrapped_and_preserves_team(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    team_dir = _make_team(isolated_home, "alpha")

    def broken_rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        raise OSError("permission denied on " + str(path))

    monkeypatch.setattr(shutil, "rmtree", broken_rmtree)

    with pytest.raises(TeamsStoreError, match="failed to remove team alpha"):
        remove_team("alpha")

    assert (team_dir / "team.json").exists()
