"""CLI tests for ``ih teams`` (design §17.3 P27)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import iterate_harness.cli as cli
from iterate_harness.tasks.manager import get_task_manager, reset_task_manager

app = cli.app
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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


def _team_payload(name: str = "alpha", **overrides: Any) -> dict[str, Any]:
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
        "team_allowed_paths": [],
        "allowed_paths": [],
        "metadata": {},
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
    _write_json(team_dir / "team.json", _team_payload(name))
    _write_json(
        team_dir / "permissions" / "pending" / "req-1.json", _permission()
    )
    _write_json(
        team_dir / "agents" / f"worker@{name}" / "inbox" / "m1.json",
        _message(),
    )
    return team_dir


def _invoke(args: list[str], project: Path | None = None):
    full = list(args)
    if project is not None:
        full += ["--project-root", str(project)]
    return CliRunner().invoke(app, full, env={"NO_COLOR": "1", "COLUMNS": "200"})


def _plain(text: str) -> str:
    return _ANSI_RE.sub("", text)


def test_teams_help_lists_subcommands() -> None:
    result = _invoke(["teams", "--help"])
    output = _plain(result.output)
    assert result.exit_code == 0, output
    for word in ("list", "show", "validate", "export", "remove"):
        assert word in output
    assert "Teams & Swarm" in output


def test_bare_teams_on_empty_home_is_read_only(isolated: Path) -> None:
    result = _invoke(["teams"])
    output = _plain(result.output)
    assert result.exit_code == 0, output
    assert "团队协作工作台" in output
    assert "尚未创建任何持久化团队" in output
    assert "没有发现问题" in output
    assert "severity=ok" in output
    assert not (isolated / ".iterate-harness").exists()
    assert not (isolated / "data").exists()


def test_teams_list_renders_and_json_limit(isolated: Path) -> None:
    _make_team(isolated, "alpha")
    _write_json(
        _teams_root(isolated) / "beta" / "team.json", _team_payload("beta")
    )

    text = _invoke(["teams", "list", "--limit", "1"])
    output = _plain(text.output)
    assert text.exit_code == 0, output
    assert "显示前 1 个" in output
    assert "[alpha]" in output
    assert "[beta]" not in output

    as_json = _invoke(["teams", "list", "--json", "--limit", "1"])
    assert as_json.exit_code == 0, as_json.output
    payload = json.loads(as_json.output)
    assert payload["summary"]["team_count"] == 2
    assert [row["name"] for row in payload["teams"]] == ["alpha"]

    bare_json = _invoke(["teams", "--json"])
    assert bare_json.exit_code == 0, bare_json.output
    assert len(json.loads(bare_json.output)["teams"]) == 2

    bad_limit = _invoke(["teams", "list", "--limit", "0"])
    assert bad_limit.exit_code != 0


def test_teams_show_text_and_json(isolated: Path) -> None:
    _make_team(isolated)

    text = _invoke(["teams", "show", "alpha"])
    output = _plain(text.output)
    assert text.exit_code == 0, output
    assert "团队 alpha" in output
    assert "负责人: lead (lead@alpha)" in output
    assert "[req-1] Bash · pending · by worker" in output
    assert "please review" in output
    assert "命令: ih teams show alpha | ih teams remove alpha --yes" in output

    as_json = _invoke(["teams", "show", "alpha", "--json"])
    assert as_json.exit_code == 0, as_json.output
    detail = json.loads(as_json.output)
    assert detail["team"]["name"] == "alpha"
    assert detail["problems"] == []
    assert detail["commands"]["show"] == "ih teams show alpha"
    assert detail["commands"]["remove"] == "ih teams remove alpha --yes"


def test_teams_show_unknown_hints_available_and_no_teams(isolated: Path) -> None:
    missing_empty = _invoke(["teams", "show", "absent"])
    output = _plain(missing_empty.output)
    assert missing_empty.exit_code == 1
    assert "Team not found: absent" in output
    assert "No persisted teams found" in output

    _make_team(isolated, "alpha")
    _make_team(isolated, "beta")
    missing = _invoke(["teams", "show", "absent"])
    output = _plain(missing.output)
    assert missing.exit_code == 1
    assert "Team not found: absent" in output
    assert "Available teams: alpha, beta" in output
    # Lookup stays read-only and never creates another team dir.
    assert sorted(p.name for p in _teams_root(isolated).iterdir()) == [
        "alpha",
        "beta",
    ]


def test_teams_validate_empty_and_healthy(isolated: Path) -> None:
    empty = _invoke(["teams", "validate"])
    empty_output = _plain(empty.output)
    assert empty.exit_code == 0, empty_output
    assert "OK: teams=0 members=0 pending=0 unread=0, no errors" in empty_output
    assert "没有发现问题" not in empty_output
    assert not (isolated / ".iterate-harness").exists()

    _make_team(isolated)
    healthy = _invoke(["teams", "validate"])
    output = _plain(healthy.output)
    assert healthy.exit_code == 0, output
    assert "OK: teams=1 members=2 pending=1 unread=1, no errors" in output

    as_json = _invoke(["teams", "validate", "--json"])
    assert as_json.exit_code == 0, as_json.output
    payload = json.loads(as_json.output)
    assert payload["ok"] is True
    assert payload["teams_root"] == str(_teams_root(isolated))
    assert payload["summary"]["team_count"] == 1
    assert payload["problems"] == []


def test_teams_validate_error_output_and_json(isolated: Path) -> None:
    team_dir = _teams_root(isolated) / "alpha"
    _write_json(team_dir / "team.json", "{broken")

    result = _invoke(["teams", "validate"])
    output = _plain(result.output)
    assert result.exit_code == 1
    assert "[error] teams/team_json alpha/team.json" in output
    assert "  remedy:" in output
    assert "FAILED: 1 error(s), 0 warning(s)" in output

    as_json = _invoke(["teams", "validate", "--json"])
    assert as_json.exit_code == 1
    payload = json.loads(as_json.output)
    assert payload["ok"] is False
    assert payload["summary"]["error_count"] == 1
    assert payload["problems"][0]["kind"] == "team_json"
    assert payload["problems"][0]["severity"] == "error"
    assert payload["problems"][0]["remedy"]


def test_teams_validate_warnings_and_strict(isolated: Path) -> None:
    # Name mismatch is a warning-only team problem.
    _write_json(
        _teams_root(isolated) / "alpha" / "team.json",
        _team_payload("other"),
    )

    relaxed = _invoke(["teams", "validate"])
    output = _plain(relaxed.output)
    assert relaxed.exit_code == 0, output
    assert "[warning] teams/team_name_mismatch alpha/team.json" in output
    assert "OK: teams=1 members=2 pending=0 unread=0, no errors" in output
    assert "1 warning(s) ignored (use --strict to fail)" in output
    assert "FAILED:" not in output

    strict = _invoke(["teams", "validate", "--strict"])
    strict_output = _plain(strict.output)
    assert strict.exit_code == 1
    assert "[warning] teams/team_name_mismatch" in strict_output
    assert "FAILED: 0 error(s), 1 warning(s)" in strict_output

    strict_json = _invoke(["teams", "validate", "--strict", "--json"])
    assert strict_json.exit_code == 1
    payload = json.loads(strict_json.output)
    assert payload["ok"] is False
    assert payload["summary"]["warning_count"] == 1
    assert payload["summary"]["error_count"] == 0


def test_teams_export_json_markdown_and_file(
    isolated: Path, tmp_path: Path
) -> None:
    _make_team(isolated)

    default_json = _invoke(["teams", "export"])
    assert default_json.exit_code == 0, default_json.output
    payload = json.loads(default_json.output)
    assert payload["summary"]["team_count"] == 1
    assert payload["teams"][0]["name"] == "alpha"

    as_json = _invoke(["teams", "export", "--format", "json"])
    assert as_json.exit_code == 0
    assert json.loads(as_json.output)["summary"]["pending_permission_count"] == 1

    as_md = _invoke(["teams", "export", "--format", "md"])
    assert as_md.exit_code == 0, as_md.output
    assert as_md.output.startswith("# 团队协作 / Teams & Swarm")
    assert "| `alpha` |" in as_md.output

    as_markdown = _invoke(["teams", "export", "--format", "MARKDOWN"])
    assert as_markdown.exit_code == 0
    assert as_markdown.output == as_md.output

    out_file = tmp_path / "export" / "teams.md"
    to_file = _invoke(
        ["teams", "export", "--format", "markdown", "-o", str(out_file)]
    )
    assert to_file.exit_code == 0, to_file.output
    assert f"已写入 {out_file}" in _plain(to_file.output)
    assert out_file.read_text(encoding="utf-8").startswith("# 团队协作 / Teams & Swarm")

    out_json = tmp_path / "teams.json"
    to_json = _invoke(
        ["teams", "export", "--format", "json", "--output", str(out_json)]
    )
    assert to_json.exit_code == 0, to_json.output
    assert json.loads(out_json.read_text(encoding="utf-8"))["summary"][
        "team_count"
    ] == 1

    bad = _invoke(["teams", "export", "--format", "xml"])
    assert bad.exit_code != 0
    assert "format must be json|markdown (alias: md)" in _plain(bad.output)


def test_teams_remove_requires_yes_and_removes(isolated: Path) -> None:
    target = _make_team(isolated, "alpha")
    other = _make_team(isolated, "beta")

    refused = _invoke(["teams", "remove", "alpha"])
    refused_output = _plain(refused.output)
    assert refused.exit_code == 1
    assert "Refusing to remove team 'alpha' without --yes" in refused_output
    assert "re-run: ih teams remove alpha --yes" in refused_output
    assert target.exists()

    removed = _invoke(["teams", "remove", "alpha", "--yes"])
    removed_output = _plain(removed.output)
    assert removed.exit_code == 0, removed_output
    assert "已删除团队 alpha（3 个文件）" in removed_output
    assert not target.exists()
    assert other.exists()

    second = _invoke(["teams", "remove", "beta", "-y", "--json"])
    assert second.exit_code == 0, second.output
    result = json.loads(second.output)
    assert result["removed"] is True
    assert result["team"] == "beta"
    assert result["removed_file_count"] == len(result["removed_files"])
    assert not other.exists()
    assert _teams_root(isolated).exists()


def test_teams_remove_reports_errors(isolated: Path, tmp_path: Path) -> None:
    missing = _invoke(["teams", "remove", "missing", "--yes"])
    assert missing.exit_code == 1
    assert "Error: team not found: missing" in _plain(missing.output)

    _make_team(isolated, "alpha")
    invalid = _invoke(["teams", "remove", "../alpha", "--yes"])
    assert invalid.exit_code == 1
    assert "Error: invalid team name" in _plain(invalid.output)
    assert (_teams_root(isolated) / "alpha").exists()

    # Symlinked team directory is refused.
    real = tmp_path / "real-beta"
    _write_json(real / "team.json", _team_payload("beta"))
    (_teams_root(isolated) / "beta").symlink_to(real, target_is_directory=True)
    linked = _invoke(["teams", "remove", "beta", "--yes"])
    assert linked.exit_code == 1
    assert "refusing to remove symlinked team directory" in _plain(linked.output)
    assert real.exists()


def test_teams_remove_refuses_team_with_running_task(isolated: Path) -> None:
    team_dir = _make_team(isolated, "alpha")
    record = get_task_manager().register_in_process_task(
        "task-live",
        task_type="in_process_teammate",
        description="teammate",
        cwd=str(Path.cwd()),
        prompt="kickoff",
        agent_id="worker@alpha",
        team="alpha",
    )
    record.status = "running"

    blocked = _invoke(["teams", "remove", "alpha", "--yes"])
    output = _plain(blocked.output)
    assert blocked.exit_code == 1
    assert "Error: refusing to remove team alpha" in output
    assert "task-live" in output
    assert team_dir.exists()

    record.status = "completed"
    allowed = _invoke(["teams", "remove", "alpha", "--yes"])
    assert allowed.exit_code == 0, allowed.output
    assert not team_dir.exists()


def test_teams_commands_accept_project_root_and_stay_global(
    isolated: Path, project: Path, tmp_path: Path
) -> None:
    _make_team(isolated, "alpha")
    other_project = tmp_path / "project"
    other_project.mkdir()

    # Each subcommand accepts --project-root, ignores it for inventory, and
    # leaves both the project and the teams root untouched.
    checks = [
        ["teams", "list", "--json"],
        ["teams", "show", "alpha", "--json"],
        ["teams", "validate", "--json"],
        ["teams", "export", "--format", "json"],
    ]
    for args in checks:
        result = _invoke(args, other_project)
        assert result.exit_code == 0, (args, result.output)
        payload = json.loads(result.output)
        assert payload["teams_root"] == str(_teams_root(isolated))

    # Bare callback and remove also accept the flag.
    bare = _invoke(["teams", "--json"], other_project)
    assert bare.exit_code == 0, bare.output
    assert json.loads(bare.output)["teams_root"] == str(_teams_root(isolated))

    removed = _invoke(["teams", "remove", "alpha", "--yes"], project)
    assert removed.exit_code == 0, removed.output
    assert not (_teams_root(isolated) / "alpha").exists()
    assert not (other_project / ".iterate").exists()
    assert not (other_project / ".iterate-harness").exists()
