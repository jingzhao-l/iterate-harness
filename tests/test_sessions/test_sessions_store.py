"""Controlled session-snapshot removal tests (design §17.3 P26).

Removal is narrow: only ``session-<id>.json`` and a ``latest.json`` that points
at the same id, never symlinks/non-regular files, never other snapshots, and
read-only resolution (no directory creation when nothing exists).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from iterate_harness.services.session_storage import (
    get_project_session_dir,
    resolve_project_session_dir,
)
from iterate_harness.sessions.store import (
    InvalidSessionIdError,
    SessionNotFoundError,
    SessionsStoreError,
    remove_session,
)


@pytest.fixture(autouse=True)
def isolated_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("ITERATE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    return data_dir


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _payload(session_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
        "created_at": 1.0,
        **extra,
    }


def _write(directory: Path, name: str, payload: Any) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


def test_remove_session_removes_named_and_matching_latest(project: Path) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "session-target.json", _payload("target"))
    _write(directory, "latest.json", _payload("target"))
    other = _write(directory, "session-other.json", _payload("other"))

    result = remove_session(project, "target")

    assert result["removed"] is True
    assert result["session_id"] == "target"
    assert result["session_file_removed"] is True
    assert result["latest_removed"] is True
    assert result["removed_files"] == ["session-target.json", "latest.json"]
    assert not (directory / "session-target.json").exists()
    assert not (directory / "latest.json").exists()
    assert other.exists()
    assert "已删除会话 target" in result["message"]


def test_remove_session_keeps_latest_pointing_elsewhere(project: Path) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "session-target.json", _payload("target"))
    latest = _write(directory, "latest.json", _payload("other"))

    result = remove_session(project, "target")

    assert result["session_file_removed"] is True
    assert result["latest_removed"] is False
    assert result["removed_files"] == ["session-target.json"]
    assert latest.exists()
    assert not (directory / "session-target.json").exists()


def test_remove_session_can_remove_latest_only_session(project: Path) -> None:
    directory = get_project_session_dir(project)
    latest = _write(directory, "latest.json", _payload("only"))

    result = remove_session(project, "only")

    assert result["session_file_removed"] is False
    assert result["latest_removed"] is True
    assert result["removed_files"] == ["latest.json"]
    assert not latest.exists()


def test_remove_session_ignores_malformed_latest(project: Path) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "session-target.json", _payload("target"))
    latest = directory / "latest.json"
    latest.write_text("{broken", encoding="utf-8")

    result = remove_session(project, "target")

    assert result["removed_files"] == ["session-target.json"]
    assert latest.exists()
    assert not (directory / "session-target.json").exists()


def test_remove_session_unknown_id_raises_not_found(project: Path) -> None:
    get_project_session_dir(project)
    with pytest.raises(SessionNotFoundError):
        remove_session(project, "missing")


def test_remove_session_without_sessions_dir_is_read_only(
    project: Path, isolated_data: Path
) -> None:
    with pytest.raises(SessionNotFoundError):
        remove_session(project, "missing")
    assert not isolated_data.exists()


def test_remove_session_missing_project_root(tmp_path: Path) -> None:
    with pytest.raises(SessionNotFoundError):
        remove_session(tmp_path / "nope", "abc")


@pytest.mark.parametrize(
    "bad_id",
    ["", "   ", "latest", "../etc", "a/b", "a b", "a.b", "id;rm", "会话"],
)
def test_remove_session_rejects_invalid_ids(project: Path, bad_id: str) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "session-keep.json", _payload("keep"))
    with pytest.raises(InvalidSessionIdError):
        remove_session(project, bad_id)
    assert (directory / "session-keep.json").exists()


def test_remove_session_refuses_symlinked_session_file(project: Path, tmp_path: Path) -> None:
    directory = get_project_session_dir(project)
    victim = tmp_path / "victim.json"
    _write(tmp_path, "victim.json", _payload("target"))
    (directory / "session-target.json").symlink_to(victim)

    with pytest.raises(SessionsStoreError):
        remove_session(project, "target")
    assert victim.exists()
    assert (directory / "session-target.json").is_symlink()


def test_remove_session_refuses_directory_target(project: Path) -> None:
    directory = get_project_session_dir(project)
    (directory / "session-dir.json").mkdir()
    with pytest.raises(SessionsStoreError):
        remove_session(project, "dir")
    assert (directory / "session-dir.json").is_dir()


def test_remove_session_refuses_symlinked_sessions_dir(project: Path, tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "session-target.json").write_text(
        json.dumps(_payload("target")), encoding="utf-8"
    )
    sessions_root = tmp_path / "data" / "sessions"
    sessions_root.mkdir(parents=True)
    resolve_project_session_dir(project).symlink_to(real, target_is_directory=True)

    with pytest.raises(SessionsStoreError):
        remove_session(project, "target")
    assert (real / "session-target.json").exists()


def test_remove_session_refuses_symlinked_latest(project: Path, tmp_path: Path) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "session-target.json", _payload("target"))
    victim = tmp_path / "latest-victim.json"
    _write(tmp_path, "latest-victim.json", _payload("target"))
    (directory / "latest.json").symlink_to(victim)

    with pytest.raises(SessionsStoreError):
        remove_session(project, "target")
    # Nothing was deleted: refusal happens before the named snapshot is unlinked.
    assert (directory / "session-target.json").exists()
    assert victim.exists()
