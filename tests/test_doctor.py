"""Environment self-check tests (``ih doctor`` + ``GET /api/v1/doctor``).

The checks must be deterministic, network-free and never raise: doctor is the
one command that has to work when everything else is broken. These tests pin
the contract — statuses, ordering, JSON shape, and the route's response —
and mutate the environment to prove each status is reachable.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.doctor import (
    FAIL,
    OK,
    WARN,
    DoctorReport,
    render_doctor,
    run_doctor,
)
from iterate_harness.web.api import create_app


def _check_ids(report: DoctorReport) -> list[str]:
    return [check.id for check in report.checks]


def test_report_shape_and_ordering(tmp_path: Path) -> None:
    """Failures and warnings sort before oks; every check is well-formed."""
    report = run_doctor(tmp_path)
    ids = _check_ids(report)
    # 18 checks, no duplicates, ordered failures→warnings→ok.
    assert len(ids) == len(set(ids)) == 18
    statuses = [check.status for check in report.checks]
    first_warn = statuses.index(WARN) if WARN in statuses else len(statuses)
    first_ok = statuses.index(OK) if OK in statuses else len(statuses)
    assert statuses[:first_warn] == [FAIL] * first_warn
    assert statuses[first_warn:first_ok] == [WARN] * (first_ok - first_warn)
    assert statuses[first_ok:] == [OK] * (len(statuses) - first_ok)
    # Every fail/warn carries an executable remedy; ok checks are pure.
    for check in report.checks:
        assert check.title
        if check.status in (FAIL, WARN):
            assert check.remedy, f"{check.id} must carry a remedy"
        assert check.id in {
            "python",
            "package",
            "config",
            "auth",
            "storage",
            "project",
            "iterate_config",
            "validation",
            "lease",
            "sandbox",
            "hook",
            "permission_policy",
            "defense_guard",
            "skills",
            "plugins",
            "appearance",
            "sessions",
            "teams",
        }


def test_json_roundtrip(tmp_path: Path) -> None:
    """to_dict is JSON-serialisable and carries the summary counts."""
    report = run_doctor(tmp_path)
    payload = report.to_dict()
    encoded = json.dumps(payload)
    decoded = json.loads(encoded)
    assert decoded["project_root"] == str(tmp_path.resolve())
    assert decoded["has_failures"] == report.has_failures
    assert len(decoded["checks"]) == 18
    assert decoded["summary"]["ok"] == sum(
        1 for c in report.checks if c.status == OK
    )


def test_render_mentions_summary_and_remedy(tmp_path: Path) -> None:
    """The terminal render shows statuses and surfaces a remedy line."""
    text = render_doctor(run_doctor(tmp_path))
    assert "summary:" in text
    assert "remedy:" in text
    assert "iterate-harness doctor" in text


def test_project_check_reports_missing_root() -> None:
    """A nonexistent project root is a fail, not an exception."""
    report = run_doctor(Path("/nonexistent/iterate-doctor-probe"))
    project = next(c for c in report.checks if c.id == "project")
    assert project.status == FAIL
    assert project.remedy


def test_auth_check_missing_credential_is_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no credential and no env var, the active profile is a hard fail."""

    # Force settings to load with no stored credential and clear env vars.
    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    from iterate_harness.auth import manager as auth_manager
    from iterate_harness.auth import storage as auth_storage
    from iterate_harness.config import settings as settings_module

    def _no_credential(*_args: object, **_kwargs: object) -> str | None:
        return None

    # manager.py imports load_credential by name; patch both the module and the
    # manager namespace so no credential path can find a key.
    monkeypatch.setattr(auth_storage, "load_credential", _no_credential)
    monkeypatch.setattr(auth_manager, "load_credential", _no_credential)
    # A default Settings() has no credential anywhere: active_profile is the
    # built-in claude-api profile (anthropic_api_key), whose env vars and
    # stored credentials are all absent after the patches above.
    monkeypatch.setattr(settings_module, "load_settings", lambda *a, **k: settings_module.Settings())

    report = run_doctor(Path.cwd())
    auth = next(c for c in report.checks if c.id == "auth")
    assert auth.status == FAIL
    assert "auth login" in auth.remedy


def test_auth_env_hint_uses_shared_auth_source_mapping() -> None:
    """Regression: ORCA_KEY was missing from doctor's local env mapping."""
    from iterate_harness.doctor import _auth_env_hint

    assert _auth_env_hint("orcarouter_api_key") == "ORCA_KEY"
    assert _auth_env_hint("zhipu_api_key") == "ZHIPUAI_API_KEY"
    assert _auth_env_hint("anthropic_api_key") == "ANTHROPIC_API_KEY"
    assert _auth_env_hint("local") == ""
    assert _auth_env_hint("unknown_source") == ""


def test_auth_check_orcarouter_missing_remedy_names_orca_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from iterate_harness.auth import manager as auth_manager
    from iterate_harness.auth import storage as auth_storage
    from iterate_harness.config import settings as settings_module

    monkeypatch.delenv("ORCA_KEY", raising=False)
    monkeypatch.setattr(
        auth_storage, "load_credential", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        auth_manager, "load_credential", lambda *_args, **_kwargs: None
    )
    settings = settings_module.Settings(active_profile="orcarouter").materialize_active_profile()
    monkeypatch.setattr(settings_module, "load_settings", lambda *a, **k: settings)

    report = run_doctor(Path.cwd())
    auth = next(c for c in report.checks if c.id == "auth")
    assert auth.status == FAIL
    assert "ORCA_KEY" in auth.remedy


def test_storage_check_unwritable_is_fail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """An unwritable data dir is a hard fail with a remedy."""
    import stat

    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked.chmod(stat.S_IRUSR | stat.S_IXUSR)  # read-only

    monkeypatch.setenv("ITERATE_DATA_DIR", str(blocked))
    try:
        report = run_doctor(Path.cwd())
    finally:
        blocked.chmod(stat.S_IRWXU)
    storage = next(c for c in report.checks if c.id == "storage")
    assert storage.status == FAIL
    assert "ITERATE_DATA_DIR" in storage.remedy


def test_sandbox_check_not_enabled_is_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """Sandbox disabled by config is an ok (not a fail)."""
    from iterate_harness.config import settings as settings_module

    settings = settings_module.Settings()
    settings.sandbox.enabled = False
    monkeypatch.setattr(settings_module, "load_settings", lambda *a, **k: settings)
    report = run_doctor(Path.cwd())
    sandbox = next(c for c in report.checks if c.id == "sandbox")
    assert sandbox.status == OK


def _sandbox_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sandbox: dict[str, object]
) -> None:
    for key in (
        "ITERATE_SANDBOX_ENABLED",
        "ITERATE_SANDBOX_FAIL_IF_UNAVAILABLE",
        "ITERATE_SANDBOX_BACKEND",
        "ITERATE_SANDBOX_DOCKER_IMAGE",
    ):
        monkeypatch.delenv(key, raising=False)
    config = tmp_path / "config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "settings.json").write_text(
        json.dumps({"sandbox": sandbox}), encoding="utf-8"
    )
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))


def test_sandbox_check_probes_active_srt_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An enabled srt sandbox must not be reported as '未启用'."""
    from iterate_harness.sandbox import inventory as inventory_module

    _sandbox_config(tmp_path, monkeypatch, {"enabled": True, "backend": "srt"})
    monkeypatch.setattr(inventory_module, "get_platform", lambda: "macos")
    monkeypatch.setattr(
        inventory_module.shutil,
        "which",
        lambda name: {"srt": "/opt/bin/srt", "sandbox-exec": "/usr/bin/sandbox-exec"}.get(
            name
        ),
    )
    report = run_doctor(tmp_path)
    sandbox = next(c for c in report.checks if c.id == "sandbox")
    assert sandbox.status == OK
    assert "srt" in sandbox.detail
    assert "未启用" not in sandbox.detail


def test_sandbox_check_srt_unavailable_warns_or_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from iterate_harness.sandbox import inventory as inventory_module

    monkeypatch.setattr(inventory_module, "get_platform", lambda: "macos")
    monkeypatch.setattr(inventory_module.shutil, "which", lambda name: None)
    _sandbox_config(
        tmp_path,
        monkeypatch,
        {"enabled": True, "backend": "srt", "fail_if_unavailable": False},
    )
    warn_report = run_doctor(tmp_path)
    sandbox = next(c for c in warn_report.checks if c.id == "sandbox")
    assert sandbox.status == WARN
    assert "未启用" not in sandbox.detail
    assert sandbox.remedy

    _sandbox_config(
        tmp_path,
        monkeypatch,
        {"enabled": True, "backend": "srt", "fail_if_unavailable": True},
    )
    fail_report = run_doctor(tmp_path)
    sandbox = next(c for c in fail_report.checks if c.id == "sandbox")
    assert sandbox.status == FAIL
    assert sandbox.remedy


def test_sandbox_check_reports_invalid_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from iterate_harness.sandbox import inventory as inventory_module

    monkeypatch.setattr(inventory_module, "get_platform", lambda: "macos")
    monkeypatch.setattr(inventory_module.shutil, "which", lambda name: None)
    _sandbox_config(tmp_path, monkeypatch, {"enabled": True, "backend": "Docker"})
    report = run_doctor(tmp_path)
    sandbox = next(c for c in report.checks if c.id == "sandbox")
    assert sandbox.status == FAIL
    assert "Docker" in sandbox.detail


def test_validation_check_without_config_warns(tmp_path: Path) -> None:
    """No iterate.config.yaml → advisory warn (built-in defaults)."""
    report = run_doctor(tmp_path)
    validation = next(c for c in report.checks if c.id == "validation")
    assert validation.status == WARN
    assert "iterate init" in validation.remedy


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------
@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def test_route_returns_report(client: TestClient, tmp_path: Path) -> None:
    response = client.get("/api/v1/doctor", params={"project_root": str(tmp_path)})
    assert response.status_code == 200
    payload = response.json()
    assert payload["project_root"] == str(tmp_path.resolve())
    assert isinstance(payload["ok"], bool)
    assert len(payload["checks"]) == 18
    for check in payload["checks"]:
        assert set(check) >= {"id", "title", "status", "detail", "remedy"}


def test_route_404s_for_missing_root(client: TestClient) -> None:
    response = client.get(
        "/api/v1/doctor",
        params={"project_root": "/nonexistent/iterate-doctor-probe"},
    )
    assert response.status_code == 404


def test_route_respects_allowed_root_guard(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A root outside the pinned allow-list is 403 (not a silent run)."""
    from iterate_harness.web import security

    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setattr(security, "_ALLOWED_ROOTS", {str(allowed.resolve())})
    response = client.get("/api/v1/doctor", params={"project_root": str(outside)})
    assert response.status_code == 403


# ---------------------------------------------------------------------------
# CLI (``ih doctor``)
# ---------------------------------------------------------------------------

def test_cli_doctor_json_roundtrip(tmp_path: Path) -> None:
    """``ih doctor --json`` emits a parseable report; exit follows the result.

    Exit code is intentionally NOT pinned to 0 here: on a CI runner with no
    credential configured the ``auth`` check is a hard failure and the CLI
    exits 1 by design. The test's contract is the JSON shape and that the
    exit code agrees with ``has_failures`` — not the machine's auth state.
    """
    from typer.testing import CliRunner

    from iterate_harness.cli import app

    result = CliRunner().invoke(
        app, ["doctor", "--project-root", str(tmp_path), "--json"]
    )
    payload = json.loads(result.output)
    assert len(payload["checks"]) == 18
    assert payload["project_root"] == str(tmp_path.resolve())
    expected_exit = 1 if payload["has_failures"] else 0
    assert result.exit_code == expected_exit, result.output


def test_cli_doctor_strict_exits_nonzero_on_warn(tmp_path: Path) -> None:
    """A warn-only project (no iterate.config.yaml) fails under --strict."""
    from typer.testing import CliRunner

    from iterate_harness.cli import app

    result = CliRunner().invoke(
        app,
        ["doctor", "--project-root", str(tmp_path), "--strict"],
    )
    # A fresh tmp dir is not a git repo / has no iterate config: warnings only.
    assert result.exit_code == 1, result.output
    assert "warn" in result.output


def test_cli_doctor_fail_exits_nonzero(tmp_path: Path) -> None:
    """A hard failure exits 1 without --strict."""
    import stat

    from typer.testing import CliRunner

    from iterate_harness.cli import app

    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked.chmod(stat.S_IRUSR | stat.S_IXUSR)
    result = CliRunner().invoke(
        app,
        ["doctor", "--project-root", str(tmp_path), "--json"],
        env={"ITERATE_DATA_DIR": str(blocked)},
    )
    blocked.chmod(stat.S_IRWXU)
    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert payload["has_failures"] is True
    storage = next(c for c in payload["checks"] if c["id"] == "storage")
    assert storage["status"] == "fail"


def test_permission_policy_check_is_green_when_clean(tmp_path: Path) -> None:
    from iterate_harness.doctor import run_doctor

    report = run_doctor(tmp_path)
    check = next(c for c in report.checks if c.id == "permission_policy")
    assert check.status == OK
    assert "模式" in check.detail


def test_permission_policy_check_warns_on_a_dead_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from iterate_harness.config.paths import get_config_file_path
    from iterate_harness.config.settings import PathRuleConfig, PermissionSettings, Settings
    from iterate_harness.doctor import run_doctor

    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    path = get_config_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        Settings(
            permission=PermissionSettings(path_rules=[PathRuleConfig(pattern="", allow=False)])
        ).model_dump_json(indent=2),
        encoding="utf-8",
    )

    report = run_doctor(tmp_path)
    check = next(c for c in report.checks if c.id == "permission_policy")
    assert check.status == WARN
    assert "永远不会生效" in check.detail
    assert check.remedy


def test_defense_guard_check_is_green_when_a_guard_is_configured(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("ok", encoding="utf-8")
    (tmp_path / "iterate.config.yaml").write_text(
        "invariants:\n  ensure:\n    - README.md\n", encoding="utf-8"
    )
    report = run_doctor(tmp_path)
    check = next(c for c in report.checks if c.id == "defense_guard")
    assert check.status == OK
    assert "1 个检查" in check.detail
    assert "invariants" in check.detail


def test_defense_guard_check_warns_on_a_dead_entry(tmp_path: Path) -> None:
    (tmp_path / "iterate.config.yaml").write_text(
        "invariants:\n  commands:\n    core:\n      - pytest -q && rm -rf build\n",
        encoding="utf-8",
    )
    report = run_doctor(tmp_path)
    check = next(c for c in report.checks if c.id == "defense_guard")
    assert check.status == WARN
    assert "会持续回滚编辑" in check.detail
    assert check.remedy


def test_defense_guard_check_warns_when_disabled(tmp_path: Path) -> None:
    (tmp_path / "iterate.config.yaml").write_text("invariants: {}\n", encoding="utf-8")
    report = run_doctor(tmp_path)
    check = next(c for c in report.checks if c.id == "defense_guard")
    assert check.status == WARN
    assert "守卫未运行" in check.detail
    assert check.remedy


def test_sessions_check_is_green_on_empty_project_and_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("ITERATE_DATA_DIR", str(data_dir))
    project = tmp_path / "repo"
    project.mkdir()

    report = run_doctor(project)
    check = next(c for c in report.checks if c.id == "sessions")
    assert check.status == OK
    assert "0 个会话" in check.detail
    # Other doctor checks may touch the data root, but the sessions check
    # itself must not materialise sessions/ or the project's .iterate/.
    assert not (data_dir / "sessions").exists()
    assert not (project / ".iterate").exists()


def test_sessions_check_warns_on_corrupt_snapshot_with_remedy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()
    from iterate_harness.services.session_storage import get_project_session_dir

    target_dir = get_project_session_dir(project)
    (target_dir / "session-broken.json").write_text("{not json", encoding="utf-8")

    report = run_doctor(project)
    check = next(c for c in report.checks if c.id == "sessions")
    assert check.status == WARN
    assert "1 个问题" in check.detail
    assert "session_json" in check.detail
    assert "ih sessions validate" in check.remedy


def test_teams_check_is_green_on_empty_home_and_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()

    report = run_doctor(project)
    check = next(c for c in report.checks if c.id == "teams")
    assert check.status == OK
    assert check.title == "团队协作"
    assert check.detail == "0 个团队（0 个成员，0 个待审批权限）"
    assert check.remedy == ""
    # The teams check itself never creates the teams root.
    assert not (home / ".iterate-harness" / "teams").exists()
    assert not (project / ".iterate").exists()


def test_teams_check_reports_healthy_counts_and_unread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()
    team_dir = home / ".iterate-harness" / "teams" / "alpha"
    team_dir.mkdir(parents=True)
    (team_dir / "team.json").write_text(
        json.dumps(
            {
                "name": "alpha",
                "description": "demo",
                "created_at": 1_700_000_000.0,
                "lead_agent_id": "lead@alpha",
                "lead_session_id": None,
                "hidden_pane_ids": [],
                "members": {
                    "lead@alpha": {
                        "agent_id": "lead@alpha",
                        "name": "lead",
                        "backend_type": "in_process",
                        "joined_at": 1_700_000_100.0,
                        "status": "active",
                    }
                },
                "team_allowed_paths": [],
                "allowed_paths": [],
                "metadata": {},
            }
        ),
        encoding="utf-8",
    )
    pending = team_dir / "permissions" / "pending"
    pending.mkdir(parents=True)
    (pending / "req-1.json").write_text(
        json.dumps(
            {
                "id": "req-1",
                "worker_id": "lead@alpha",
                "worker_name": "lead",
                "team_name": "alpha",
                "tool_name": "Bash",
                "tool_use_id": "t1",
                "description": "run",
                "input": {},
                "status": "pending",
                "created_at": 1_700_000_200.0,
            }
        ),
        encoding="utf-8",
    )
    inbox = team_dir / "agents" / "lead@alpha" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "m-1.json").write_text(
        json.dumps(
            {
                "id": "m-1",
                "type": "user_message",
                "sender": "lead@alpha",
                "recipient": "lead@alpha",
                "payload": {"content": "hello"},
                "timestamp": 1_700_000_300.0,
                "read": False,
            }
        ),
        encoding="utf-8",
    )

    report = run_doctor(project)
    check = next(c for c in report.checks if c.id == "teams")
    assert check.status == OK
    assert check.detail == (
        "1 个团队（1 个成员，1 个待审批权限） · 1 条未读消息"
    )
    assert check.remedy == ""


def test_teams_check_warns_on_corrupt_data_with_remedy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    project = tmp_path / "repo"
    project.mkdir()
    team_dir = home / ".iterate-harness" / "teams" / "broken"
    team_dir.mkdir(parents=True)
    (team_dir / "team.json").write_text("{not json", encoding="utf-8")

    report = run_doctor(project)
    check = next(c for c in report.checks if c.id == "teams")
    assert check.status == WARN
    assert "1 个问题" in check.detail
    assert "broken/team.json" in check.detail
    assert "teams/team_json" not in check.detail
    assert "JSON" in check.detail
    assert "（完整列表：`ih teams validate`）" in check.remedy
    assert "ih teams validate" in check.remedy


def test_teams_check_wraps_inventory_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import iterate_harness.swarm.teams_inventory as teams_inventory

    def boom() -> dict:
        raise RuntimeError("inventory exploded")

    monkeypatch.setattr(teams_inventory, "build_teams_inventory", boom)
    project = tmp_path / "repo"
    project.mkdir()

    report = run_doctor(project)
    check = next(c for c in report.checks if c.id == "teams")
    assert check.status == WARN
    assert "团队清单加载失败" in check.detail
    assert "RuntimeError" in check.detail
    assert "inventory exploded" in check.detail
    assert "ih teams validate" in check.remedy
