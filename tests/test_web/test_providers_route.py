"""Provider & auth workbench HTTP route tests (design §17.3 P25).

Pins the console contract: read-only inventory projection shared with
``ih provider status|validate``, secrets never echoed, profile-scoped
credential slots not masked by provider-level credentials, and problems with
copyable remedies surfaced for the UI.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from iterate_harness.auth import storage as storage_module
from iterate_harness.auth.storage import store_credential
from iterate_harness.config.settings import AUTH_SOURCE_ENV_VARS
from iterate_harness.web.api import create_app

_EXTRA_ENV_VARS = (
    "ITERATE_MODEL",
    "ITERATE_BASE_URL",
    "ITERATE_API_FORMAT",
    "ITERATE_PROVIDER",
    "ITERATE_CONTEXT_WINDOW_TOKENS",
    "ITERATE_AUTO_COMPACT_THRESHOLD_TOKENS",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_BASE_URL",
    "OPENAI_BASE_URL",
)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    for var in (*AUTH_SOURCE_ENV_VARS.values(), *_EXTRA_ENV_VARS):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(storage_module, "_keyring_available", lambda: False)
    monkeypatch.setattr(storage_module, "_fernet_instance", None)
    monkeypatch.setattr(storage_module, "_fernet_broken", False)
    monkeypatch.setattr(storage_module, "_legacy_migration_attempted", False)
    return config


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _write_settings(config: Path, payload: object) -> Path:
    config.mkdir(parents=True, exist_ok=True)
    target = config / "settings.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


def test_providers_route_returns_read_only_inventory(
    client: TestClient, project: Path, isolated_env: Path
) -> None:
    response = client.get(
        "/api/v1/providers", params={"project_root": str(project)}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["project_root"] == str(project.resolve())
    assert payload["config_dir"] == str(isolated_env)
    assert payload["settings_exists"] is False
    assert payload["credentials_exists"] is False
    assert payload["active"]["name"] == "claude-api"
    assert payload["active"]["configured"] is False
    assert payload["active"]["auth_state"] == "missing"
    assert payload["active"]["model"] == "claude-sonnet-4-6"
    assert payload["credentials"]["exists"] is False
    assert payload["credentials"]["path"] == str(isolated_env / "credentials.json")
    assert payload["summary"]["profile_count"] == len(payload["profiles"])
    assert any(row["name"] == "ollama" and row["configured"] for row in payload["profiles"])
    assert {row["auth_source"] for row in payload["auth_sources"]} == set(
        AUTH_SOURCE_ENV_VARS
    )
    kinds = [problem["kind"] for problem in payload["problems"]]
    assert kinds == ["active_credential_missing"]
    assert not isolated_env.exists()


def test_providers_route_missing_root_is_404(
    client: TestClient, tmp_path: Path
) -> None:
    response = client.get(
        "/api/v1/providers", params={"project_root": str(tmp_path / "nope")}
    )
    assert response.status_code == 404


def test_providers_route_surfaces_problems_remedies_and_never_secrets(
    client: TestClient, project: Path, isolated_env: Path
) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "team-work",
            "profiles": {
                "team-work": {
                    "label": "Team Work",
                    "provider": "openai",
                    "api_format": "bogus",
                    "auth_source": "openai_api_key",
                    "default_model": "gpt-5.4",
                    "credential_slot": "work",
                    "base_url": "ftp://bad.example.test",
                    "context_window_tokens": 100000,
                    "auto_compact_threshold_tokens": 120000,
                },
                "dup": {
                    "label": "Dup",
                    "provider": "openai",
                    "api_format": "openai",
                    "auth_source": "openai_api_key",
                    "default_model": "gpt-5.4",
                    "credential_slot": "work",
                },
            },
            "api_key": "sk-settings-secret",
        },
    )
    # Provider-level key must not satisfy the slotted active profile.
    store_credential("openai", "api_key", "sk-provider-secret", use_keyring=False)
    (isolated_env / "credentials.json").chmod(0o644)

    response = client.get(
        "/api/v1/providers", params={"project_root": str(project)}
    )

    assert response.status_code == 200
    payload = response.json()
    active = payload["active"]
    assert active["name"] == "team-work"
    assert active["configured"] is False
    assert active["auth_state"] == "missing"
    assert active["missing_reason"]
    assert active["remedy"]
    team = next(row for row in payload["profiles"] if row["name"] == "team-work")
    assert team["configured"] is False
    assert team["credential_namespace"] == "profile:work"
    assert team["valid"] is False
    assert "api_format_invalid" in team["issues"]
    assert "base_url_invalid" in team["issues"]
    kinds = {problem["kind"] for problem in payload["problems"]}
    assert {
        "api_format_invalid",
        "base_url_invalid",
        "auto_compact_threshold_exceeds_window",
        "credential_slot_collision",
        "active_credential_missing",
        "credentials_permissions",
    } <= kinds
    assert all(problem["remedy"] for problem in payload["problems"])
    assert payload["summary"]["severity"] == "error"
    assert payload["credentials"]["permissions_ok"] is False
    assert payload["credentials"]["file_mode"] == "644"
    # Built-in profile still sees the provider-level key.
    plain = next(row for row in payload["profiles"] if row["name"] == "openai-compatible")
    assert plain["configured"] is True

    body = response.text
    for secret in ("sk-settings-secret", "sk-provider-secret"):
        assert secret not in body


def test_providers_route_reports_env_source_without_value(
    client: TestClient,
    project: Path,
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_settings(
        isolated_env, {"active_profile": "orcarouter", "profiles": {}}
    )
    monkeypatch.setenv("ORCA_KEY", "sk-orca-top-secret")

    response = client.get(
        "/api/v1/providers", params={"project_root": str(project)}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["active"]["configured"] is True
    assert payload["active"]["credential_source"] == "env:ORCA_KEY"
    assert "sk-orca-top-secret" not in response.text


def test_providers_route_reports_corrupted_credentials(
    client: TestClient, project: Path, isolated_env: Path
) -> None:
    isolated_env.mkdir(parents=True, exist_ok=True)
    (isolated_env / "credentials.json").write_text("{broken", encoding="utf-8")

    response = client.get(
        "/api/v1/providers", params={"project_root": str(project)}
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["credentials_corrupted"] is True
    assert payload["credentials"]["corrupted"] is True
    problem = next(
        p for p in payload["problems"] if p["kind"] == "credentials_json"
    )
    assert problem["severity"] == "error"
    assert problem["remedy"]
