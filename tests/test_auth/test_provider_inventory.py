"""Read-only provider & auth inventory tests (design §17.3 P25).

The workbench must answer "which profile is active, which model/base URL does
it resolve to, where does its credential come from, and what is invalid?"
without creating the config directory, migrating legacy plaintext credentials,
or ever emitting a secret value.
"""

from __future__ import annotations

import json
import stat
import sys
import types
from pathlib import Path

import pytest

from iterate_harness.auth import storage as storage_module
from iterate_harness.auth.inventory import (
    build_provider_inventory,
    provider_to_markdown,
    render_provider_inventory,
)
from iterate_harness.auth.storage import _FERNET_MARKER, store_credential
from iterate_harness.config.settings import (
    AUTH_SOURCE_ENV_VARS,
    default_provider_profiles,
)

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
    """Isolate config, env vars, keyring and Fernet state for every test."""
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


def _write_credentials(config: Path, payload: object, *, mode: int = 0o600) -> Path:
    config.mkdir(parents=True, exist_ok=True)
    target = config / "credentials.json"
    target.write_text(json.dumps(payload), encoding="utf-8")
    target.chmod(mode)
    return target


def _profile(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "label": "Custom",
        "provider": "openai",
        "api_format": "openai",
        "auth_source": "openai_api_key",
        "default_model": "gpt-5.4",
    }
    base.update(overrides)
    return base


def _row(inventory: dict, name: str) -> dict:
    return next(row for row in inventory["profiles"] if row["name"] == name)


def _kinds(inventory: dict) -> list[str]:
    return [problem["kind"] for problem in inventory["problems"]]


# ---------------------------------------------------------------------------
# Defaults and read-only guarantees
# ---------------------------------------------------------------------------


def test_default_inventory_is_read_only_and_uses_builtin_catalog(
    isolated_env: Path,
) -> None:
    inventory = build_provider_inventory()

    assert inventory["config_dir"] == str(isolated_env)
    assert not isolated_env.exists()
    assert inventory["settings_exists"] is False
    assert inventory["active"]["name"] == "claude-api"
    assert inventory["active"]["configured"] is False
    assert inventory["active"]["auth_state"] == "missing"
    assert inventory["active"]["credential_source"] == "missing"
    assert inventory["active"]["model"] == "claude-sonnet-4-6"
    assert inventory["summary"]["profile_count"] == len(default_provider_profiles())
    assert inventory["summary"]["severity"] == "warning"
    assert inventory["summary"]["active_configured"] is False
    # Local endpoints need no API key and stay ready.
    assert _row(inventory, "ollama")["configured"] is True
    assert _row(inventory, "ollama")["credential_source"] == "local"
    assert _kinds(inventory) == ["active_credential_missing"]
    assert all(row["origin"] == "builtin" for row in inventory["profiles"])
    # The shared auth-source table covers every known API-key source.
    assert {row["auth_source"] for row in inventory["auth_sources"]} == set(
        AUTH_SOURCE_ENV_VARS
    )


def test_inventory_does_not_create_config_dir_when_missing(
    tmp_path: Path, isolated_env: Path
) -> None:
    render_provider_inventory(build_provider_inventory())
    provider_to_markdown(build_provider_inventory())

    assert not isolated_env.exists()
    assert not (tmp_path / "home" / ".iterate-harness").exists()


# ---------------------------------------------------------------------------
# Credential sources
# ---------------------------------------------------------------------------


def test_env_credential_is_resolved_without_leaking_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret-value")
    inventory = build_provider_inventory()

    assert inventory["active"]["configured"] is True
    assert inventory["active"]["credential_source"] == "env:ANTHROPIC_API_KEY"
    assert inventory["summary"]["active_state"] == "configured"
    assert "active_credential_missing" not in _kinds(inventory)
    source_row = next(
        row for row in inventory["auth_sources"] if row["auth_source"] == "anthropic_api_key"
    )
    assert source_row["configured"] is True
    assert source_row["source"] == "env:ANTHROPIC_API_KEY"

    rendered = (
        json.dumps(inventory, ensure_ascii=False)
        + render_provider_inventory(inventory)
        + provider_to_markdown(inventory)
    )
    assert "sk-ant-secret-value" not in rendered


@pytest.mark.parametrize(
    ("source", "profile_name", "env_var"),
    [
        ("deepseek_api_key", "deepseek", "DEEPSEEK_API_KEY"),
        ("zhipu_api_key", "zhipu", "ZHIPUAI_API_KEY"),
        ("orcarouter_api_key", "orcarouter", "ORCA_KEY"),
        ("dashscope_api_key", "qwen", "DASHSCOPE_API_KEY"),
    ],
)
def test_each_auth_source_reads_its_own_env_var(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    profile_name: str,
    env_var: str,
) -> None:
    _write_settings(
        isolated_env,
        {"active_profile": profile_name, "profiles": {}},
    )
    monkeypatch.setenv(env_var, "sk-other-secret")
    inventory = build_provider_inventory()

    assert inventory["active"]["name"] == profile_name
    assert inventory["active"]["configured"] is True
    assert inventory["active"]["credential_source"] == f"env:{env_var}"
    row = next(r for r in inventory["auth_sources"] if r["auth_source"] == source)
    assert row["configured"] is True
    assert row["source"] == f"env:{env_var}"
    assert "sk-other-secret" not in json.dumps(inventory, ensure_ascii=False)


def test_file_credential_is_reported_by_namespace_without_value(
    isolated_env: Path,
) -> None:
    _write_settings(isolated_env, {"active_profile": "deepseek", "profiles": {}})
    store_credential("deepseek", "api_key", "sk-file-secret", use_keyring=False)

    inventory = build_provider_inventory()

    assert inventory["active"]["configured"] is True
    assert inventory["active"]["credential_source"] == "file:deepseek"
    row = _row(inventory, "deepseek")
    assert row["credential_source"] == "file:deepseek"
    assert row["credential_namespace"] == "deepseek"
    credentials = inventory["credentials"]
    assert credentials["exists"] is True
    assert credentials["permissions_ok"] is True
    assert credentials["file_mode"] == "600"
    assert credentials["providers"] == ["deepseek"]
    assert credentials["entries"] == [{"namespace": "deepseek", "keys": ["api_key"]}]
    assert "sk-file-secret" not in json.dumps(inventory, ensure_ascii=False)
    assert "sk-file-secret" not in render_provider_inventory(inventory)
    assert "sk-file-secret" not in provider_to_markdown(inventory)


def test_keyring_credential_is_reported_by_namespace(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(storage_module, "_keyring_available", lambda: True)

    class FakeKeyring:
        @staticmethod
        def get_password(service: str, key: str) -> str | None:
            if service == "iterate_harness" and key == "moonshot:api_key":
                return "sk-keyring-secret"
            return None

    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(**vars(FakeKeyring)))
    _write_settings(
        isolated_env,
        {"active_profile": "moonshot", "profiles": {}},
    )

    inventory = build_provider_inventory()

    assert inventory["credentials"]["keyring_available"] is True
    assert inventory["active"]["configured"] is True
    assert inventory["active"]["credential_source"] == "keyring:moonshot"
    assert _row(inventory, "moonshot")["credential_source"] == "keyring:moonshot"
    assert "sk-keyring-secret" not in json.dumps(inventory, ensure_ascii=False)


def test_local_profile_needs_no_credential(isolated_env: Path) -> None:
    _write_settings(isolated_env, {"active_profile": "ollama", "profiles": {}})

    inventory = build_provider_inventory()

    assert inventory["active"]["configured"] is True
    assert inventory["active"]["credential_source"] == "local"
    assert inventory["summary"]["severity"] == "ok"
    assert inventory["problems"] == []


def test_settings_flat_api_key_is_reported_without_value(isolated_env: Path) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "claude-api",
            "profiles": {},
            "api_key": "sk-settings-secret",
        },
    )

    inventory = build_provider_inventory()

    assert inventory["active"]["configured"] is True
    assert inventory["active"]["credential_source"] == "settings"
    row = next(r for r in inventory["auth_sources"] if r["auth_source"] == "anthropic_api_key")
    assert row["configured"] is True
    assert row["source"] == "settings"
    assert "sk-settings-secret" not in json.dumps(inventory, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Profile-scoped credential slots (bug fix regression)
# ---------------------------------------------------------------------------


def test_credential_slot_is_not_masked_by_provider_level_credential(
    isolated_env: Path,
) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "team-work",
            "profiles": {
                "team-work": _profile(
                    label="Team Work",
                    credential_slot="work",
                )
            },
        },
    )
    # Provider-level key exists, but the slotted profile must not see it.
    store_credential("openai", "api_key", "sk-provider-secret", use_keyring=False)

    inventory = build_provider_inventory()

    row = _row(inventory, "team-work")
    assert row["credential_slot"] == "work"
    assert row["credential_namespace"] == "profile:work"
    assert row["configured"] is False
    assert row["auth_state"] == "missing"
    assert row["credential_source"] == "missing"
    assert "credential_slot 'work'" in row["missing_reason"]
    assert "team-work --api-key" in row["remedy"]
    assert inventory["active"]["configured"] is False
    assert any(
        p["kind"] == "active_credential_missing" and p["target"] == "team-work"
        for p in inventory["problems"]
    )
    # The non-slotted built-in profile still sees the provider-level key.
    assert _row(inventory, "openai-compatible")["configured"] is True

    # A scoped credential in the profile's slot satisfies the slotted profile.
    store_credential("profile:work", "api_key", "sk-slot-secret", use_keyring=False)
    inventory = build_provider_inventory()
    row = _row(inventory, "team-work")
    assert row["configured"] is True
    assert row["credential_source"] == "file:profile:work"
    rendered = json.dumps(inventory, ensure_ascii=False)
    assert "sk-provider-secret" not in rendered
    assert "sk-slot-secret" not in rendered


def test_credential_slot_ignores_flat_settings_api_key_but_env_still_applies(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "team-work",
            "profiles": {
                "team-work": _profile(label="Team Work", credential_slot="work")
            },
            "api_key": "sk-settings-secret",
        },
    )

    inventory = build_provider_inventory()
    row = _row(inventory, "team-work")
    assert row["configured"] is False
    # The non-slotted built-in profile does see the flat settings.api_key.
    assert _row(inventory, "claude-api")["configured"] is True

    # resolve_auth still honours the auth source's env var for slotted profiles.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-secret")
    inventory = build_provider_inventory()
    row = _row(inventory, "team-work")
    assert row["configured"] is True
    assert row["credential_source"] == "env:OPENAI_API_KEY"


def test_duplicate_credential_slots_are_reported_once(isolated_env: Path) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "one",
            "profiles": {
                "one": _profile(label="One", credential_slot="shared"),
                "two": _profile(label="Two", credential_slot="shared"),
                "plain": _profile(label="Plain"),
            },
        },
    )

    inventory = build_provider_inventory()

    collisions = [
        p for p in inventory["problems"] if p["kind"] == "credential_slot_collision"
    ]
    assert len(collisions) == 1
    assert collisions[0]["target"] == "shared"
    assert "one" in collisions[0]["detail"] and "two" in collisions[0]["detail"]
    assert collisions[0]["severity"] == "warning"
    assert _row(inventory, "one")["valid"] is True  # slot collision is cross-profile


# ---------------------------------------------------------------------------
# Origins: custom / override / legacy
# ---------------------------------------------------------------------------


def test_custom_and_override_origins_merge_builtin_defaults(isolated_env: Path) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "my-custom",
            "profiles": {
                "deepseek": {
                    "label": "My DeepSeek",
                    "provider": "deepseek",
                    "api_format": "openai",
                    "auth_source": "deepseek_api_key",
                    "default_model": "deepseek-reasoner",
                },
                "my-custom": _profile(label="Custom"),
            },
        },
    )

    inventory = build_provider_inventory()

    override = _row(inventory, "deepseek")
    assert override["origin"] == "override"
    # Built-in base_url is inherited when the override leaves it unset.
    assert override["base_url"] == "https://api.deepseek.com/v1"
    assert override["model"] == "deepseek-reasoner"
    custom = _row(inventory, "my-custom")
    assert custom["origin"] == "custom"
    assert custom["active"] is True
    assert inventory["summary"]["override_count"] == 1
    assert inventory["summary"]["custom_count"] == 1


def test_legacy_flat_settings_are_imported_and_flagged(isolated_env: Path) -> None:
    _write_settings(
        isolated_env,
        {
            "provider": "openai",
            "api_format": "openai",
            "model": "gpt-5.4",
            "base_url": "https://legacy.example.test/v1",
        },
    )

    inventory = build_provider_inventory()

    legacy_rows = [row for row in inventory["profiles"] if row["origin"] == "legacy"]
    assert len(legacy_rows) == 1
    legacy = legacy_rows[0]
    assert legacy["active"] is True
    assert legacy["base_url"] == "https://legacy.example.test/v1"
    assert inventory["active"]["name"] == legacy["name"]
    assert any(p["kind"] == "settings_legacy_flat" and p["severity"] == "info" for p in inventory["problems"])


def test_empty_settings_object_does_not_add_legacy_profile(isolated_env: Path) -> None:
    _write_settings(isolated_env, {})

    inventory = build_provider_inventory()

    assert all(row["origin"] == "builtin" for row in inventory["profiles"])
    assert "settings_legacy_flat" not in _kinds(inventory)


# ---------------------------------------------------------------------------
# Validation problems
# ---------------------------------------------------------------------------


def test_profile_field_validation_reports_every_problem_with_remedy(
    isolated_env: Path,
) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "bad",
            "profiles": {
                "bad": {
                    "label": "",
                    "provider": "openai",
                    "api_format": "bogus",
                    "auth_source": "nope",
                    "default_model": "",
                    "base_url": "ftp://example.test",
                    "allowed_models": ["allowed-model"],
                    "context_window_tokens": 100000,
                    "auto_compact_threshold_tokens": 120000,
                }
            },
        },
    )

    inventory = build_provider_inventory()
    kinds = _kinds(inventory)
    for expected in (
        "api_format_invalid",
        "auth_source_invalid",
        "base_url_invalid",
        "default_model_missing",
        "label_missing",
        "auto_compact_threshold_exceeds_window",
    ):
        assert expected in kinds, expected
    row = _row(inventory, "bad")
    assert row["valid"] is False
    assert "api_format_invalid" in row["issues"]
    assert row["configured"] is False
    assert row["remedy"]
    problem = next(p for p in inventory["problems"] if p["kind"] == "api_format_invalid")
    assert problem["remedy"]
    assert problem["severity"] == "error"


def test_model_outside_allowed_models_and_overflow_threshold(isolated_env: Path) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "claude-api",
            "profiles": {
                "bounded": _profile(
                    label="Bounded",
                    last_model="model-b",
                    allowed_models=["model-a"],
                    context_window_tokens=100000,
                    auto_compact_threshold_tokens=100000,
                )
            },
        },
    )

    inventory = build_provider_inventory()
    kinds = _kinds(inventory)

    assert "model_not_allowed" in kinds
    assert "auto_compact_threshold_exceeds_window" in kinds
    bounded = _row(inventory, "bounded")
    assert bounded["model"] == "model-b"
    assert "model_not_allowed" in bounded["issues"]
    problem = next(
        p for p in inventory["problems"] if p["kind"] == "auto_compact_threshold_exceeds_window"
    )
    assert "--auto-compact-threshold-tokens 80000" in problem["remedy"]


def test_non_positive_context_values_and_api_key_auth_source_check(
    isolated_env: Path,
) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "claude-api",
            "profiles": {
                "negative": _profile(
                    label="Negative",
                    context_window_tokens=-5,
                    auto_compact_threshold_tokens=0,
                ),
                "non_api_key": _profile(
                    label="Weird",
                    auth_source="local_but_not_api",
                ),
            },
        },
    )

    kinds = _kinds(build_provider_inventory())

    assert "context_window_invalid" in kinds
    assert "auto_compact_threshold_invalid" in kinds
    assert "auth_source_invalid" in kinds


def test_invalid_profile_entry_is_reported_and_active_row_is_synthesized(
    isolated_env: Path,
) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "broken",
            "profiles": {"broken": {"label": "Only label"}, "not-object": "nope"},
        },
    )

    inventory = build_provider_inventory()
    kinds = _kinds(inventory)
    assert "profile_invalid" in kinds
    assert "active_profile_invalid" in kinds
    assert "profile_missing" not in kinds
    row = _row(inventory, "broken")
    assert row["origin"] == "invalid"
    assert row["active"] is True
    assert row["configured"] is False
    assert row["auth_state"] == "invalid"
    assert row["issues"] == ["profile_invalid"]
    assert row["remedy"]
    assert row["missing_reason"]
    # The non-object entry is reported too, without crashing the inventory.
    assert any(
        p["kind"] == "profile_invalid" and p["target"] == "not-object"
        for p in inventory["problems"]
    )


def test_missing_active_profile_is_reported(isolated_env: Path) -> None:
    _write_settings(
        isolated_env,
        {"active_profile": "ghost", "profiles": {}},
    )

    inventory = build_provider_inventory()

    assert any(
        p["kind"] == "active_profile_missing" and p["severity"] == "error"
        for p in inventory["problems"]
    )
    ghost = _row(inventory, "ghost")
    assert ghost["origin"] == "invalid"
    assert ghost["active"] is True
    assert ghost["issues"] == ["profile_missing"]
    assert inventory["active"]["auth_state"] == "invalid"
    assert inventory["active"]["configured"] is False


def test_invalid_settings_shapes_are_reported_without_quarantine(
    isolated_env: Path,
) -> None:
    config = isolated_env
    config.mkdir(parents=True, exist_ok=True)
    settings_path = config / "settings.json"
    settings_path.write_text("{not valid json", encoding="utf-8")

    inventory = build_provider_inventory()

    assert inventory["settings_exists"] is True
    problem = next(p for p in inventory["problems"] if p["kind"] == "settings_json")
    assert problem["severity"] == "error"
    assert problem["remedy"]
    assert inventory["summary"]["severity"] == "error"
    # Read-only: no quarantine copy or lock file is created.
    assert sorted(p.name for p in config.iterdir()) == ["settings.json"]

    _write_settings(config, {"active_profile": "claude-api", "profiles": []})
    inventory = build_provider_inventory()
    assert any(
        p["kind"] == "settings_profiles_invalid" and p["severity"] == "error"
        for p in inventory["problems"]
    )


def test_settings_path_not_regular_file_is_reported(isolated_env: Path) -> None:
    isolated_env.mkdir(parents=True, exist_ok=True)
    (isolated_env / "settings.json").mkdir()

    inventory = build_provider_inventory()

    assert inventory["settings_exists"] is True
    problem = next(p for p in inventory["problems"] if p["kind"] == "settings_file")
    assert problem["severity"] == "error"
    assert problem["remedy"]


# ---------------------------------------------------------------------------
# Credentials file inspection (read-only)
# ---------------------------------------------------------------------------


def test_credentials_file_inspection_is_read_only_and_never_leaks(
    isolated_env: Path,
) -> None:
    _write_settings(isolated_env, {"active_profile": "deepseek", "profiles": {}})
    valid_other = storage_module._encrypt_value("sk-anthropic-secret")
    raw = {
        "anthropic": {"api_key": valid_other},
        "deepseek": {"api_key": "sk-legacy-plaintext-secret"},
        "moonshot": {"api_key": _FERNET_MARKER + "not-a-real-token"},
        "broken": "not-a-mapping",
    }
    creds_path = _write_credentials(isolated_env, raw, mode=0o644)
    before = creds_path.read_text(encoding="utf-8")

    inventory = build_provider_inventory()

    credentials = inventory["credentials"]
    assert credentials["exists"] is True
    assert credentials["file_mode"] == "644"
    assert credentials["permissions_ok"] is False
    assert credentials["legacy_plaintext"] is True
    assert credentials["providers"] == ["anthropic", "deepseek", "moonshot"]
    assert credentials["entries"] == [
        {"namespace": "anthropic", "keys": ["api_key"]},
        {"namespace": "deepseek", "keys": ["api_key"]},
        {"namespace": "moonshot", "keys": ["api_key"]},
    ]
    assert credentials["undecryptable"] == [{"namespace": "moonshot", "key": "api_key"}]
    assert {
        "credentials_permissions",
        "credentials_legacy_plaintext",
        "credential_undecryptable",
        "credentials_malformed",
    }.issubset(set(_kinds(inventory)))
    # Legacy plaintext is usable for auth without being rewritten on disk.
    assert inventory["active"]["configured"] is True
    assert inventory["active"]["credential_source"] == "file:deepseek"
    after = creds_path.read_text(encoding="utf-8")
    assert after == before
    assert stat.S_IMODE(creds_path.stat().st_mode) == 0o644
    rendered = (
        json.dumps(inventory, ensure_ascii=False)
        + render_provider_inventory(inventory)
        + provider_to_markdown(inventory)
    )
    for secret in (
        "sk-legacy-plaintext-secret",
        "sk-anthropic-secret",
    ):
        assert secret not in rendered


def test_corrupted_credentials_file_is_reported(isolated_env: Path, monkeypatch) -> None:
    _write_settings(isolated_env, {"active_profile": "deepseek", "profiles": {}})
    config = isolated_env
    config.mkdir(parents=True, exist_ok=True)
    (config / "credentials.json").write_text("{broken", encoding="utf-8")

    inventory = build_provider_inventory()

    credentials = inventory["credentials"]
    assert credentials["corrupted"] is True
    assert credentials["readable"] is False
    assert credentials["error"]
    assert inventory["summary"]["credentials_corrupted"] is True
    problem = next(p for p in inventory["problems"] if p["kind"] == "credentials_json")
    assert problem["severity"] == "error"
    assert problem["remedy"]
    assert inventory["active"]["configured"] is False


def test_undecryptable_credential_marks_profile_unreadable(isolated_env: Path) -> None:
    _write_settings(isolated_env, {"active_profile": "moonshot", "profiles": {}})
    _write_credentials(
        isolated_env, {"moonshot": {"api_key": _FERNET_MARKER + "garbage"}}
    )

    inventory = build_provider_inventory()

    row = _row(inventory, "moonshot")
    assert row["configured"] is False
    assert row["auth_state"] == "unreadable"
    assert row["credential_source"] == "unreadable"
    assert "无法解密" in row["missing_reason"]
    assert inventory["summary"]["active_state"] == "unreadable"


def test_credentials_path_not_regular_file_is_reported(isolated_env: Path) -> None:
    _write_settings(isolated_env, {"active_profile": "claude-api", "profiles": {}})
    isolated_env.mkdir(parents=True, exist_ok=True)
    (isolated_env / "credentials.json").mkdir()

    inventory = build_provider_inventory()

    assert inventory["credentials"]["corrupted"] is True
    assert inventory["credentials"]["readable"] is False
    assert any(p["kind"] == "credentials_file" for p in inventory["problems"])


# ---------------------------------------------------------------------------
# Environment overrides and rendering
# ---------------------------------------------------------------------------


def test_env_overrides_effective_active_fields_show_names_only(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "deepseek",
            "profiles": {},
        },
    )
    monkeypatch.setenv("ITERATE_PROVIDER", "openai")
    monkeypatch.setenv("ITERATE_API_FORMAT", "openai")
    monkeypatch.setenv("ITERATE_BASE_URL", "https://override.example.test/v1")
    monkeypatch.setenv("ITERATE_MODEL", "override-model")
    monkeypatch.setenv("ITERATE_CONTEXT_WINDOW_TOKENS", "12345")

    inventory = build_provider_inventory()
    active = inventory["active"]

    assert active["provider"] == "openai"
    assert active["api_format"] == "openai"
    assert active["base_url"] == "https://override.example.test/v1"
    assert active["model"] == "override-model"
    for name in (
        "ITERATE_PROVIDER",
        "ITERATE_API_FORMAT",
        "ITERATE_BASE_URL",
        "ITERATE_MODEL",
        "ITERATE_CONTEXT_WINDOW_TOKENS",
    ):
        assert name in active["env_overrides"]
        assert name in inventory["env_overrides"]
    assert inventory["summary"]["env_override_count"] >= 5
    assert "override-model" in render_provider_inventory(inventory)


def test_provider_scoped_env_overrides_only_apply_without_explicit_values(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_settings(isolated_env, {"active_profile": "claude-api", "profiles": {}})
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-haiku-4-5")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://proxy.example.test")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://openai-proxy.example.test")

    inventory = build_provider_inventory()
    active = inventory["active"]

    assert active["model"] == "claude-haiku-4-5"
    assert active["base_url"] == "https://proxy.example.test"
    assert "ANTHROPIC_MODEL" in active["env_overrides"]
    assert "ANTHROPIC_BASE_URL" in active["env_overrides"]
    # Only the variable that actually wins is reported as an override.
    assert "OPENAI_BASE_URL" not in active["env_overrides"]

    monkeypatch.delenv("ANTHROPIC_BASE_URL")
    inventory = build_provider_inventory()
    assert inventory["active"]["base_url"] == "https://openai-proxy.example.test"
    assert "OPENAI_BASE_URL" in inventory["active"]["env_overrides"]
    assert "ANTHROPIC_BASE_URL" not in inventory["active"]["env_overrides"]
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://proxy.example.test")

    # An explicit profile model wins over ANTHROPIC_MODEL.
    _write_settings(
        isolated_env,
        {
            "active_profile": "claude-api",
            "profiles": {
                "claude-api": _profile(
                    label="Anthropic",
                    provider="anthropic",
                    api_format="anthropic",
                    auth_source="anthropic_api_key",
                    default_model="claude-sonnet-4-6",
                    last_model="claude-opus-4-6",
                )
            },
        },
    )
    inventory = build_provider_inventory()
    assert inventory["active"]["model"] == "claude-opus-4-6"
    assert "ANTHROPIC_MODEL" not in inventory["active"]["env_overrides"]


def test_text_and_markdown_rendering_include_actionable_sections(
    isolated_env: Path,
) -> None:
    _write_settings(
        isolated_env,
        {
            "active_profile": "deepseek",
            "profiles": {
                "bad | name": _profile(label="Bad", api_format="bogus")
            },
        },
    )
    inventory = build_provider_inventory()

    text = render_provider_inventory(inventory)
    markdown = provider_to_markdown(inventory)

    assert "Provider 与认证工作台" in text
    assert "当前 profile: deepseek" in text
    assert "api_format_invalid" in text
    assert "修复:" in text
    assert "摘要: severity=error" in text
    assert markdown.startswith("# Provider 与认证")
    assert "## Profiles" in markdown
    assert "## 认证源" in markdown
    assert "## 问题" in markdown
    assert "| `bad \\| name` |" in markdown
    assert markdown.endswith("\n")
