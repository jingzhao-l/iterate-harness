"""CLI tests for ``ih provider status|validate|export`` (design §17.3 P25)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from iterate_harness.auth import storage as storage_module
from iterate_harness.auth.storage import store_credential
from iterate_harness.cli import app
from iterate_harness.config.settings import AUTH_SOURCE_ENV_VARS

runner = CliRunner()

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


def _write_settings(config: Path, payload: object) -> Path:
    config.mkdir(parents=True, exist_ok=True)
    target = config / "settings.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    return target


def test_provider_status_text_and_json_are_read_only(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-cli-secret")

    text = runner.invoke(app, ["provider", "status"])
    assert text.exit_code == 0, text.output
    assert "Provider 与认证工作台" in text.output
    assert "当前 profile: claude-api" in text.output
    assert "Profiles（13）" in text.output
    assert "认证源：" in text.output
    assert "sk-ant-cli-secret" not in text.output

    as_json = runner.invoke(app, ["provider", "status", "--json"])
    assert as_json.exit_code == 0, as_json.output
    payload = json.loads(as_json.output)
    assert payload["active"]["name"] == "claude-api"
    assert payload["active"]["configured"] is True
    assert payload["active"]["credential_source"] == "env:ANTHROPIC_API_KEY"
    assert payload["summary"]["severity"] == "ok"
    assert "sk-ant-cli-secret" not in as_json.output
    # The CLI module's auto-update probe may create the config directory in a
    # background thread, but these read-only commands must not write config.
    assert not (isolated_env / "settings.json").exists()
    assert not (isolated_env / "credentials.json").exists()


def test_provider_validate_healthy_local_profile_passes_even_strict(
    isolated_env: Path,
) -> None:
    _write_settings(isolated_env, {"active_profile": "ollama", "profiles": {}})

    relaxed = runner.invoke(app, ["provider", "validate"])
    assert relaxed.exit_code == 0, relaxed.output
    assert "OK:" in relaxed.output
    assert "ollama" in relaxed.output

    strict = runner.invoke(app, ["provider", "validate", "--strict", "--json"])
    assert strict.exit_code == 0, strict.output
    payload = json.loads(strict.output)
    assert payload["ok"] is True
    assert payload["problems"] == []
    assert payload["summary"]["severity"] == "ok"


def test_provider_validate_warning_passes_by_default_and_fails_strict(
    isolated_env: Path,
) -> None:
    # Default claude-api has no credential: that is a warning, not an error.
    relaxed = runner.invoke(app, ["provider", "validate"])
    assert relaxed.exit_code == 0, relaxed.output
    assert "active_credential_missing" in relaxed.output
    assert "warning(s) ignored" in relaxed.output
    assert "OK:" in relaxed.output

    strict = runner.invoke(app, ["provider", "validate", "--strict"])
    assert strict.exit_code == 1
    assert "FAILED: 0 error(s), 1 warning(s)" in strict.output

    strict_json = runner.invoke(
        app, ["provider", "validate", "--strict", "--json"]
    )
    assert strict_json.exit_code == 1
    payload = json.loads(strict_json.output)
    assert payload["ok"] is False
    assert payload["summary"]["problem_count"] == 1
    assert payload["problems"][0]["kind"] == "active_credential_missing"
    assert payload["problems"][0]["remedy"]


def test_provider_validate_errors_fail_without_strict(isolated_env: Path) -> None:
    config = isolated_env
    config.mkdir(parents=True, exist_ok=True)
    (config / "settings.json").write_text("{broken", encoding="utf-8")

    result = runner.invoke(app, ["provider", "validate"])
    assert result.exit_code == 1
    assert "settings_json" in result.output
    assert "FAILED" in result.output

    as_json = runner.invoke(app, ["provider", "validate", "--json"])
    assert as_json.exit_code == 1
    payload = json.loads(as_json.output)
    assert payload["ok"] is False
    assert payload["summary"]["error_count"] == 1


def test_provider_export_markdown_json_and_output_file(
    isolated_env: Path, tmp_path: Path
) -> None:
    _write_settings(isolated_env, {"active_profile": "deepseek", "profiles": {}})
    store_credential("deepseek", "api_key", "sk-export-secret", use_keyring=False)

    md = runner.invoke(app, ["provider", "export", "--format", "md"])
    assert md.exit_code == 0, md.output
    assert md.output.startswith("# Provider 与认证")
    assert "| Profile |" in md.output
    assert "deepseek" in md.output
    assert "sk-export-secret" not in md.output

    as_json = runner.invoke(app, ["provider", "export", "--format", "json"])
    assert as_json.exit_code == 0, as_json.output
    payload = json.loads(as_json.output)
    assert payload["active"]["name"] == "deepseek"
    assert payload["active"]["credential_source"] == "file:deepseek"
    assert "sk-export-secret" not in as_json.output

    out = tmp_path / "providers.md"
    written = runner.invoke(
        app, ["provider", "export", "--format", "markdown", "-o", str(out)]
    )
    assert written.exit_code == 0, written.output
    assert "已写入" in written.output
    assert out.read_text(encoding="utf-8").startswith("# Provider 与认证")


def test_provider_export_rejects_unknown_format(
    isolated_env: Path,
) -> None:
    result = runner.invoke(app, ["provider", "export", "--format", "yaml"])
    assert result.exit_code == 2
    assert "format must be json|markdown" in result.output


def test_provider_commands_do_not_write_settings_or_credentials(
    isolated_env: Path,
) -> None:
    for args in (
        ["provider", "status"],
        ["provider", "validate"],
        ["provider", "export"],
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, (args, result.output)
    assert not (isolated_env / "settings.json").exists()
    assert not (isolated_env / "credentials.json").exists()
