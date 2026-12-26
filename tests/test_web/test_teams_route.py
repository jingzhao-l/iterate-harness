"""Teams & Swarm workbench HTTP route tests (design §17.3 P27).

Pins the console contract: read-only inventory projection shared with
``ih teams list|validate|show``, detail lookup with 404 suggestions and 422
for unsafe names, and controlled removal requiring ``confirm=true``, refusing
symlinks/non-directories and teams with running background tasks (409), and
recorded in the audit log.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from iterate_harness.tasks.manager import get_task_manager, reset_task_manager
from iterate_harness.web import security
from iterate_harness.web.api import create_app
from iterate_harness.web.security import AuditLog


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    reset_task_manager()
    yield tmp_path
    reset_task_manager()


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _teams_root(home: Path) -> Path:
    return home / ".iterate-harness" / "teams"


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return path


def _member(agent_id: str, name: str, status: str = "active") -> dict[str, Any]:
    return {
        "agent_id": agent_id,
        "name": name,
        "backend_type": "in_process",
        "status": status,
        "is_active": status == "active",
        "joined_at": 1_700_000_100.0,
        "worktree_path": None,
    }


def _team(name: str = "alpha", **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": name,
        "description": "alpha delivery",
        "created_at": 1_700_000_000.0,
        "lead_agent_id": f"lead@{name}",
        "lead_session_id": "sess-1",
        "hidden_pane_ids": [],
        "members": {
            f"lead@{name}": _member(f"lead@{name}", "lead"),
            f"worker@{name}": _member(f"worker@{name}", "worker", "idle"),
        },
        "team_allowed_paths": [
            {
                "path": "/repo/src",
                "tool_name": "Edit",
                "added_by": f"lead@{name}",
                "added_at": 1_700_000_010.0,
            }
        ],
        "allowed_paths": ["/repo/docs"],
        "metadata": {"repo": "demo"},
    }
    payload.update(overrides)
    return payload


def _permission(request_id: str = "req-1") -> dict[str, Any]:
    return {
        "id": request_id,
        "worker_id": "worker@alpha",
        "worker_name": "worker",
        "team_name": "alpha",
        "tool_name": "Bash",
        "tool_use_id": "toolu_1",
        "description": "run tests",
        "input": {"command": "pytest"},
        "status": "pending",
        "created_at": 1_700_000_200.0,
    }


def _message(message_id: str = "m-1") -> dict[str, Any]:
    return {
        "id": message_id,
        "type": "user_message",
        "sender": "lead@alpha",
        "recipient": "worker@alpha",
        "payload": {"content": "please review"},
        "timestamp": 1_700_000_300.0,
        "read": False,
    }


def _make_team(home: Path, name: str = "alpha") -> Path:
    team_dir = _teams_root(home) / name
    _write_json(team_dir / "team.json", _team(name))
    _write_json(
        team_dir / "permissions" / "pending" / "req-1.json", _permission()
    )
    _write_json(
        team_dir / "agents" / f"worker@{name}" / "inbox" / "m1.json",
        _message(),
    )
    return team_dir


# ---------------------------------------------------------------------------
# GET /api/v1/teams
# ---------------------------------------------------------------------------


def test_get_teams_is_read_only_on_empty_home(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    response = client.get("/api/v1/teams", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["teams_root"] == str(_teams_root(isolated_home))
    assert payload["teams_root_exists"] is False
    assert payload["teams"] == []
    assert payload["problems"] == []
    assert payload["summary"]["team_count"] == 0
    assert payload["summary"]["severity"] == "ok"
    assert payload["commands"]["validate"] == "ih teams validate"
    assert payload["generated_at"]
    assert not (isolated_home / ".iterate-harness").exists()
    assert not (isolated_home / "data").exists()
    assert not (project / ".iterate").exists()


def test_get_teams_projects_persisted_teams(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    _make_team(isolated_home, "alpha")

    response = client.get("/api/v1/teams", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["teams_root_exists"] is True
    summary = payload["summary"]
    assert summary["team_count"] == 1
    assert summary["valid_team_count"] == 1
    assert summary["member_count"] == 2
    assert summary["pending_permission_count"] == 1
    assert summary["unread_message_count"] == 1
    assert summary["severity"] == "ok"
    assert payload["problems"] == []

    row = payload["teams"][0]
    assert row["name"] == "alpha"
    assert row["valid"] is True
    assert row["corrupt"] is False
    assert row["lead"]["name"] == "lead"
    assert row["member_count"] == 2
    assert row["permissions"]["pending"][0]["id"] == "req-1"
    assert row["inboxes"][0]["unread_previews"][0]["summary"] == "please review"
    assert row["team_allowed_paths"][0]["path"] == "/repo/src"
    assert row["metadata"] == {"repo": "demo"}
    assert row["commands"]["show"] == "ih teams show alpha"


def test_get_teams_surfaces_corrupt_entries_with_remedy(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    _write_json(_teams_root(isolated_home) / "broken" / "team.json", "{not json")
    _write_json(
        _teams_root(isolated_home) / "broken" / "permissions" / "pending" / "x.json",
        "{bad",
    )
    _write_json(
        _teams_root(isolated_home) / "broken" / "agents" / "ghost@broken" / "inbox" / "m.json",
        "{bad",
    )

    response = client.get("/api/v1/teams", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["severity"] == "error"
    assert payload["summary"]["corrupt_team_count"] == 1
    assert payload["summary"]["problem_count"] == len(payload["problems"])
    assert payload["summary"]["corrupt_message_count"] == 1
    row = payload["teams"][0]
    assert row["valid"] is False
    assert row["corrupt"] is True
    assert row["team_file_valid"] is False
    assert row["permissions"]["corrupt_count"] == 1
    assert row["inboxes"][0]["corrupt"] == 1
    kinds = {problem["kind"] for problem in payload["problems"]}
    assert {"team_json", "permission_json", "message_json"} <= kinds
    for problem in payload["problems"]:
        assert problem["section"] == "teams"
        assert problem["remedy"]


# ---------------------------------------------------------------------------
# GET /api/v1/teams/detail
# ---------------------------------------------------------------------------


def test_get_team_detail_returns_team_and_filtered_problems(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    _make_team(isolated_home, "alpha")
    # A second team with a problem that must not leak into alpha's detail.
    _write_json(
        _teams_root(isolated_home) / "beta" / "team.json", "{broken"
    )

    response = client.get(
        "/api/v1/teams/detail",
        params={"project_root": str(project), "name": "alpha"},
    )

    assert response.status_code == 200
    detail = response.json()
    assert detail["team"]["name"] == "alpha"
    assert detail["teams_root"] == str(_teams_root(isolated_home))
    assert detail["problems"] == []
    assert detail["commands"] == {
        "show": "ih teams show alpha",
        "remove": "ih teams remove alpha --yes",
        "validate": "ih teams validate",
        "export": "ih teams export --format markdown",
    }
    assert detail["team"]["members"][0]["agent_id"] == "lead@alpha"


def test_get_team_detail_includes_only_that_teams_problems(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    _write_json(
        _teams_root(isolated_home) / "alpha" / "team.json",
        _team("alpha", lead_agent_id="ghost@alpha"),
    )
    _write_json(
        _teams_root(isolated_home) / "beta" / "team.json", "{broken"
    )

    response = client.get(
        "/api/v1/teams/detail",
        params={"project_root": str(project), "name": "alpha"},
    )

    assert response.status_code == 200
    detail = response.json()
    assert [p["kind"] for p in detail["problems"]] == ["team_lead_missing"]
    assert detail["problems"][0]["target"] == "alpha/team.json"
    assert detail["team"]["lead"]["present"] is False


def test_get_team_detail_missing_returns_404_with_suggestions(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    _make_team(isolated_home, "alpha")
    _make_team(isolated_home, "beta")

    response = client.get(
        "/api/v1/teams/detail",
        params={"project_root": str(project), "name": "absent"},
    )

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert "absent" in detail
    assert "可用团队：" in detail
    assert "alpha" in detail and "beta" in detail


def test_get_team_detail_empty_home_404_explains(
    client: TestClient, project: Path
) -> None:
    response = client.get(
        "/api/v1/teams/detail",
        params={"project_root": str(project), "name": "absent"},
    )
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert "absent" in detail
    assert "当前没有任何持久化团队" in detail


@pytest.mark.parametrize(
    "bad_name", ["../etc", "a/b", "a\\b", "..", ".", "   "]
)
def test_get_team_detail_rejects_invalid_names(
    client: TestClient, project: Path, bad_name: str
) -> None:
    response = client.get(
        "/api/v1/teams/detail",
        params={"project_root": str(project), "name": bad_name},
    )
    assert response.status_code == 422
    assert "invalid team name" in response.json()["detail"]


def test_get_team_detail_requires_name_param(
    client: TestClient, project: Path
) -> None:
    response = client.get(
        "/api/v1/teams/detail", params={"project_root": str(project)}
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# DELETE /api/v1/teams
# ---------------------------------------------------------------------------


def test_delete_team_requires_confirm(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    team_dir = _make_team(isolated_home, "alpha")

    omitted = client.delete(
        "/api/v1/teams",
        params={"project_root": str(project), "name": "alpha"},
    )
    assert omitted.status_code == 422
    assert "confirm=true" in omitted.json()["detail"]
    assert team_dir.exists()

    explicit_false = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "alpha",
            "confirm": "false",
        },
    )
    assert explicit_false.status_code == 422
    assert team_dir.exists()


def test_delete_team_removes_directory_and_audits(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    alpha = _make_team(isolated_home, "alpha")
    beta = _make_team(isolated_home, "beta")

    response = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "alpha",
            "confirm": "true",
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "ok"
    assert "alpha" in result["message"]
    assert result["target"] == str(alpha)
    detail = result["detail"]
    assert detail["team"] == "alpha"
    assert detail["dir"] == str(alpha)
    assert detail["removed_file_count"] == len(detail["removed_files"])
    assert detail["removed_files"] == [
        "agents/worker@alpha/inbox/m1.json",
        "permissions/pending/req-1.json",
        "team.json",
    ]
    assert not alpha.exists()
    assert beta.exists()

    entries = AuditLog(project).entries()
    assert entries[-1]["action"] == "teams.remove"
    assert entries[-1]["target"] == "alpha"
    assert entries[-1]["summary"] == {
        "removed_files": detail["removed_files"],
        "removed_file_count": len(detail["removed_files"]),
    }


def test_delete_team_unknown_returns_404_with_suggestions(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    _make_team(isolated_home, "present")

    response = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "absent",
            "confirm": "true",
        },
    )

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert "team not found: absent" in detail
    assert "present" in detail


def test_delete_team_unknown_on_empty_home_404_explains(
    client: TestClient, project: Path
) -> None:
    response = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "absent",
            "confirm": "true",
        },
    )
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert "absent" in detail
    assert "当前没有任何持久化团队" in detail


@pytest.mark.parametrize("bad_name", ["../etc", "a/b", "a\\b", ".."])
def test_delete_team_rejects_invalid_names(
    client: TestClient, project: Path, isolated_home: Path, bad_name: str
) -> None:
    victim = _make_team(isolated_home, "victim")
    response = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": bad_name,
            "confirm": "true",
        },
    )
    assert response.status_code == 422
    assert "invalid team name" in response.json()["detail"]
    assert victim.exists()


def test_delete_team_with_running_task_returns_409(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    team_dir = _make_team(isolated_home, "alpha")
    record = get_task_manager().register_in_process_task(
        "task-live",
        task_type="in_process_teammate",
        description="teammate",
        cwd=str(project),
        prompt="kickoff",
        agent_id="worker@alpha",
        team="alpha",
    )
    record.status = "running"

    response = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "alpha",
            "confirm": "true",
        },
    )

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "task-live" in detail
    assert "still running" in detail
    assert team_dir.exists()
    assert AuditLog(project).entries() == []


def test_delete_team_symlink_target_returns_409(
    client: TestClient, project: Path, isolated_home: Path, tmp_path: Path
) -> None:
    real = tmp_path / "real-alpha"
    victim = _write_json(real / "team.json", _team("alpha"))
    root = _teams_root(isolated_home)
    root.mkdir(parents=True)
    (root / "alpha").symlink_to(real, target_is_directory=True)

    response = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "alpha",
            "confirm": "true",
        },
    )

    assert response.status_code == 409
    assert "symlinked team directory" in response.json()["detail"]
    assert victim.exists()
    assert (root / "alpha").is_symlink()
    assert AuditLog(project).entries() == []


def test_delete_team_symlinked_teams_root_returns_409(
    client: TestClient, project: Path, isolated_home: Path, tmp_path: Path
) -> None:
    real = tmp_path / "real-teams"
    victim = _write_json(real / "alpha" / "team.json", _team("alpha"))
    root = _teams_root(isolated_home)
    root.parent.mkdir(parents=True, exist_ok=True)
    root.symlink_to(real, target_is_directory=True)

    response = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "alpha",
            "confirm": "true",
        },
    )

    assert response.status_code == 409
    assert "symlinked teams root" in response.json()["detail"]
    assert victim.exists()
    assert root.is_symlink()


def test_delete_team_non_directory_target_returns_409(
    client: TestClient, project: Path, isolated_home: Path
) -> None:
    root = _teams_root(isolated_home)
    root.mkdir(parents=True)
    target = root / "alpha"
    target.write_text("not a team", encoding="utf-8")

    response = client.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "alpha",
            "confirm": "true",
        },
    )

    assert response.status_code == 409
    assert "non-directory" in response.json()["detail"]
    assert target.read_text(encoding="utf-8") == "not a team"


# ---------------------------------------------------------------------------
# Auth and project-root guard
# ---------------------------------------------------------------------------


def test_teams_routes_require_token_when_configured(
    project: Path, isolated_home: Path
) -> None:
    _make_team(isolated_home, "alpha")
    secured = TestClient(create_app(token="secret-token"))

    assert (
        secured.get(
            "/api/v1/teams", params={"project_root": str(project)}
        ).status_code
        == 401
    )
    assert (
        secured.get(
            "/api/v1/teams/detail",
            params={"project_root": str(project), "name": "alpha"},
        ).status_code
        == 401
    )
    assert (
        secured.delete(
            "/api/v1/teams",
            params={
                "project_root": str(project),
                "name": "alpha",
                "confirm": "true",
            },
        ).status_code
        == 401
    )
    assert (_teams_root(isolated_home) / "alpha").exists()

    headers = {"Authorization": "Bearer secret-token"}
    ok_get = secured.get(
        "/api/v1/teams", params={"project_root": str(project)}, headers=headers
    )
    assert ok_get.status_code == 200
    ok_detail = secured.get(
        "/api/v1/teams/detail",
        params={"project_root": str(project), "name": "alpha"},
        headers=headers,
    )
    assert ok_detail.status_code == 200
    ok_delete = secured.delete(
        "/api/v1/teams",
        params={
            "project_root": str(project),
            "name": "alpha",
            "confirm": "true",
        },
        headers=headers,
    )
    assert ok_delete.status_code == 200


def test_teams_routes_reject_project_root_outside_pinned_root(
    isolated_home: Path, tmp_path: Path
) -> None:
    allowed = tmp_path / "allowed"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    _make_team(isolated_home, "alpha")
    pinned = TestClient(create_app(project_root=allowed))
    try:
        # Omitting project_root falls back to the pinned launch project.
        defaulted = pinned.get("/api/v1/teams")
        assert defaulted.status_code == 200
        assert defaulted.json()["summary"]["team_count"] == 1

        denied_get = pinned.get(
            "/api/v1/teams", params={"project_root": str(outside)}
        )
        assert denied_get.status_code == 403
        denied_detail = pinned.get(
            "/api/v1/teams/detail",
            params={"project_root": str(outside), "name": "alpha"},
        )
        assert denied_detail.status_code == 403
        denied_delete = pinned.delete(
            "/api/v1/teams",
            params={
                "project_root": str(outside),
                "name": "alpha",
                "confirm": "true",
            },
        )
        assert denied_delete.status_code == 403
        assert (_teams_root(isolated_home) / "alpha").exists()
    finally:
        security.set_allowed_roots(None)


def test_missing_project_root_returns_404(
    client: TestClient, tmp_path: Path
) -> None:
    response = client.get(
        "/api/v1/teams", params={"project_root": str(tmp_path / "missing")}
    )
    assert response.status_code == 404
    assert "Project root not found" in response.json()["detail"]
