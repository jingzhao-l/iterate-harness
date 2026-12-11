"""Plugin workbench HTTP routes (design §17.3 P22).

GET routes are the read-only console view of the CLI inventory. The single
write (DELETE) must require explicit confirmation, refuse project plugins, and
leave an audit entry, so a web session cannot delete workspace files by
mistake.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.web.api import create_app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    return config


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _plugin(root: Path, name: str = "fixture", **overrides: object) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    payload = {"name": name, "version": "1.0.0", **overrides}
    (root / "plugin.json").write_text(json.dumps(payload), encoding="utf-8")
    skill = root / "skills" / "deploy" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# Deploy\n", encoding="utf-8")
    return root


def test_inventory_route_reports_plugin_contributions(
    client: TestClient, config_dir: Path, project: Path
) -> None:
    _plugin(config_dir / "plugins" / "fixture")

    response = client.get("/api/v1/plugins", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["discovered"] == 1
    assert payload["summary"]["enabled"] == 1
    [row] = payload["plugins"]
    assert row["name"] == "fixture"
    assert row["source"] == "user"
    assert row["counts"]["skills"] == 1
    assert row["problems"] == []


def test_inventory_route_shows_blocked_project_plugin(
    client: TestClient, config_dir: Path, project: Path
) -> None:
    _plugin(project / ".iterate-harness" / "plugins" / "local", name="local")

    response = client.get("/api/v1/plugins", params={"project_root": str(project)})

    assert response.status_code == 200
    payload = response.json()
    [row] = payload["plugins"]
    assert row["source"] == "project"
    assert row["enabled"] is False
    assert any(p["kind"] == "project_plugins_blocked" for p in row["problems"])


def test_inventory_route_filters_source_without_losing_counts(
    client: TestClient, config_dir: Path, project: Path
) -> None:
    _plugin(config_dir / "plugins" / "user-one", name="user-one")
    _plugin(project / ".iterate-harness" / "plugins" / "local", name="local")

    response = client.get(
        "/api/v1/plugins",
        params={"project_root": str(project), "source": "user"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert [row["name"] for row in payload["plugins"]] == ["user-one"]
    assert payload["summary"]["discovered"] == 2


def test_detail_route_returns_plugin_and_404_with_suggestion(
    client: TestClient, config_dir: Path, project: Path
) -> None:
    _plugin(config_dir / "plugins" / "fixture")

    found = client.get(
        "/api/v1/plugins/detail",
        params={"project_root": str(project), "name": "fixture"},
    )
    missing = client.get(
        "/api/v1/plugins/detail",
        params={"project_root": str(project), "name": "fixtur"},
    )

    assert found.status_code == 200
    assert found.json()["directory"] == "fixture"
    assert missing.status_code == 404
    assert "did you mean: fixture" in missing.json()["detail"]


def test_delete_requires_confirmation(
    client: TestClient, config_dir: Path, project: Path
) -> None:
    plugin = _plugin(config_dir / "plugins" / "fixture")

    response = client.delete(
        "/api/v1/plugins", params={"project_root": str(project), "name": "fixture"}
    )

    assert response.status_code == 422
    assert "confirm=true" in response.json()["detail"]
    assert plugin.exists()


def test_delete_refuses_project_plugin(
    client: TestClient, config_dir: Path, project: Path
) -> None:
    plugin = _plugin(project / ".iterate-harness" / "plugins" / "local", name="local")

    response = client.delete(
        "/api/v1/plugins",
        params={
            "project_root": str(project),
            "name": "local",
            "confirm": True,
        },
    )

    assert response.status_code == 409
    assert "not installed in the user plugin directory" in response.json()["detail"]
    assert plugin.exists()


def test_delete_removes_user_plugin_and_audits(
    client: TestClient, config_dir: Path, project: Path
) -> None:
    plugin = _plugin(config_dir / "plugins" / "fixture")

    response = client.delete(
        "/api/v1/plugins",
        params={"project_root": str(project), "name": "fixture", "confirm": True},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["target"] == "fixture"
    assert not plugin.exists()
    audit = project / ".iterate" / "web-audit.jsonl"
    entries = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
    assert [entry["action"] for entry in entries] == ["plugins.remove"]


def test_delete_unknown_returns_404(client: TestClient, config_dir: Path, project: Path) -> None:
    response = client.delete(
        "/api/v1/plugins",
        params={"project_root": str(project), "name": "absent", "confirm": True},
    )

    assert response.status_code == 404
    assert "plugin not found: absent" in response.json()["detail"]
