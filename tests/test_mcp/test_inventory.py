"""MCP workbench inventory (``ih mcp`` / ``GET /api/v1/mcp``).

The workbench exists because the static capability inventory can only say
"the command exists / the URL parses". These tests pin the live half: a real
stdio server is started, its tools/resources are listed, a failure carries a
copyable remedy, every probe is bounded, and credentials never leak through a
target or an error detail.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from iterate_harness.config.settings import Settings
from iterate_harness.mcp import inventory as inventory_module
from iterate_harness.mcp.config import load_mcp_server_configs_with_sources
from iterate_harness.mcp.inventory import (
    UnknownMcpServerError,
    build_mcp_inventory,
    load_mcp_runtime_configs,
    mcp_transport_preview,
    render_mcp_inventory,
    render_mcp_tools,
)
from iterate_harness.mcp.types import McpStdioServerConfig
from iterate_harness.plugins.schemas import PluginManifest
from iterate_harness.plugins.types import LoadedPlugin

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
) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "settings.json").write_text(
        json.dumps({"mcp_servers": servers}), encoding="utf-8"
    )
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config_dir))
    return config_dir


def fixture_server(name: str = "fixture") -> dict[str, object]:
    return {
        "type": "stdio",
        "command": sys.executable,
        "args": [str(FIXTURE)],
    }


# ---------------------------------------------------------------------------
# Static read
# ---------------------------------------------------------------------------


def test_empty_inventory_is_static_and_explains_how_to_add_one(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {})

    inventory = build_mcp_inventory(project)

    assert inventory["project_root"] == str(project.resolve())
    assert inventory["probe"] is False
    assert inventory["summary"]["servers"] == 0
    assert inventory["servers"] == []
    assert inventory["has_problems"] is False
    assert "No MCP servers configured" in render_mcp_inventory(inventory)
    assert "No MCP servers configured" in render_mcp_tools(inventory)


def test_static_inventory_reports_not_probed_without_starting_anything(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    inventory = build_mcp_inventory(project)

    row = inventory["servers"][0]
    assert row["state"] == "not_probed"
    assert row["status"] == "ok"
    assert row["tools"] == [] and row["resources"] == []
    assert "ih mcp status --server fixture" in row["remedy"]
    assert inventory["summary"]["not_probed"] == 1
    assert inventory["summary"]["probed"] == 0


def test_invalid_command_is_reported_with_a_remedy_and_is_not_probed(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(
        monkeypatch,
        tmp_path,
        {"broken": {"type": "stdio", "command": "iterate-harness-definitely-missing"}},
    )

    inventory = build_mcp_inventory(project, probe=True)

    row = inventory["servers"][0]
    assert row["state"] == "invalid"
    assert row["status"] == "error"
    assert any("command not found" in issue for issue in row["issues"])
    assert "absolute executable path" in row["remedy"]
    assert inventory["has_problems"] is True
    problem = next(item for item in inventory["problems"] if item["kind"] == "mcp")
    assert problem["name"] == "broken"
    assert problem["remedy"]
    # A statically invalid server is skipped, so nothing was started.
    assert inventory["summary"]["probed"] == 0


# ---------------------------------------------------------------------------
# Live probe (real stdio server)
# ---------------------------------------------------------------------------


def test_probe_lists_a_real_servers_tools_and_resources(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    inventory = build_mcp_inventory(project, probe=True, timeout_seconds=30)

    row = inventory["servers"][0]
    assert row["state"] == "connected"
    assert row["elapsed_ms"] is not None
    assert [tool["name"] for tool in row["tools"]] == ["hello"]
    assert row["tools"][0]["required"] == ["name"]
    assert [resource["uri"] for resource in row["resources"]] == ["fixture://readme"]
    assert inventory["summary"]["connected"] == 1
    assert inventory["summary"]["tools"] == 1
    assert inventory["summary"]["resources"] == 1
    assert "hello (required: name)" in render_mcp_inventory(inventory)
    assert "hello (required: name)" in render_mcp_tools(inventory)


def test_probe_reports_a_failed_handshake_without_a_traceback(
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

    inventory = build_mcp_inventory(project, probe=True, timeout_seconds=10)

    row = inventory["servers"][0]
    assert row["state"] == "failed"
    assert row["detail"]
    assert "mcp_servers.bad" in row["remedy"]
    assert row["tools"] == [] and row["resources"] == []
    assert inventory["summary"]["failed"] == 1


def test_probe_is_bounded_by_the_timeout(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(
        monkeypatch,
        tmp_path,
        {
            "slow": {
                "type": "stdio",
                "command": sys.executable,
                "args": ["-c", "import time; time.sleep(10)"],
            }
        },
    )

    inventory = build_mcp_inventory(project, probe=True, timeout_seconds=0.4)

    row = inventory["servers"][0]
    assert row["state"] == "failed"
    assert "timed out" in row["detail"]
    assert "did not answer within 0.4s" in row["remedy"]
    assert row["elapsed_ms"] is not None and row["elapsed_ms"] < 5000


# ---------------------------------------------------------------------------
# Selection / config provenance / redaction
# ---------------------------------------------------------------------------


def test_only_filters_servers_and_unknown_names_suggest_a_match(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(
        monkeypatch,
        tmp_path,
        {"fixture": fixture_server(), "other": fixture_server("other")},
    )

    filtered = build_mcp_inventory(project, only=["other"])
    assert [row["name"] for row in filtered["servers"]] == ["other"]

    with pytest.raises(UnknownMcpServerError) as excinfo:
        build_mcp_inventory(project, only=["fixtur"])
    assert "unknown MCP server: fixtur" in str(excinfo.value)
    assert "did you mean: fixture" in str(excinfo.value)


def test_config_provenance_matches_the_runtime_namespacing() -> None:
    settings = Settings(
        mcp_servers={
            "shared": McpStdioServerConfig(command="settings-command"),
            "own": McpStdioServerConfig(command="own-command"),
        }
    )
    plugin = LoadedPlugin(
        manifest=PluginManifest(name="demo"),
        path=Path("/plugins/demo"),
        enabled=True,
        mcp_servers={
            "shared": McpStdioServerConfig(command="plugin-command"),
            "extra": McpStdioServerConfig(command="extra-command"),
        },
    )
    disabled = LoadedPlugin(
        manifest=PluginManifest(name="off"),
        path=Path("/plugins/off"),
        enabled=False,
        mcp_servers={"hidden": McpStdioServerConfig(command="hidden-command")},
    )

    merged = load_mcp_server_configs_with_sources(settings, [plugin, disabled])

    assert set(merged) == {"shared", "own", "demo:shared", "demo:extra"}
    assert merged["shared"][1] == "settings"
    assert merged["demo:shared"][1] == "plugin:demo"
    assert merged["demo:extra"][1] == "plugin:demo"


def test_runtime_configs_use_the_same_merge_but_return_plain_configs(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    configs = load_mcp_runtime_configs(project)

    assert list(configs) == ["fixture"]
    assert getattr(configs["fixture"], "type") == "stdio"


def test_transport_preview_redacts_userinfo_and_sensitive_query_values() -> None:
    preview = mcp_transport_preview(
        {
            "type": "http",
            "url": "https://alice:hunter2@example.com/sse?token=abc123&region=us",
        }
    )
    assert preview["transport"] == "http"
    assert "hunter2" not in preview["target"]
    assert "abc123" not in preview["target"]
    assert "alice:***@example.com" in preview["target"]
    assert "region=us" in preview["target"]


def test_transport_preview_hides_a_bare_token_userinfo() -> None:
    preview = mcp_transport_preview(
        {"type": "http", "url": "https://ghp_realtokenvalue@example.com/sse"}
    )
    assert "ghp_realtokenvalue" not in preview["target"]
    assert "***@example.com" in preview["target"]


def test_stdio_target_and_error_scrub_secret_arguments() -> None:
    config = {
        "type": "stdio",
        "command": "server",
        "args": ["--token", "argv-secret", "--api-key=query-secret", "SAFE=1"],
    }

    preview = mcp_transport_preview(config)
    assert "argv-secret" not in preview["target"]
    assert "query-secret" not in preview["target"]
    assert "--token ***" in preview["target"]
    assert "--api-key=***" in preview["target"]
    assert "SAFE=1" in preview["target"]

    detail = inventory_module._scrub_detail(
        "failed: server --token argv-secret --api-key=query-secret", config
    )
    assert "argv-secret" not in detail
    assert "query-secret" not in detail



def test_scrubbed_detail_removes_configured_secrets() -> None:
    config = {
        "type": "http",
        "url": "https://alice:hunter2@example.com/sse?token=abc123",
        "headers": {"Authorization": "Bearer supersecret-token"},
    }

    detail = inventory_module._scrub_detail(
        "GET https://alice:hunter2@example.com/sse?token=abc123 failed with "
        "Bearer supersecret-token",
        config,
    )

    assert "hunter2" not in detail
    assert "abc123" not in detail
    assert "supersecret-token" not in detail
    assert "example.com" in detail
