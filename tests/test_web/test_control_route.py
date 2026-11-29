"""Integration tests for the cross-process control routes (design §11.4.3).

The routes wrap the same on-disk channel ``ih iterate control`` uses, so a
headless run started in a terminal can be inspected and nudged/stopped from
the WebUI. These tests drive the real channel (no mocks): a run is published
with ``begin_run``, commands are appended through the HTTP API, and the same
files the engine consumes are read back.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.iterate import control
from iterate_harness.web.api import create_app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _begin(root: Path) -> str:
    return control.begin_run(root)


def _audit_entries(root: Path) -> list[dict[str, object]]:
    path = root / ".iterate" / "web-audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


class TestControlStatus:
    def test_idle_project_is_not_active(self, client: TestClient, tmp_path: Path) -> None:
        body = client.get("/api/v1/control/status", params={"project_root": str(tmp_path)})
        assert body.status_code == 200
        payload = body.json()
        assert payload["active"] is False
        assert payload["controllable"] is False
        assert payload["leaseActive"] is False
        assert payload["pendingCount"] == 0
        assert payload["run"] is None

    def test_live_run_is_reported_with_pending_commands(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        run_id = _begin(tmp_path)
        control.append_command(tmp_path, "nudge", "focus on auth")

        body = client.get("/api/v1/control/status", params={"project_root": str(tmp_path)})
        assert body.status_code == 200
        payload = body.json()
        assert payload["active"] is True
        assert payload["controllable"] is True
        assert payload["run"]["run_id"] == run_id
        assert payload["run"]["role"] == "console"
        assert payload["pendingCount"] == 1
        assert payload["pending"][0]["kind"] == "nudge"
        assert payload["pending"][0]["content"] == "focus on auth"

    def test_status_is_read_only(self, client: TestClient, tmp_path: Path) -> None:
        _begin(tmp_path)
        before = sorted(p.name for p in (tmp_path / ".iterate").iterdir())
        client.get("/api/v1/control/status", params={"project_root": str(tmp_path)})
        after = sorted(p.name for p in (tmp_path / ".iterate").iterdir())
        assert before == after

    def test_missing_root_is_404(self, client: TestClient, tmp_path: Path) -> None:
        body = client.get(
            "/api/v1/control/status",
            params={"project_root": str(tmp_path / "nope")},
        )
        assert body.status_code == 404

    def test_finished_run_is_not_active(self, client: TestClient, tmp_path: Path) -> None:
        run_id = _begin(tmp_path)
        control.end_run(tmp_path, run_id)
        payload = client.get(
            "/api/v1/control/status", params={"project_root": str(tmp_path)}
        ).json()
        assert payload["active"] is False
        assert payload["run"]["status"] == "finished"


class TestControlCommand:
    def test_nudge_is_queued_and_audited(self, client: TestClient, tmp_path: Path) -> None:
        _begin(tmp_path)
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": "nudge", "content": "focus the next round on auth"},
        )
        assert body.status_code == 200
        payload = body.json()
        assert payload["ok"] is True
        assert payload["action"] == "nudge"
        assert payload["command"]["content"] == "focus the next round on auth"
        assert payload["pendingCount"] == 1
        assert [c.content for c in control.read_pending(tmp_path)] == [
            "focus the next round on auth"
        ]
        entries = _audit_entries(tmp_path)
        assert entries[-1]["action"] == "run.control"
        assert entries[-1]["target"] == "nudge"
        assert entries[-1]["summary"]["contentChars"] == len(
            "focus the next round on auth"
        )

    def test_pause_does_not_require_confirmation(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        _begin(tmp_path)
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": "pause", "content": "reviewing the plan"},
        )
        assert body.status_code == 200
        assert body.json()["action"] == "pause"
        assert control.read_pending(tmp_path)[0].kind == "pause"

    @pytest.mark.parametrize("action", ["stop", "clear"])
    def test_destructive_actions_require_confirm(
        self, client: TestClient, tmp_path: Path, action: str
    ) -> None:
        _begin(tmp_path)
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": action},
        )
        assert body.status_code == 422
        assert "confirm=true" in body.json()["detail"]
        assert control.read_pending(tmp_path) == []

    def test_stop_with_confirmation_is_queued(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        _begin(tmp_path)
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": "stop", "content": "operator stopped from console", "confirm": True},
        )
        assert body.status_code == 200
        command = control.read_pending(tmp_path)[0]
        assert command.kind == "stop"
        assert command.content == "operator stopped from console"

    def test_clear_drops_pending_commands(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        _begin(tmp_path)
        control.append_command(tmp_path, "nudge", "one")
        control.append_command(tmp_path, "nudge", "two")
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": "clear", "confirm": True},
        )
        assert body.status_code == 200
        payload = body.json()
        assert payload["cleared"] == 2
        assert payload["pendingCount"] == 0
        assert control.read_pending(tmp_path) == []

    def test_command_without_a_live_run_is_409(self, client: TestClient, tmp_path: Path) -> None:
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": "nudge", "content": "late"},
        )
        assert body.status_code == 409
        assert "No iterate run is active" in body.json()["detail"]
        assert "ih iterate run" in body.json()["detail"]

    def test_empty_nudge_is_rejected(self, client: TestClient, tmp_path: Path) -> None:
        _begin(tmp_path)
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": "nudge", "content": "   "},
        )
        assert body.status_code == 422
        assert "needs instruction text" in body.json()["detail"]

    def test_overlong_nudge_is_rejected(self, client: TestClient, tmp_path: Path) -> None:
        _begin(tmp_path)
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": "nudge", "content": "x" * (control.MAX_CONTENT_CHARS + 1)},
        )
        assert body.status_code == 422
        assert "limit is" in body.json()["detail"]

    def test_unknown_action_is_422(self, client: TestClient, tmp_path: Path) -> None:
        _begin(tmp_path)
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path)},
            json={"action": "explode"},
        )
        assert body.status_code == 422

    def test_missing_root_is_404(self, client: TestClient, tmp_path: Path) -> None:
        body = client.post(
            "/api/v1/control/command",
            params={"project_root": str(tmp_path / "nope")},
            json={"action": "nudge", "content": "hi"},
        )
        assert body.status_code == 404
