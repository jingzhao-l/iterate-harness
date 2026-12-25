"""Sessions & recovery workbench HTTP route tests (design §17.3 P26).

Pins the console contract: read-only inventory projection shared with
``ih sessions list|validate|show``, detail lookup with 404 suggestions, and
controlled removal requiring ``confirm=true``, refusing symlinks (409), and
recorded in the audit log.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from iterate_harness.api.usage import UsageSnapshot
from iterate_harness.engine.messages import ConversationMessage, TextBlock
from iterate_harness.services.session_storage import (
    get_project_session_dir,
    resolve_project_session_dir,
    save_session_snapshot,
)
from iterate_harness.web.api import create_app
from iterate_harness.web.security import AuditLog


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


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


def _payload(session_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "session_id": session_id,
        "cwd": "/repo",
        "model": "claude-test",
        "system_prompt": "system",
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "fix login"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "done"}]},
        ],
        "usage": {},
        "tool_metadata": {},
        "created_at": 1_700_000_000.0,
        "summary": "fix login",
        "message_count": 2,
    }
    base.update(overrides)
    return base


def _write(directory: Path, name: str, payload: Any) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return target


def test_get_sessions_is_read_only_on_empty_project(
    client: TestClient, project: Path, isolated_data: Path
) -> None:
    response = client.get("/api/v1/sessions", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["project_root"] == str(project.resolve())
    assert payload["sessions"] == []
    assert payload["sessions_dir_exists"] is False
    assert payload["problems"] == []
    assert payload["resume"]["available"] is False
    assert payload["resume"]["mode"] == "none"
    assert payload["summary"]["severity"] == "ok"
    assert not isolated_data.exists()
    assert not (project / ".iterate").exists()


def test_get_sessions_projects_saved_snapshot(
    client: TestClient, project: Path
) -> None:
    save_session_snapshot(
        cwd=project,
        model="claude-test",
        system_prompt="system",
        messages=[ConversationMessage(role="user", content=[TextBlock(text="hello")])],
        usage=UsageSnapshot(input_tokens=1, output_tokens=2),
        session_id="web-1",
    )

    response = client.get("/api/v1/sessions", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["session_count"] == 1
    row = payload["sessions"][0]
    assert row["session_id"] == "web-1"
    assert row["is_latest"] is True
    assert row["resumable"] is True
    assert payload["resume"]["mode"] == "session"
    assert payload["resume"]["session_command"] == "ih iterate resume --session web-1"


def test_get_sessions_surfaces_corrupt_snapshot_problems(
    client: TestClient, project: Path
) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "session-broken.json", "{not json")

    response = client.get("/api/v1/sessions", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["corrupt_count"] == 1
    assert payload["summary"]["severity"] == "error"
    assert payload["problems"][0]["kind"] == "session_json"
    assert payload["problems"][0]["severity"] == "error"
    assert payload["problems"][0]["remedy"]


def test_get_session_detail_returns_roles_tools_and_preview(
    client: TestClient, project: Path
) -> None:
    directory = get_project_session_dir(project)
    _write(
        directory,
        "session-detail-1.json",
        _payload(
            "detail-1",
            summary="",
            tool_metadata={"iterate_state": {"rounds_seen": 2, "mode": "full"}},
            messages=[
                {"role": "user", "content": [{"type": "text", "text": "find bugs"}]},
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "checking"},
                        {"type": "tool_use", "id": "toolu_1", "name": "bash", "input": {}},
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "ok"}
                    ],
                },
            ],
        ),
    )

    response = client.get(
        "/api/v1/sessions/detail",
        params={"project_root": str(project), "session_id": "detail-1"},
    )

    assert response.status_code == 200
    detail = response.json()
    assert detail["project_root"] == str(project.resolve())
    assert detail["session_id"] == "detail-1"
    assert detail["summary"] == "find bugs"
    assert detail["roles"] == {"user": 2, "assistant": 1}
    assert detail["tool_call_count"] == 1
    assert detail["tool_result_count"] == 1
    assert detail["resume_command"] == "ih iterate resume --session detail-1"
    assert detail["show_command"] == "ih sessions show detail-1"
    assert detail["iterate_state"]["round"] == 2
    assert detail["messages"][1]["tool_calls"] == ["bash"]
    assert detail["messages"][2]["tool_results"] == 1


def test_get_session_detail_latest_uses_latest_payload(
    client: TestClient, project: Path
) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "latest.json", _payload("only-latest"))

    response = client.get(
        "/api/v1/sessions/detail",
        params={"project_root": str(project), "session_id": "latest"},
    )

    assert response.status_code == 200
    detail = response.json()
    assert detail["session_id"] == "only-latest"
    assert detail["resume_command"] == "ih iterate resume --session only-latest"


def test_get_session_detail_missing_returns_404_with_suggestions(
    client: TestClient, project: Path
) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "session-present.json", _payload("present"))

    response = client.get(
        "/api/v1/sessions/detail",
        params={"project_root": str(project), "session_id": "absent"},
    )

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert "absent" in detail
    assert "present" in detail


def test_get_session_detail_empty_project_404_explains(
    client: TestClient, project: Path
) -> None:
    response = client.get(
        "/api/v1/sessions/detail",
        params={"project_root": str(project), "session_id": "absent"},
    )
    assert response.status_code == 404
    assert "没有已保存的会话" in response.json()["detail"]


@pytest.mark.parametrize("bad_id", ["../etc", "a/b", "a b", "id;rm"])
def test_get_session_detail_rejects_invalid_id(
    client: TestClient, project: Path, bad_id: str
) -> None:
    response = client.get(
        "/api/v1/sessions/detail",
        params={"project_root": str(project), "session_id": bad_id},
    )
    assert response.status_code == 422


def test_delete_session_requires_confirm(
    client: TestClient, project: Path
) -> None:
    directory = get_project_session_dir(project)
    target = _write(directory, "session-keep.json", _payload("keep"))

    response = client.delete(
        "/api/v1/sessions", params={"project_root": str(project), "session_id": "keep"}
    )

    assert response.status_code == 422
    assert "confirm=true" in response.json()["detail"]
    assert target.exists()


def test_delete_session_removes_snapshot_and_audits(
    client: TestClient, project: Path
) -> None:
    directory = get_project_session_dir(project)
    named = _write(directory, "session-target.json", _payload("target"))
    latest = _write(directory, "latest.json", _payload("target"))
    other = _write(directory, "session-other.json", _payload("other"))

    response = client.delete(
        "/api/v1/sessions",
        params={
            "project_root": str(project),
            "session_id": "target",
            "confirm": "true",
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "ok"
    assert result["detail"]["session_id"] == "target"
    assert result["detail"]["removed_files"] == ["session-target.json", "latest.json"]
    assert result["detail"]["latest_removed"] is True
    assert not named.exists()
    assert not latest.exists()
    assert other.exists()

    entries = AuditLog(project).entries()
    assert entries[-1]["action"] == "sessions.remove"
    assert entries[-1]["target"] == "target"
    assert entries[-1]["summary"]["removed_files"] == [
        "session-target.json",
        "latest.json",
    ]


def test_delete_session_unknown_returns_404_with_suggestions(
    client: TestClient, project: Path
) -> None:
    directory = get_project_session_dir(project)
    _write(directory, "session-present.json", _payload("present"))

    response = client.delete(
        "/api/v1/sessions",
        params={
            "project_root": str(project),
            "session_id": "absent",
            "confirm": "true",
        },
    )

    assert response.status_code == 404
    assert "present" in response.json()["detail"]


@pytest.mark.parametrize("bad_id", ["latest", "../etc", "a b"])
def test_delete_session_rejects_invalid_id(
    client: TestClient, project: Path, bad_id: str
) -> None:
    get_project_session_dir(project)
    response = client.delete(
        "/api/v1/sessions",
        params={
            "project_root": str(project),
            "session_id": bad_id,
            "confirm": "true",
        },
    )
    assert response.status_code == 422


def test_delete_session_symlink_target_returns_409(
    client: TestClient, project: Path, tmp_path: Path
) -> None:
    directory = get_project_session_dir(project)
    victim = tmp_path / "victim.json"
    _write(tmp_path, "victim.json", _payload("target"))
    (directory / "session-target.json").symlink_to(victim)

    response = client.delete(
        "/api/v1/sessions",
        params={
            "project_root": str(project),
            "session_id": "target",
            "confirm": "true",
        },
    )

    assert response.status_code == 409
    assert victim.exists()
    assert (directory / "session-target.json").is_symlink()


def test_delete_session_symlinked_sessions_dir_returns_409(
    client: TestClient, project: Path, tmp_path: Path
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    _write(real, "session-target.json", _payload("target"))
    (tmp_path / "data" / "sessions").mkdir(parents=True)
    resolve_project_session_dir(project).symlink_to(real, target_is_directory=True)

    response = client.delete(
        "/api/v1/sessions",
        params={
            "project_root": str(project),
            "session_id": "target",
            "confirm": "true",
        },
    )

    assert response.status_code == 409
    assert (real / "session-target.json").exists()
