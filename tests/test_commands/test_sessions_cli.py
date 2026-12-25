"""CLI tests for ``ih sessions`` (design §17.3 P26)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import iterate_harness.cli as cli
from iterate_harness.services.session_storage import get_project_session_dir
from iterate_harness.sessions.inventory import build_sessions_inventory

app = cli.app
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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


def _write(project: Path, name: str, payload: Any) -> Path:
    directory = get_project_session_dir(project)
    target = directory / name
    target.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return target


def _invoke(args: list[str], project: Path | None = None):
    full = list(args)
    if project is not None:
        full += ["--project-root", str(project)]
    return CliRunner().invoke(app, full, env={"NO_COLOR": "1", "COLUMNS": "200"})


def _plain(text: str) -> str:
    return _ANSI_RE.sub("", text)


def test_sessions_help_lists_subcommands() -> None:
    result = _invoke(["sessions", "--help"])
    output = _plain(result.output)
    assert result.exit_code == 0, output
    for word in ("list", "show", "validate", "export", "remove"):
        assert word in output


def test_bare_sessions_on_empty_project_is_read_only(
    project: Path, isolated: Path
) -> None:
    result = _invoke(["sessions"], project)
    output = _plain(result.output)
    assert result.exit_code == 0, output
    assert "会话与恢复工作台" in output
    assert "尚无已保存的会话" in output
    assert "暂无可恢复内容" in output
    assert "没有发现问题" in output
    assert not isolated.exists()
    assert not (project / ".iterate").exists()


def test_sessions_list_json(project: Path) -> None:
    _write(project, "session-cli-1.json", _payload("cli-1"))
    result = _invoke(["sessions", "list", "--json", "--limit", "5"], project)
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["summary"]["session_count"] == 1
    assert payload["sessions"][0]["session_id"] == "cli-1"
    assert payload["resume"]["session_command"] == "ih iterate resume --session cli-1"


def test_sessions_show_text_and_json(project: Path) -> None:
    _write(project, "session-cli-1.json", _payload("cli-1"))

    text_result = _invoke(["sessions", "show", "cli-1"], project)
    text = _plain(text_result.output)
    assert text_result.exit_code == 0, text
    assert "会话 cli-1" in text
    assert "恢复命令: ih iterate resume --session cli-1" in text
    assert "fix login" in text

    json_result = _invoke(["sessions", "show", "cli-1", "--json"], project)
    assert json_result.exit_code == 0, json_result.output
    detail = json.loads(json_result.output)
    assert detail["project_root"] == str(project.resolve())
    assert detail["session_id"] == "cli-1"
    assert detail["roles"] == {"user": 1, "assistant": 1}


def test_sessions_show_missing_exits_nonzero_with_hint(project: Path) -> None:
    _write(project, "session-present.json", _payload("present"))
    result = _invoke(["sessions", "show", "absent"], project)
    output = _plain(result.output)
    assert result.exit_code == 1
    assert "Session not found: absent" in output
    assert "present" in output


def test_sessions_validate_healthy_and_corrupt(project: Path) -> None:
    _write(project, "session-good.json", _payload("good"))
    ok = _invoke(["sessions", "validate"], project)
    output = _plain(ok.output)
    assert ok.exit_code == 0, output
    assert "OK:" in output
    assert "sessions=1" in output

    _write(project, "session-bad.json", "{broken")
    bad = _invoke(["sessions", "validate"], project)
    bad_output = _plain(bad.output)
    assert bad.exit_code == 1
    assert "[error] sessions/session_json" in bad_output
    assert "remedy:" in bad_output
    assert "FAILED: 1 error(s)" in bad_output

    as_json = _invoke(["sessions", "validate", "--json"], project)
    assert as_json.exit_code == 1
    payload = json.loads(as_json.output)
    assert payload["ok"] is False
    assert payload["summary"]["error_count"] == 1
    assert payload["problems"][0]["kind"] == "session_json"


def test_sessions_validate_strict_escalates_warnings(project: Path) -> None:
    _write(project, "session-fileid.json", _payload("other-id"))

    relaxed = _invoke(["sessions", "validate"], project)
    output = _plain(relaxed.output)
    assert relaxed.exit_code == 0, output
    assert "warning(s) ignored" in output

    strict = _invoke(["sessions", "validate", "--strict"], project)
    strict_output = _plain(strict.output)
    assert strict.exit_code == 1
    assert "[warning] sessions/session_id_mismatch" in strict_output
    assert "FAILED: 0 error(s), 1 warning(s)" in strict_output


def test_sessions_export_json_markdown_and_file(project: Path, tmp_path: Path) -> None:
    _write(project, "session-cli-1.json", _payload("cli-1"))

    as_json = _invoke(["sessions", "export", "--format", "json"], project)
    assert as_json.exit_code == 0, as_json.output
    payload = json.loads(as_json.output)
    assert payload["sessions"][0]["session_id"] == "cli-1"

    as_md = _invoke(["sessions", "export", "--format", "md"], project)
    assert as_md.exit_code == 0, as_md.output
    assert "# 会话与恢复" in as_md.output
    assert "| `cli-1` |" in as_md.output

    out_file = tmp_path / "export" / "sessions.md"
    to_file = _invoke(
        ["sessions", "export", "--format", "markdown", "-o", str(out_file)], project
    )
    assert to_file.exit_code == 0, to_file.output
    assert "已写入" in _plain(to_file.output)
    assert out_file.read_text(encoding="utf-8").startswith("# 会话与恢复")

    bad = _invoke(["sessions", "export", "--format", "xml"], project)
    assert bad.exit_code != 0
    assert "format must be" in _plain(bad.output)


def test_sessions_remove_requires_yes_and_removes(project: Path) -> None:
    named = _write(project, "session-target.json", _payload("target"))
    latest = _write(project, "latest.json", _payload("target"))
    other = _write(project, "session-other.json", _payload("other"))

    refused = _invoke(["sessions", "remove", "target"], project)
    refused_output = _plain(refused.output)
    assert refused.exit_code == 1
    assert "without --yes" in refused_output
    assert named.exists() and latest.exists() and other.exists()

    removed = _invoke(["sessions", "remove", "target", "--yes"], project)
    removed_output = _plain(removed.output)
    assert removed.exit_code == 0, removed_output
    assert "已删除会话 target" in removed_output
    assert "latest.json" in removed_output
    assert not named.exists() and not latest.exists()
    assert other.exists()

    as_json = _invoke(
        ["sessions", "remove", "other", "--yes", "--json"], project
    )
    assert as_json.exit_code == 0, as_json.output
    result = json.loads(as_json.output)
    assert result["removed"] is True
    assert result["session_id"] == "other"
    assert result["removed_files"] == ["session-other.json"]


def test_sessions_remove_unknown_and_invalid_exit_nonzero(project: Path) -> None:
    get_project_session_dir(project)
    missing = _invoke(["sessions", "remove", "missing", "--yes"], project)
    assert missing.exit_code == 1
    assert "session not found" in _plain(missing.output)

    reserved = _invoke(["sessions", "remove", "latest", "--yes"], project)
    assert reserved.exit_code == 1
    assert "invalid session id" in _plain(reserved.output)


def test_sessions_commands_do_not_create_metadata_on_read(project: Path) -> None:
    _write(project, "session-cli-1.json", _payload("cli-1"))
    _invoke(["sessions", "list"], project)
    _invoke(["sessions", "show", "cli-1"], project)
    _invoke(["sessions", "validate", "--strict"], project)
    _invoke(["sessions", "export", "--format", "json"], project)
    assert not (project / ".iterate").exists()
    # Sanity: inventory still agrees with what the CLI listed.
    assert build_sessions_inventory(project)["summary"]["session_count"] == 1
