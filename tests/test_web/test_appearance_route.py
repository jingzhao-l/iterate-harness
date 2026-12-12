"""Appearance & input workbench routes.

Pins the console contract: read-only inventory, 422 without ``confirm``,
validation of theme/style/action names, audit entries, and the existing
``keybindings.json`` write path.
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
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    return config


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _audit(project: Path) -> str:
    return (project / ".iterate" / "web-audit.jsonl").read_text(encoding="utf-8")


def test_inventory_is_read_only(client: TestClient, project: Path) -> None:
    response = client.get("/api/v1/appearance", params={"project_root": str(project)})
    assert response.status_code == 200
    payload = response.json()
    assert payload["project_root"] == str(project)
    assert payload["active"]["theme"] == "default"
    assert len(payload["themes"]["available"]) == 5
    assert payload["problems"] == []


def test_missing_project_root_is_404(client: TestClient, tmp_path: Path) -> None:
    response = client.get(
        "/api/v1/appearance", params={"project_root": str(tmp_path / "nope")}
    )
    assert response.status_code == 404


def test_theme_requires_confirm_and_is_audited(
    client: TestClient, project: Path
) -> None:
    no_confirm = client.post(
        "/api/v1/appearance/theme",
        params={"project_root": str(project), "value": "dark"},
    )
    assert no_confirm.status_code == 422

    ok = client.post(
        "/api/v1/appearance/theme",
        params={"project_root": str(project), "value": "dark", "confirm": "true"},
    )
    assert ok.status_code == 200
    assert ok.json()["target"] == "dark"
    assert "appearance.set-theme" in _audit(project)

    view = client.get(
        "/api/v1/appearance", params={"project_root": str(project)}
    ).json()
    assert view["active"]["theme"] == "dark"


def test_unknown_theme_is_422(client: TestClient, project: Path) -> None:
    response = client.post(
        "/api/v1/appearance/theme",
        params={"project_root": str(project), "value": "nope", "confirm": "true"},
    )
    assert response.status_code == 422
    assert "未知主题" in response.json()["detail"]


def test_output_style_and_voice_writes(client: TestClient, project: Path) -> None:
    style = client.post(
        "/api/v1/appearance/output-style",
        params={"project_root": str(project), "value": "compact", "confirm": "true"},
    )
    assert style.status_code == 200
    assert style.json()["target"] == "compact"

    voice = client.post(
        "/api/v1/appearance/voice",
        params={"project_root": str(project), "enabled": "true", "confirm": "true"},
    )
    assert voice.status_code == 200
    assert voice.json()["target"] == "on"
    assert "appearance.set-voice" in _audit(project)


def test_keybinding_upsert_and_remove(
    client: TestClient, project: Path, isolated_config: Path
) -> None:
    no_confirm = client.put(
        "/api/v1/appearance/keybinding",
        params={
            "project_root": str(project),
            "key": "ctrl+shift+p",
            "action": "quit",
        },
    )
    assert no_confirm.status_code == 422

    created = client.put(
        "/api/v1/appearance/keybinding",
        params={
            "project_root": str(project),
            "key": "ctrl+shift+p",
            "action": "quit",
            "confirm": "true",
        },
    )
    assert created.status_code == 200
    assert created.json()["target"] == "ctrl+shift+p"
    stored = json.loads((isolated_config / "keybindings.json").read_text())
    assert stored == {"ctrl+shift+p": "quit"}
    assert "appearance.bind-key" in _audit(project)

    bad = client.put(
        "/api/v1/appearance/keybinding",
        params={
            "project_root": str(project),
            "key": "ctrl+shift+p",
            "action": "nope",
            "confirm": "true",
        },
    )
    assert bad.status_code == 422

    removed = client.delete(
        "/api/v1/appearance/keybinding",
        params={
            "project_root": str(project),
            "key": "ctrl+shift+p",
            "confirm": "true",
        },
    )
    assert removed.status_code == 200
    assert json.loads((isolated_config / "keybindings.json").read_text()) == {}
    assert "appearance.unbind-key" in _audit(project)

    missing = client.delete(
        "/api/v1/appearance/keybinding",
        params={
            "project_root": str(project),
            "key": "ctrl+shift+p",
            "confirm": "true",
        },
    )
    assert missing.status_code == 404
