"""Tests for the WebUI launch preflight (design §18.3).

The endpoint is read-only: every test asserts a status/body shape and the
project is inspected, never started. Auth and the foreign-lease probe are
stubbed so the checks are deterministic on a machine with or without model
credentials / a live console run.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import iterate_harness.iterate.onboard_cmd as onboard_cmd
import iterate_harness.web.routes.preflight as preflight_routes
from iterate_harness.iterate.decision_log import append_entry
from iterate_harness.iterate.types import DecisionLogEntry
from iterate_harness.web.api import create_app
from iterate_harness.web.run_manager import run_manager


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def _stub_readiness(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deterministic auth/lease + a clean in-process run manager."""
    monkeypatch.setattr(onboard_cmd, "check_auth_configured", lambda: None)
    monkeypatch.setattr(preflight_routes, "foreign_driver", lambda _root: None)
    monkeypatch.setattr(run_manager, "state", "idle")
    monkeypatch.setattr(run_manager, "run_id", "")
    monkeypatch.setattr(run_manager, "mode", "")
    monkeypatch.setattr(run_manager, "round", 0)
    monkeypatch.setattr(run_manager, "project_root", "")


def _write_config(root: Path) -> None:
    (root / "iterate.config.yaml").write_text(
        "goal: improve the service\n"
        "dimensions: [correctness, security]\n"
        "max_rounds: 4\n",
        encoding="utf-8",
    )


def _git_init(root: Path) -> None:
    subprocess.run(
        ["git", "init"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


def _preflight(client: TestClient, root: Path, **params: object):
    query: dict[str, object] = {"project_root": str(root)}
    query.update(params)
    return client.get("/api/v1/preflight", params=query)


def _report_entry(round_number: int = 1) -> DecisionLogEntry:
    return DecisionLogEntry(
        timestamp="2026-12-05T00:00:00+00:00",
        round=round_number,
        type="report",
        data={
            "verdict": "pass",
            "mode": "dry-run",
            "totalFindings": 1,
            "findings": [
                {
                    "file": "app.py",
                    "line": 1,
                    "dimension": "correctness",
                    "severity": "high",
                    "summary": "bug",
                }
            ],
        },
    )


class TestPreflightReadiness:
    def test_review_is_ready_and_reports_config(self, client: TestClient, tmp_path: Path):
        _write_config(tmp_path)
        response = _preflight(client, tmp_path, mode="review")
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["blockers"] == 0
        assert body["config_source"] == "override"
        assert body["goal"] == "improve the service"
        assert body["rounds"] >= 1
        ids = {check["id"] for check in body["checks"]}
        assert ids == {"run", "auth", "config", "scope", "onboarding", "permission"}

    def test_active_in_process_run_blocks(self, client: TestClient, tmp_path: Path, monkeypatch):
        _write_config(tmp_path)
        monkeypatch.setattr(run_manager, "state", "running")
        monkeypatch.setattr(run_manager, "run_id", "run-1")
        monkeypatch.setattr(run_manager, "mode", "run")
        monkeypatch.setattr(run_manager, "round", 2)
        monkeypatch.setattr(run_manager, "project_root", str(tmp_path))
        body = _preflight(client, tmp_path, mode="review").json()
        assert body["ok"] is False
        run_check = next(check for check in body["checks"] if check["id"] == "run")
        assert run_check["status"] == "block"
        assert "run-1" in run_check["detail"]
        assert body["active_run"]["run_id"] == "run-1"

    def test_foreign_lease_blocks_and_names_driver(self, client: TestClient, tmp_path: Path, monkeypatch):
        _write_config(tmp_path)
        monkeypatch.setattr(
            preflight_routes,
            "foreign_driver",
            lambda _root: SimpleNamespace(role="console", pid=4321, host="box", acquired_at=1.0),
        )
        body = _preflight(client, tmp_path, mode="review").json()
        assert body["ok"] is False
        assert body["driver"]["role"] == "console"
        assert body["driver"]["pid"] == 4321
        run_check = next(check for check in body["checks"] if check["id"] == "run")
        assert run_check["status"] == "block"
        assert "pid=4321" in run_check["detail"]

    def test_missing_credential_blocks(self, client: TestClient, tmp_path: Path, monkeypatch):
        _write_config(tmp_path)
        monkeypatch.setattr(
            onboard_cmd,
            "check_auth_configured",
            lambda: "No model credential configured. Run `ih auth login` first.",
        )
        body = _preflight(client, tmp_path, mode="review").json()
        assert body["ok"] is False
        auth_check = next(check for check in body["checks"] if check["id"] == "auth")
        assert auth_check["status"] == "block"
        assert "ih auth login" in auth_check["detail"]

    def test_full_auto_is_a_warning_not_a_blocker(self, client: TestClient, tmp_path: Path):
        _write_config(tmp_path)
        body = _preflight(client, tmp_path, mode="run", permission_mode="full_auto").json()
        permission = next(check for check in body["checks"] if check["id"] == "permission")
        assert permission["status"] == "warn"
        assert body["ok"] is True


class TestPreflightScope:
    def test_clean_worktree_blocks_changed_scope(self, client: TestClient, tmp_path: Path):
        _git_init(tmp_path)
        body = _preflight(client, tmp_path, mode="review", changed=True, ref="HEAD").json()
        assert body["ok"] is False
        scope = next(check for check in body["checks"] if check["id"] == "scope")
        assert scope["status"] == "block"
        assert "没有变更文件" in scope["title"]

    def test_invalid_ref_blocks(self, client: TestClient, tmp_path: Path):
        _git_init(tmp_path)
        body = _preflight(
            client, tmp_path, mode="review", changed=True, ref="bad ref"
        ).json()
        scope = next(check for check in body["checks"] if check["id"] == "scope")
        assert scope["status"] == "block"
        assert "ref" in scope["title"].lower()

    def test_untracked_file_is_listed(self, client: TestClient, tmp_path: Path):
        _git_init(tmp_path)
        (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
        body = _preflight(client, tmp_path, mode="review", changed=True, ref="HEAD").json()
        assert body["ok"] is True
        assert body["changed_file_count"] >= 1
        assert "app.py" in body["changed_files"]

    def test_non_git_project_warns_but_does_not_block(self, client: TestClient, tmp_path: Path):
        _write_config(tmp_path)
        body = _preflight(client, tmp_path, mode="run").json()
        scope = next(check for check in body["checks"] if check["id"] == "scope")
        assert scope["status"] == "warn"
        assert body["ok"] is True


class TestPreflightResume:
    def test_resume_without_history_blocks(self, client: TestClient, tmp_path: Path):
        _write_config(tmp_path)
        body = _preflight(client, tmp_path, mode="resume").json()
        assert body["ok"] is False
        resume = next(check for check in body["checks"] if check["id"] == "resume")
        assert resume["status"] == "block"

    def test_resume_with_report_is_ready(self, client: TestClient, tmp_path: Path):
        _write_config(tmp_path)
        append_entry(tmp_path, _report_entry())
        body = _preflight(client, tmp_path, mode="resume").json()
        resume = next(check for check in body["checks"] if check["id"] == "resume")
        assert resume["status"] == "ok"
        assert body["ok"] is True


class TestPreflightErrors:
    def test_missing_root_404(self, client: TestClient, tmp_path: Path):
        response = _preflight(client, tmp_path / "missing")
        assert response.status_code == 404

    def test_invalid_mode_422(self, client: TestClient, tmp_path: Path):
        response = _preflight(client, tmp_path, mode="explode")
        assert response.status_code == 422
