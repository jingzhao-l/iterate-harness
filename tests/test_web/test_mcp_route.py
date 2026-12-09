"""MCP workbench route (``GET /api/v1/mcp``).

The route is the console's view over the same inventory as ``ih mcp status``.
These tests pin the read-only default, the explicit live probe, the unknown
server 404, and the bounded timeout contract.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.web.api import create_app

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_mcp_server.py"


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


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


def fixture_server() -> dict[str, object]:
    return {"type": "stdio", "command": sys.executable, "args": [str(FIXTURE)]}


def test_route_defaults_to_static(
    client: TestClient, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    response = client.get("/api/v1/mcp", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["project_root"] == str(project.resolve())
    assert payload["probe"] is False
    assert payload["servers"][0]["state"] == "not_probed"
    assert payload["servers"][0]["source"] == "settings"
    assert payload["summary"]["probed"] == 0


def test_route_probes_on_request_and_returns_tools(
    client: TestClient, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {"fixture": fixture_server()})

    response = client.get(
        "/api/v1/mcp",
        params={"project_root": str(project), "probe": "true", "timeout_ms": 30000},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["probe"] is True
    server = payload["servers"][0]
    assert server["state"] == "connected"
    assert server["tool_count"] == 1
    assert server["tools"][0]["name"] == "hello"
    assert server["tools"][0]["required"] == ["name"]
    assert server["resources"][0]["uri"] == "fixture://readme"
    assert payload["summary"]["connected"] == 1


def test_route_only_filter_and_unknown_server_404(
    client: TestClient, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(
        monkeypatch,
        tmp_path,
        {"fixture": fixture_server(), "other": fixture_server()},
    )

    filtered = client.get(
        "/api/v1/mcp",
        params={"project_root": str(project), "only": "other"},
    )
    assert filtered.status_code == 200
    assert [row["name"] for row in filtered.json()["servers"]] == ["other"]

    missing = client.get(
        "/api/v1/mcp",
        params={"project_root": str(project), "only": "fixtur"},
    )
    assert missing.status_code == 404
    assert "did you mean: fixture" in missing.json()["detail"]


def test_route_rejects_a_non_positive_timeout(
    client: TestClient, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure(monkeypatch, tmp_path, {})

    response = client.get(
        "/api/v1/mcp", params={"project_root": str(project), "timeout_ms": 0}
    )

    assert response.status_code == 422


def test_route_404s_for_missing_root(client: TestClient) -> None:
    response = client.get(
        "/api/v1/mcp",
        params={"project_root": "/nonexistent/iterate-mcp-probe"},
    )
    assert response.status_code == 404
