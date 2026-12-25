"""Tests for session persistence."""

from __future__ import annotations

import json
from pathlib import Path

from iterate_harness.api.usage import UsageSnapshot
from iterate_harness.engine.messages import ConversationMessage, TextBlock
from iterate_harness.services.session_storage import (
    export_session_markdown,
    get_project_session_dir,
    list_session_snapshots,
    load_session_by_id,
    load_session_snapshot,
    save_session_snapshot,
)


def test_save_and_load_session_snapshot(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()

    path = save_session_snapshot(
        cwd=project,
        model="claude-test",
        system_prompt="system",
        messages=[ConversationMessage(role="user", content=[TextBlock(text="hello")])],
        usage=UsageSnapshot(input_tokens=1, output_tokens=2),
        tool_metadata={
            "task_focus_state": {"goal": "Fix compact carry-over"},
            "recent_verified_work": ["Focused session storage test passed"],
        },
    )

    assert path.exists()
    snapshot = load_session_snapshot(project)
    assert snapshot is not None
    assert snapshot["model"] == "claude-test"
    assert snapshot["usage"]["output_tokens"] == 2
    assert snapshot["tool_metadata"]["task_focus_state"]["goal"] == "Fix compact carry-over"
    assert snapshot["tool_metadata"]["recent_verified_work"] == ["Focused session storage test passed"]


def test_export_session_markdown(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()

    path = export_session_markdown(
        cwd=project,
        messages=[
            ConversationMessage(role="user", content=[TextBlock(text="hello")]),
            ConversationMessage(role="assistant", content=[TextBlock(text="world")]),
        ],
    )

    assert path.exists()
    content = path.read_text(encoding="utf-8")
    assert "IterateHarness Session Transcript" in content
    assert "hello" in content
    assert "world" in content


def test_load_session_snapshot_sanitizes_legacy_empty_assistant_messages(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()

    target_dir = get_project_session_dir(project)
    payload = {
        "session_id": "legacy123",
        "cwd": str(project),
        "model": "claude-test",
        "system_prompt": "system",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "hello"}]},
            {"role": "assistant", "content": None},
            {"role": "assistant", "content": []},
            {"role": "assistant", "content": [{"type": "text", "text": "world"}]},
        ],
        "usage": {"input_tokens": 1, "output_tokens": 1},
        "tool_metadata": {},
        "created_at": 1.0,
        "summary": "hello",
        "message_count": 4,
    }
    (target_dir / "latest.json").write_text(json.dumps(payload), encoding="utf-8")

    snapshot = load_session_snapshot(project)
    assert snapshot is not None
    assert snapshot["message_count"] == 2
    assert [message["role"] for message in snapshot["messages"]] == ["user", "assistant"]
    assert snapshot["messages"][1]["content"][0]["text"] == "world"


def test_list_session_snapshots_tolerates_corrupt_created_at(tmp_path: Path, monkeypatch):
    """A foreign/corrupt session file with a non-numeric ``created_at`` must not
    crash listing (mixed-type sort) or timestamp rendering."""
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()
    target_dir = get_project_session_dir(project)

    base = {
        "cwd": str(project),
        "model": "claude-test",
        "system_prompt": "system",
        "messages": [],
        "usage": {"input_tokens": 0, "output_tokens": 0},
        "tool_metadata": {},
    }
    good = {**base, "session_id": "good", "created_at": 2.0, "summary": "good"}

    # corrupt created_at as a human-readable string (the sort breaker)
    string_ts = {**base, "session_id": "string", "created_at": "2026-09-05T00:00:00Z", "summary": "string"}

    # None (missing) created_at
    none_ts = {**base, "session_id": "none", "summary": "none"}

    for sid, payload in (("good", good), ("string", string_ts), ("none", none_ts)):
        (target_dir / f"session-{sid}.json").write_text(json.dumps(payload), encoding="utf-8")

    sessions = list_session_snapshots(project, limit=10)
    assert len(sessions) == 3
    ids = {session["session_id"] for session in sessions}
    assert ids == {"good", "string", "none"}
    # All coerced to numeric epoch floats (no mixed-type sort crash).
    for session in sessions:
        assert isinstance(session["created_at"], float)
    # Descending by created_at.
    timestamps = [session["created_at"] for session in sessions]
    assert timestamps == sorted(timestamps, reverse=True)


def test_load_session_snapshot_returns_none_when_file_missing(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "empty-repo"
    project.mkdir()
    # No save has been done; latest.json does not exist.  Before the TOCTOU
    # fix, this path had an exists()-then-read race that could raise or
    # follow a symlink.  After the fix, a non-existent file simply returns
    # None.
    assert load_session_snapshot(project) is None


def test_load_session_snapshot_tolerates_corrupt_json_file(tmp_path: Path, monkeypatch):
    """A truncated/corrupt session file on disk must not crash resume or list:
    ``load_session_snapshot`` returns None and ``list_session_snapshots`` skips
    the file, so one bad snapshot can never brick the whole session UI."""
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "corrupt-repo"
    project.mkdir()
    target_dir = get_project_session_dir(project)

    # Corrupt latest.json (truncated mid-document) plus a corrupt history file.
    (target_dir / "latest.json").write_text('{"cwd": "', encoding="utf-8")
    (target_dir / "session-broken.json").write_text("\x00\x01\x02 not json", encoding="utf-8")

    assert load_session_snapshot(project) is None

    # Also a well-formed sibling history so listing still yields something good.
    base = {
        "cwd": str(project),
        "session_id": "good",
        "created_at": 1.0,
        "model": "claude-test",
        "system_prompt": "system",
        "messages": [],
        "usage": {"input_tokens": 0, "output_tokens": 0},
        "tool_metadata": {},
    }
    (target_dir / "session-good.json").write_text(json.dumps(base), encoding="utf-8")
    sessions = list_session_snapshots(project, limit=10)
    assert [s["session_id"] for s in sessions] == ["good"], "corrupt files must be skipped, good ones kept"

    # And load_session_by_id for the corrupt id returns None rather than raising.
    assert load_session_by_id(project, "broken") is None


def test_load_session_by_id_returns_none_for_missing_session(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "empty-repo"
    project.mkdir()
    assert load_session_by_id(project, "nonexistent") is None
    assert load_session_by_id(project, "latest") is None


def test_read_only_session_loaders_do_not_create_data_dirs(tmp_path: Path, monkeypatch):
    """Inspecting sessions must not materialise ITERATE_DATA_DIR / sessions."""
    data_dir = tmp_path / "never-created"
    monkeypatch.setenv("ITERATE_DATA_DIR", str(data_dir))
    project = tmp_path / "repo"
    project.mkdir()

    assert list_session_snapshots(project, limit=10) == []
    assert load_session_snapshot(project) is None
    assert load_session_by_id(project, "missing") is None
    assert load_session_by_id(project, "latest") is None
    assert not data_dir.exists()


def test_list_session_snapshots_tolerates_malformed_field_shapes(tmp_path: Path, monkeypatch):
    """Foreign/corrupt snapshots with non-list messages, non-string summary/model/id
    and non-numeric message_count/created_at must never raise."""
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()
    target_dir = get_project_session_dir(project)

    foreign = {
        "session_id": 456,
        "messages": "oops-not-a-list",
        "summary": 123,
        "model": ["not", "a", "string"],
        "message_count": "lots",
        "created_at": {"bad": True},
    }
    (target_dir / "session-foreign.json").write_text(json.dumps(foreign), encoding="utf-8")

    string_content = {
        "session_id": "plain",
        "messages": [{"role": "user", "content": "plain string content"}],
        "summary": None,
        "model": None,
        "message_count": -4,
        "created_at": "not-a-timestamp",
    }
    (target_dir / "session-plain.json").write_text(
        json.dumps(string_content), encoding="utf-8"
    )

    sessions = list_session_snapshots(project, limit=10)
    by_id = {row["session_id"]: row for row in sessions}
    assert set(by_id) == {"foreign", "plain"}
    assert by_id["foreign"]["summary"] == ""
    assert by_id["foreign"]["message_count"] == 0
    assert by_id["foreign"]["model"] == ""
    assert by_id["plain"]["summary"] == "plain string content"
    assert by_id["plain"]["message_count"] == 1
    assert isinstance(by_id["plain"]["created_at"], float)
    # String content is malformed for ConversationMessage: listing tolerates
    # it (and derives the summary), but loading it for resume returns None
    # instead of raising a validation error.
    assert load_session_by_id(project, "plain") is None


def test_loaders_reject_non_list_messages(tmp_path: Path, monkeypatch):
    """A payload whose messages field is not a list is corrupt: both latest and
    by-id loaders return None instead of handing a non-list to the resume path."""
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()
    target_dir = get_project_session_dir(project)
    payload = {
        "session_id": "broken",
        "model": "claude-test",
        "messages": "not-a-list",
        "summary": "broken",
    }
    raw = json.dumps(payload)
    (target_dir / "session-broken.json").write_text(raw, encoding="utf-8")
    (target_dir / "latest.json").write_text(raw, encoding="utf-8")

    assert load_session_by_id(project, "broken") is None
    assert load_session_snapshot(project) is None
    sessions = list_session_snapshots(project, limit=10)
    assert [row["session_id"] for row in sessions] == ["broken"]
    assert sessions[0]["message_count"] == 0
