"""CLI tests for ``ih mcp`` (status/list/tools/call/read).

The command group is the terminal half of the MCP workbench. These tests pin
the script-friendly contract: offline reads never start a process, a failed
probe exits 1, a typo exits 2 with a suggestion, and the one-shot call/read
commands speak the same config merge as a real run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from iterate_harness import cli

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_mcp_server.py"


@pytest.fixture(autouse=True)
def no_plugins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "iterate_harness.plugins.loader.load_plugins", lambda *_args, **_kw: []
    )


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def configure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    servers: dict[str, object],
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "settings.json").write_text(
        json.dumps({"mcp_servers": servers}), encoding="utf-8"
    )
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config_dir))


def fixture_server(name: str = "fixture") -> dict[str, object]:
    return {"type": "stdio", "command": sys.executable, "args": [str(FIXTURE)]}


def invoke(*args: str):
    return CliRunner().invoke(cli.app, ["mcp", *args])


def test_status_offline_is_json_and_never_probes(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    result = invoke("status", "--project-root", str(project), "--offline", "--json")

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["probe"] is False
    assert payload["servers"][0]["state"] == "not_probed"
    assert payload["summary"]["probed"] == 0


def test_list_is_an_offline_alias(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    result = invoke("list", "--project-root", str(project))

    assert result.exit_code == 0, result.output
    assert "not probed" in result.output
    assert "fixture" in result.output


def test_status_probes_a_real_server_and_exits_zero(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    result = invoke("status", "--project-root", str(project))

    assert result.exit_code == 0, result.output
    assert "connected" in result.output
    assert "hello" in result.output
    assert "fixture://readme" in result.output


def test_failed_probe_exits_one(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(
        monkeypatch,
        tmp_path,
        {
            "bad": {
                "type": "stdio",
                "command": sys.executable,
                "args": ["-c", "raise SystemExit(7)"],
            }
        },
    )

    result = invoke("status", "--project-root", str(project), "--timeout-ms", "10000")

    assert result.exit_code == 1, result.output
    assert "failed" in result.output
    assert "remedy:" in result.output


def test_invalid_config_exits_one_even_offline(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(
        monkeypatch,
        tmp_path,
        {"broken": {"type": "stdio", "command": "iterate-harness-missing-cli"}},
    )

    result = invoke("status", "--project-root", str(project), "--offline")

    assert result.exit_code == 1, result.output
    assert "invalid config" in result.output


def test_unknown_server_exits_two_with_a_suggestion(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    result = invoke("status", "--project-root", str(project), "--server", "fixtur")

    assert result.exit_code == 2, result.output
    assert "unknown MCP server" in result.output
    assert "did you mean: fixture" in result.output


def test_tools_lists_only_discovered_tools(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    result = invoke("tools", "--project-root", str(project))

    assert result.exit_code == 0, result.output
    assert "MCP tools" in result.output
    assert "hello (required: name)" in result.output


def test_tools_exits_one_when_nothing_is_discovered(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {})

    result = invoke("tools", "--project-root", str(project))

    assert result.exit_code == 1, result.output
    assert "No MCP servers configured" in result.output


def test_call_and_read_run_one_shot(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    called = invoke(
        "call",
        "fixture",
        "hello",
        "--args",
        '{"name": "world"}',
        "--project-root",
        str(project),
    )
    assert called.exit_code == 0, called.output
    assert "fixture-hello:world" in called.output

    read = invoke(
        "read",
        "fixture",
        "fixture://readme",
        "--project-root",
        str(project),
    )
    assert read.exit_code == 0, read.output
    assert "fixture resource contents" in read.output


def test_call_json_and_unknown_server(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    result = invoke(
        "call",
        "fixture",
        "hello",
        "--args",
        '{"name": "json"}',
        "--project-root",
        str(project),
        "--json",
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload == {
        "server": "fixture",
        "tool": "hello",
        "result": "fixture-hello:json",
    }

    missing = invoke(
        "call", "nope", "hello", "--project-root", str(project)
    )
    assert missing.exit_code == 2
    assert "unknown MCP server" in missing.output


def test_call_rejects_malformed_arguments(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    not_json = invoke("call", "fixture", "hello", "--args", "{", "--project-root", str(project))
    assert not_json.exit_code != 0
    assert "not valid JSON" in not_json.output

    not_object = invoke(
        "call", "fixture", "hello", "--args", "[]", "--project-root", str(project)
    )
    assert not_object.exit_code != 0
    assert "must be a JSON object" in not_object.output
