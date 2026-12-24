"""Provider & auth workbench: one read-only view of profiles and credentials.

Provider profiles and credential storage are the most security-sensitive part
of the harness, yet before this module there was no single place to answer:

* which profile is active, and which model / base URL / API format it actually
  resolves to after saved overrides and environment variables;
* where its credential comes from (env / encrypted file / keyring / local /
  missing) — without ever echoing a secret;
* whether a profile's own ``credential_slot`` is configured, instead of the
  provider-level key masking a missing slot;
* whether ``settings.json`` / ``credentials.json`` is corrupt, has loose
  permissions, or contains legacy plaintext credentials;
* which profile fields are invalid (unknown auth source, non-http base URL,
  model outside ``allowed_models``, bad auto-compact thresholds, duplicate
  credential slots).

:func:`build_provider_inventory` is **read-only**: it never creates the config
directory, never runs ``load_settings`` (which creates/quarantines files) and
never calls ``load_credential`` (which migrates legacy plaintext on read). It
parses the files directly, applies only the effective environment overrides by
name, and returns the single model shared by ``ih provider status|validate|
export`` and ``GET /api/v1/providers``.
"""

from __future__ import annotations

import datetime
import json
import os
import stat
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import ValidationError

from iterate_harness.config.paths import resolve_config_dir, resolve_config_file_path
from iterate_harness.config.settings import (
    AUTH_SOURCE_ENV_VARS,
    ProviderProfile,
    Settings,
    _OPENAI_API_FORMATS,
    _profile_from_flat_settings,
    auth_source_env_var,
    auth_source_provider_name,
    auth_source_uses_api_key,
    credential_storage_provider_name,
    default_auth_source_for_provider,
    default_provider_profiles,
    display_label_for_profile,
    display_model_setting,
    resolve_model_setting,
)

UTC = datetime.timezone.utc
_CREDENTIALS_FILE_NAME = "credentials.json"
_LOCAL_AUTH_SOURCE = "local"
_VALID_API_FORMATS = frozenset({"anthropic"}) | _OPENAI_API_FORMATS
_ITERATE_ENV_KEYS = (
    "ITERATE_MODEL",
    "ITERATE_BASE_URL",
    "ITERATE_API_FORMAT",
    "ITERATE_PROVIDER",
    "ITERATE_CONTEXT_WINDOW_TOKENS",
    "ITERATE_AUTO_COMPACT_THRESHOLD_TOKENS",
)
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


def _problem(
    section: str,
    kind: str,
    target: str,
    detail: str,
    remedy: str,
    *,
    severity: str = "warning",
) -> dict[str, str]:
    return {
        "section": section,
        "kind": kind,
        "target": target,
        "severity": severity,
        "detail": detail,
        "remedy": remedy,
    }


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _credentials_path() -> Path:
    return resolve_config_dir() / _CREDENTIALS_FILE_NAME


def _read_settings_file(
    path: Path,
) -> tuple[dict[str, Any], bool, list[dict[str, str]]]:
    """Read settings.json without creating or quarantining anything."""
    problems: list[dict[str, str]] = []
    exists = path.exists() or path.is_symlink()
    if not exists:
        return {}, False, problems
    if not path.is_file():
        problems.append(
            _problem(
                "settings",
                "settings_file",
                str(path),
                f"设置路径不是普通文件：{path}",
                f"先把 {path} 移走（例如 `mv {path} {path}.bak`），再运行 `ih setup` 重建配置。",
                severity="error",
            )
        )
        return {}, True, problems
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        problems.append(
            _problem(
                "settings",
                "settings_json",
                str(path),
                f"设置文件无法解析：{exc}",
                f"修复 {path} 的 JSON 语法，或运行 `ih setup` 重建；当前展示的是内置 profile 默认值。",
                severity="error",
            )
        )
        return {}, True, problems
    if not isinstance(raw, dict):
        problems.append(
            _problem(
                "settings",
                "settings_json",
                str(path),
                "设置文件必须是 JSON 对象。",
                f"修复 {path} 为 JSON 对象，或运行 `ih setup` 重建。",
                severity="error",
            )
        )
        return {}, True, problems
    return raw, True, problems


def _read_credentials_file(
    path: Path,
    problems: list[dict[str, str]],
) -> tuple[dict[str, dict[str, str]], dict[str, set[str]], dict[str, Any]]:
    """Parse credentials.json without migrating or decrypting-write.

    Returns raw string entries, the set of usable entries (only those whose
    Fernet value decrypts or that are legacy plaintext), and the public
    credentials section (namespaces and key names only, never values).
    """
    exists = path.exists() or path.is_symlink()
    section: dict[str, Any] = {
        "path": str(path),
        "exists": exists,
        "file_mode": "",
        "permissions_ok": True,
        "readable": True,
        "corrupted": False,
        "error": "",
        "legacy_plaintext": False,
        "providers": [],
        "entries": [],
        "undecryptable": [],
        "keyring_available": False,
    }
    if not exists:
        return {}, {}, section

    if not path.is_file():
        section.update(
            {
                "readable": False,
                "corrupted": True,
                "error": "credentials path is not a regular file",
            }
        )
        problems.append(
            _problem(
                "credentials",
                "credentials_file",
                str(path),
                f"凭证路径不是普通文件：{path}",
                f"先把 {path} 移走（例如 `mv {path} {path}.bak`），再运行 `ih auth login` 重新保存凭证。",
                severity="error",
            )
        )
        return {}, {}, section

    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        section["file_mode"] = f"{mode:03o}"
        if mode & 0o077:
            section["permissions_ok"] = False
            problems.append(
                _problem(
                    "credentials",
                    "credentials_permissions",
                    str(path),
                    f"凭证文件权限过宽（{mode:03o}），组或其他用户可读。",
                    f"运行 `chmod 600 {path}` 收紧权限。",
                    severity="warning",
                )
            )
    except OSError as exc:
        section["permissions_ok"] = False
        problems.append(
            _problem(
                "credentials",
                "credentials_stat",
                str(path),
                f"无法读取凭证文件权限：{exc}",
                f"检查 {path} 的属主与权限，必要时用 `chmod 600 {path}` 修复。",
                severity="warning",
            )
        )

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        section.update(
            {"readable": False, "corrupted": True, "error": str(exc)}
        )
        problems.append(
            _problem(
                "credentials",
                "credentials_json",
                str(path),
                f"凭证文件无法解析：{exc}",
                f"修复 {path} 的 JSON 语法；若无法恢复，把文件移走后运行 `ih auth login` 重新录入凭证。",
                severity="error",
            )
        )
        return {}, {}, section

    if not isinstance(raw, dict):
        section.update(
            {
                "readable": False,
                "corrupted": True,
                "error": "credentials root must be a JSON object",
            }
        )
        problems.append(
            _problem(
                "credentials",
                "credentials_json",
                str(path),
                "凭证文件必须是 JSON 对象（provider → {key: value}）。",
                f"修复 {path} 为嵌套对象，或移走后运行 `ih auth login` 重建。",
                severity="error",
            )
        )
        return {}, {}, section

    from iterate_harness.auth.storage import _FERNET_MARKER, _decrypt_value

    entries: dict[str, dict[str, str]] = {}
    usable: dict[str, set[str]] = {}
    malformed = 0
    legacy = False
    for namespace, credentials in raw.items():
        if not isinstance(namespace, str) or not isinstance(credentials, dict):
            malformed += 1
            continue
        cleaned: dict[str, str] = {}
        usable_keys: set[str] = set()
        for key, value in credentials.items():
            if not isinstance(key, str) or not isinstance(value, str) or not value:
                malformed += 1
                continue
            cleaned[key] = value
            if not value.startswith(_FERNET_MARKER):
                legacy = True
                usable_keys.add(key)
            elif _decrypt_value(value) is not None:
                usable_keys.add(key)
            else:
                section["undecryptable"].append(
                    {"namespace": namespace, "key": key}
                )
                problems.append(
                    _problem(
                        "credentials",
                        "credential_undecryptable",
                        f"{namespace}/{key}",
                        f"凭证 {namespace}/{key} 无法解密（可能损坏或来自另一台机器/用户）。",
                        "重新保存该凭证：`ih auth login`，或 `ih provider edit <profile> --api-key <key>`。",
                        severity="warning",
                    )
                )
        if cleaned:
            entries[namespace] = cleaned
            usable[namespace] = usable_keys
    if legacy:
        section["legacy_plaintext"] = True
        problems.append(
            _problem(
                "credentials",
                "credentials_legacy_plaintext",
                str(path),
                "凭证文件仍包含旧版明文凭证；下次读取或保存时会自动迁移为 Fernet 密文。",
                "运行一次 `ih auth status` 或 `ih auth login` 触发自动迁移，并确认文件权限为 600。",
                severity="info",
            )
        )
    if malformed:
        problems.append(
            _problem(
                "credentials",
                "credentials_malformed",
                str(path),
                f"凭证文件中有 {malformed} 条非字符串/非对象条目被忽略。",
                f"检查 {path} 中的键值结构（provider → {{key: value}}），或移走后运行 `ih auth login` 重建。",
                severity="warning",
            )
        )
    section["providers"] = sorted(entries)
    section["entries"] = [
        {"namespace": ns, "keys": sorted(values)} for ns, values in sorted(entries.items())
    ]
    return entries, usable, section


def _keyring_available() -> bool:
    """Read-only probe for the optional system keyring backend."""
    try:
        from iterate_harness.auth.storage import _keyring_available

        return bool(_keyring_available())
    except Exception:  # noqa: BLE001 - optional dependency
        return False


def _keyring_lookup(namespace: str, key: str) -> str | None:
    try:
        import keyring

        value = keyring.get_password("iterate_harness", f"{namespace}:{key}")
        return str(value) if value else None
    except Exception:  # noqa: BLE001 - keyring is optional / may fail
        return None


class _CredentialLookup:
    """Resolve credential presence from env/file/keyring without writes."""

    def __init__(
        self,
        entries: dict[str, dict[str, str]],
        usable: dict[str, set[str]],
        *,
        keyring_available: bool,
        raw_settings_api_key: str,
        env_flat_var: str,
        env_flat_value: str,
    ) -> None:
        self.entries = entries
        self.usable = usable
        self.keyring_available = keyring_available
        self.raw_settings_api_key = raw_settings_api_key
        self.env_flat_var = env_flat_var
        self.env_flat_value = env_flat_value
        self._keyring_cache: dict[tuple[str, str], bool] = {}

    def _keyring_has(self, namespace: str, key: str) -> bool:
        if not self.keyring_available:
            return False
        cache_key = (namespace, key)
        if cache_key not in self._keyring_cache:
            self._keyring_cache[cache_key] = bool(_keyring_lookup(namespace, key))
        return self._keyring_cache[cache_key]

    def file_has(self, namespace: str, key: str) -> bool:
        return key in self.usable.get(namespace, set())

    def file_raw_has(self, namespace: str, key: str) -> bool:
        return key in self.entries.get(namespace, {})

    def stored(self, namespace: str, *, file_first: bool = False) -> tuple[str, str] | None:
        """Return (credential_source, detail) for a stored credential, or None."""
        keyring_has = self._keyring_has(namespace, "api_key")
        file_has = self.file_has(namespace, "api_key")
        if file_has and (file_first or not keyring_has):
            return f"file:{namespace}", f"凭证文件命名空间 {namespace}"
        if keyring_has:
            return f"keyring:{namespace}", f"系统 keyring 命名空间 {namespace}"
        if file_has:
            return f"file:{namespace}", f"凭证文件命名空间 {namespace}"
        if self.file_raw_has(namespace, "api_key"):
            return "unreadable", f"命名空间 {namespace} 的凭证存在但无法解密"
        return None


def _profile_field_error_message(exc: ValidationError) -> str:
    """Summarize Pydantic errors without echoing input values (may hold keys)."""
    parts: list[str] = []
    for error in exc.errors()[:6]:
        loc = ".".join(str(part) for part in error.get("loc", ()))
        parts.append(f"{loc or 'profile'}: {error.get('msg', 'invalid')}")
    return "; ".join(parts)


def _validate_profile(
    name: str,
    profile: ProviderProfile,
    merged_profiles: dict[str, ProviderProfile],
) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    edit_cmd = f"ih provider edit {name}"
    if not profile.provider.strip():
        problems.append(
            _problem(
                "profiles",
                "provider_missing",
                name,
                "profile 缺少 provider 字段。",
                f"运行 `{edit_cmd} --provider openai`（或对应 provider id）。",
                severity="error",
            )
        )
    if not profile.label.strip():
        problems.append(
            _problem(
                "profiles",
                "label_missing",
                name,
                "profile 缺少显示标签 label。",
                f"运行 `{edit_cmd} --label \"{name}\"` 补充标签。",
                severity="warning",
            )
        )
    api_format = profile.api_format.strip().lower()
    if api_format not in _VALID_API_FORMATS:
        problems.append(
            _problem(
                "profiles",
                "api_format_invalid",
                name,
                f"api_format {profile.api_format!r} 无效（应为 anthropic 或 openai）。",
                f"运行 `{edit_cmd} --api-format openai`（或 anthropic）。",
                severity="error",
            )
        )
    auth_source = profile.auth_source.strip() or default_auth_source_for_provider(
        profile.provider, profile.api_format
    )
    known_sources = set(AUTH_SOURCE_ENV_VARS) | {_LOCAL_AUTH_SOURCE}
    if auth_source not in known_sources:
        problems.append(
            _problem(
                "profiles",
                "auth_source_invalid",
                name,
                f"auth_source {auth_source!r} 未知（支持 local 或 *_api_key 内置认证源）。",
                f"运行 `{edit_cmd} --auth-source {default_auth_source_for_provider(profile.provider, profile.api_format)}`。",
                severity="error",
            )
        )
    elif auth_source in AUTH_SOURCE_ENV_VARS and not auth_source_uses_api_key(auth_source):
        problems.append(
            _problem(
                "profiles",
                "auth_source_invalid",
                name,
                f"auth_source {auth_source!r} 不是 API key 认证源。",
                f"运行 `{edit_cmd} --auth-source {default_auth_source_for_provider(profile.provider, profile.api_format)}`。",
                severity="error",
            )
        )
    if profile.base_url is not None and profile.base_url.strip():
        parsed = urlsplit(profile.base_url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or " " in profile.base_url.strip():
            problems.append(
                _problem(
                    "profiles",
                    "base_url_invalid",
                    name,
                    f"base_url {profile.base_url!r} 不是有效的 http(s) URL。",
                    f"运行 `{edit_cmd} --base-url https://api.example.com/v1` 修正地址。",
                    severity="error",
                )
            )
    if not profile.default_model.strip():
        problems.append(
            _problem(
                "profiles",
                "default_model_missing",
                name,
                "profile 缺少 default_model。",
                f"运行 `{edit_cmd} --model <model-id>` 设置默认模型。",
                severity="error",
            )
        )
    configured_model = display_model_setting(profile)
    resolved_model = resolve_model_setting(
        configured_model,
        profile.provider,
        default_model=profile.default_model,
    )
    if profile.allowed_models:
        allowed = set(profile.allowed_models)
        raw_model = (profile.last_model or "").strip() or profile.default_model
        if configured_model not in allowed and resolved_model not in allowed and raw_model not in allowed:
            allowed_text = ", ".join(profile.allowed_models)
            problems.append(
                _problem(
                    "profiles",
                    "model_not_allowed",
                    name,
                    f"当前模型 {configured_model!r} 不在 allowed_models（{allowed_text}）中。",
                    f"运行 `{edit_cmd} --model {profile.allowed_models[0]}`，或移除/更新该 profile 的 allowed_models。",
                    severity="warning",
                )
            )
    cw = profile.context_window_tokens
    threshold = profile.auto_compact_threshold_tokens
    if cw is not None and cw <= 0:
        problems.append(
            _problem(
                "profiles",
                "context_window_invalid",
                name,
                f"context_window_tokens={cw} 必须为正整数。",
                f"运行 `{edit_cmd} --context-window-tokens 200000`（或移除该覆盖值）。",
                severity="error",
            )
        )
    if threshold is not None and threshold <= 0:
        problems.append(
            _problem(
                "profiles",
                "auto_compact_threshold_invalid",
                name,
                f"auto_compact_threshold_tokens={threshold} 必须为正整数。",
                f"运行 `{edit_cmd} --auto-compact-threshold-tokens 160000`（或移除该覆盖值）。",
                severity="error",
            )
        )
    if cw is not None and threshold is not None and cw > 0 and threshold > 0 and threshold >= cw:
        problems.append(
            _problem(
                "profiles",
                "auto_compact_threshold_exceeds_window",
                name,
                f"自动压缩阈值 {threshold} 不小于上下文窗口 {cw}，压缩触发前就会溢出。",
                f"运行 `{edit_cmd} --auto-compact-threshold-tokens {max(1, cw * 4 // 5)}`（必须小于 {cw}）。",
                severity="error",
            )
        )
    # Duplicate credential slots are reported once per slot below; this keeps
    # the signature honest even if a caller inspects a single profile.
    del merged_profiles
    return problems


def _validate_slots(profiles: dict[str, ProviderProfile]) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    by_slot: dict[str, list[str]] = {}
    for name, profile in profiles.items():
        slot = (profile.credential_slot or "").strip()
        if slot and auth_source_uses_api_key(profile.auth_source):
            by_slot.setdefault(slot, []).append(name)
    for slot, names in sorted(by_slot.items()):
        if len(names) < 2:
            continue
        joined = "、".join(sorted(names))
        problems.append(
            _problem(
                "profiles",
                "credential_slot_collision",
                slot,
                f"多个 profile 共用 credential_slot {slot!r}（{joined}），它们会读写同一份凭证。",
                f"为每个 profile 设置不同的 credential_slot，例如 `ih provider edit {sorted(names)[0]} --credential-slot {slot}-{sorted(names)[0]}`；随后重新保存对应 API key。",
                severity="warning",
            )
        )
    return problems


def _legacy_profile(raw: dict[str, Any]) -> tuple[str, ProviderProfile]:
    """Derive the fallback profile the same way ``load_settings`` does."""
    provider_value = raw.get("provider")
    provider = provider_value if isinstance(provider_value, str) else ""
    api_format_value = raw.get("api_format")
    api_format = api_format_value if isinstance(api_format_value, str) else "anthropic"
    base_url_value = raw.get("base_url")
    base_url = base_url_value if isinstance(base_url_value, str) else None
    model_value = raw.get("model")
    model = model_value if isinstance(model_value, str) else ""
    flat = Settings(
        provider=provider,
        api_format=api_format or "anthropic",
        base_url=base_url or None,
        model=model,
    )
    return _profile_from_flat_settings(flat)


def _missing_remedy(
    profile_name: str,
    auth_source: str,
    credential_slot: str | None,
) -> tuple[str, str]:
    """Return (missing_reason, remedy) for a profile without usable auth."""
    env_var = auth_source_env_var(auth_source)
    slot = (credential_slot or "").strip()
    if slot:
        remedy = (
            f"运行 `ih provider edit {profile_name} --api-key <your-key>` 写入 profile 凭证槽 "
            f"{slot!r}"
        )
        if env_var:
            remedy += f"，或导出环境变量 `export {env_var}=<your-key>`"
        reason = (
            f"credential_slot {slot!r} 未找到凭证"
            + (f"，且环境变量 {env_var} 未设置" if env_var else "")
        )
        return reason, remedy + "。"
    if env_var:
        return (
            f"环境变量 {env_var} 未设置，且凭证文件/keyring 中没有 {auth_source_provider_name(auth_source)} 凭证",
            f"导出环境变量 `export {env_var}=<your-key>`，或运行 `ih provider edit {profile_name} --api-key <your-key>`（也可交互运行 `ih auth login`）。",
        )
    return (
        f"认证源 {auth_source!r} 未配置凭证",
        f"运行 `ih provider edit {profile_name} --auth-source <valid-source>`，或 `ih auth login` 重新配置。",
    )


def _resolve_profile_auth(
    name: str,
    profile: ProviderProfile,
    lookup: _CredentialLookup,
) -> tuple[bool, str, str, str, str, str]:
    """Mirror Settings.resolve_auth for one profile (read-only).

    Returns ``(configured, auth_state, credential_source, env_var,
    missing_reason, remedy)``.
    """
    auth_source = profile.auth_source.strip() or default_auth_source_for_provider(
        profile.provider, profile.api_format
    )
    env_var = auth_source_env_var(auth_source)
    if auth_source == _LOCAL_AUTH_SOURCE:
        return True, "configured", "local", "", "", ""

    slot = (profile.credential_slot or "").strip()
    if slot:
        scoped_ns = f"profile:{slot}"
        scoped = lookup.stored(scoped_ns, file_first=True)
        if scoped is not None and scoped[0] != "unreadable":
            return True, "configured", scoped[0], env_var, "", ""
        if scoped is not None and scoped[0] == "unreadable":
            reason, remedy = _missing_remedy(name, auth_source, slot)
            return False, "unreadable", "unreadable", env_var, scoped[1], remedy

    if env_var and os.environ.get(env_var):
        return True, "configured", f"env:{env_var}", env_var, "", ""

    if not slot and lookup.env_flat_value:
        return (
            True,
            "configured",
            f"env:{lookup.env_flat_var}",
            env_var,
            "",
            "",
        )
    if not slot and lookup.raw_settings_api_key:
        return True, "configured", "settings", env_var, "", ""

    namespace = credential_storage_provider_name(name, profile)
    stored = lookup.stored(namespace)
    if stored is not None and stored[0] != "unreadable":
        return True, "configured", stored[0], env_var, "", ""
    if stored is not None and stored[0] == "unreadable":
        reason, remedy = _missing_remedy(name, auth_source, slot)
        return False, "unreadable", "unreadable", env_var, stored[1], remedy

    if not auth_source_uses_api_key(auth_source):
        reason, remedy = _missing_remedy(name, auth_source, slot)
        return False, "missing", "missing", env_var, reason, remedy
    reason, remedy = _missing_remedy(name, auth_source, slot)
    return False, "missing", "missing", env_var, reason, remedy


def _env_overrides(merged_profiles: dict[str, ProviderProfile], active_name: str) -> list[str]:
    """Names of environment variables that actually override effective values."""
    names: list[str] = []
    for key in _ITERATE_ENV_KEYS:
        if os.environ.get(key):
            names.append(key)
    active = merged_profiles.get(active_name)
    if active is not None:
        explicit_model = (active.last_model or "").strip()
        if not explicit_model and os.environ.get("ANTHROPIC_MODEL"):
            names.append("ANTHROPIC_MODEL")
        if active.base_url is None:
            # Matches _apply_env_overrides: only the first non-empty generic
            # base URL takes effect, so report just that variable name.
            if os.environ.get("ANTHROPIC_BASE_URL"):
                names.append("ANTHROPIC_BASE_URL")
            elif os.environ.get("OPENAI_BASE_URL"):
                names.append("OPENAI_BASE_URL")
    return names


def _flat_env_api_key(effective_api_format: str) -> tuple[str, str]:
    """Mirror ``_apply_env_overrides`` key selection by effective format."""
    fmt = effective_api_format.strip().lower()
    if fmt in _OPENAI_API_FORMATS:
        order = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")
    else:
        order = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")
    for var in order:
        value = os.environ.get(var, "")
        if value:
            return var, value
    return "", ""


def _effective_active_fields(
    profile: ProviderProfile, profile_name: str
) -> dict[str, str]:
    """Compute the effective active values after env overrides (names only)."""
    provider = (os.environ.get("ITERATE_PROVIDER") or profile.provider).strip()
    api_format = (os.environ.get("ITERATE_API_FORMAT") or profile.api_format).strip()
    base_url: str
    if os.environ.get("ITERATE_BASE_URL"):
        base_url = os.environ["ITERATE_BASE_URL"].strip()
    elif profile.base_url is not None:
        base_url = profile.base_url
    else:
        base_url = (
            os.environ.get("ANTHROPIC_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or ""
        ).strip()
    configured_model = (profile.last_model or "").strip() or profile.default_model
    if os.environ.get("ITERATE_MODEL"):
        model = resolve_model_setting(
            os.environ["ITERATE_MODEL"], provider, default_model=profile.default_model
        )
    elif not (profile.last_model or "").strip() and os.environ.get("ANTHROPIC_MODEL"):
        model = resolve_model_setting(
            os.environ["ANTHROPIC_MODEL"], provider, default_model=profile.default_model
        )
    else:
        model = resolve_model_setting(
            configured_model, provider, default_model=profile.default_model
        )
    del profile_name
    return {
        "provider": provider,
        "api_format": api_format,
        "base_url": base_url,
        "model": model,
    }


def _problem_sort_key(problem: dict[str, str]) -> tuple[int, str, str]:
    return (
        _SEVERITY_ORDER.get(problem.get("severity", "warning"), 3),
        problem.get("section", ""),
        problem.get("kind", ""),
    )


def build_provider_inventory() -> dict[str, Any]:
    """Return the read-only provider & auth inventory (never creates files)."""
    config_dir = resolve_config_dir()
    settings_path = resolve_config_file_path()
    credentials_path = _credentials_path()
    raw, settings_exists, problems = _read_settings_file(settings_path)

    # --- profiles: tolerant per-entry parsing + legacy flat import ---
    defaults = default_provider_profiles()
    profiles: dict[str, ProviderProfile] = {
        name: profile.model_copy(deep=True) for name, profile in defaults.items()
    }
    origins: dict[str, str] = {name: "builtin" for name in defaults}
    raw_profiles_map: dict[str, Any] = {}
    if "profiles" in raw:
        raw_profiles = raw.get("profiles")
        if isinstance(raw_profiles, dict):
            raw_profiles_map = raw_profiles
        else:
            problems.append(
                _problem(
                    "settings",
                    "settings_profiles_invalid",
                    "profiles",
                    "settings.profiles 必须是 JSON 对象（profile 名 → 配置）。",
                    f"修复 {settings_path} 中 profiles 字段，或运行 `ih setup` 重建。",
                    severity="error",
                )
            )
    declared_active = raw.get("active_profile")
    if declared_active is not None and not isinstance(declared_active, str):
        problems.append(
            _problem(
                "settings",
                "settings_active_profile_invalid",
                "active_profile",
                "settings.active_profile 必须是字符串。",
                f"修复 {settings_path} 中 active_profile 字段为 profile 名称，或运行 `ih provider use <name>`。",
                severity="error",
            )
        )
        declared_active = None
    invalid_profiles: dict[str, str] = {}
    for name, entry in raw_profiles_map.items():
        if not isinstance(name, str) or not name.strip():
            problems.append(
                _problem(
                    "profiles",
                    "profile_name_invalid",
                    str(name),
                    "profile 名称必须是非空字符串。",
                    f"修复 {settings_path} 中的 profiles 键，或运行 `ih provider add` 重建。",
                    severity="error",
                )
            )
            continue
        if not isinstance(entry, dict):
            problems.append(
                _problem(
                    "profiles",
                    "profile_invalid",
                    name,
                    "profile 配置必须是 JSON 对象。",
                    f"运行 `ih provider edit {name}` 重新设置字段，或删除该 profile 后重新添加。",
                    severity="error",
                )
            )
            invalid_profiles[name] = "profile must be an object"
            continue
        try:
            profile = ProviderProfile.model_validate(entry)
        except ValidationError as exc:
            message = _profile_field_error_message(exc)
            problems.append(
                _problem(
                    "profiles",
                    "profile_invalid",
                    name,
                    f"profile 校验失败：{message}",
                    f"运行 `ih provider edit {name}` 修正字段，或修复 {settings_path} 中该 profile。",
                    severity="error",
                )
            )
            invalid_profiles[name] = message
            continue
        builtin = defaults.get(name)
        if builtin is not None:
            if profile.base_url is None and builtin.base_url is not None:
                profile = profile.model_copy(update={"base_url": builtin.base_url})
            if profile.signup_url is None and builtin.signup_url is not None:
                profile = profile.model_copy(update={"signup_url": builtin.signup_url})
        profiles[name] = profile
        origins[name] = "override" if builtin is not None else "custom"

    effective_raw = bool(raw)
    legacy_name: str | None = None
    if effective_raw and ("profiles" not in raw or "active_profile" not in raw):
        legacy_name, legacy_profile = _legacy_profile(raw)
        if legacy_name in profiles and legacy_name in defaults and legacy_name not in raw_profiles_map:
            # Matches the built-in catalog shape (e.g. empty settings object):
            # merge the flat model without calling it a user override.
            inherited = profiles[legacy_name]
            if (legacy_profile.last_model or "").strip():
                profiles[legacy_name] = inherited.model_copy(
                    update={"last_model": legacy_profile.last_model}
                )
            origins[legacy_name] = "builtin"
        else:
            profiles[legacy_name] = legacy_profile
            origins[legacy_name] = "legacy"
        problems.append(
            _problem(
                "settings",
                "settings_legacy_flat",
                str(settings_path),
                "设置文件使用旧版扁平字段（缺少 profiles/active_profile），已按兼容规则导入为单个 profile。",
                "运行 `ih provider use <name>` 或 `ih provider edit` 触发一次保存，把配置迁移到 profiles 结构。",
                severity="info",
            )
        )

    declared_name = (declared_active or "").strip()
    if legacy_name is not None:
        active_name = legacy_name
    elif declared_name and declared_name in profiles:
        active_name = declared_name
    elif declared_name and declared_name in invalid_profiles:
        active_name = declared_name
        problems.append(
            _problem(
                "settings",
                "active_profile_invalid",
                declared_name,
                f"active_profile {declared_name!r} 的配置无效，无法激活。",
                f"运行 `ih provider use claude-api` 切换回有效 profile，或用 `ih provider edit {declared_name}` 修正。",
                severity="error",
            )
        )
    elif declared_name and declared_name not in profiles:
        active_name = declared_name
        problems.append(
            _problem(
                "settings",
                "active_profile_missing",
                declared_name,
                f"active_profile {declared_name!r} 不存在于已配置/内置 profile 中。",
                "运行 `ih provider use <profile>` 激活已有 profile，或 `ih provider list` 查看可用名称。",
                severity="error",
            )
        )
    else:
        active_name = "claude-api" if "claude-api" in profiles else next(iter(profiles), "claude-api")
        if declared_active is None and effective_raw:
            problems.append(
                _problem(
                    "settings",
                    "active_profile_missing",
                    active_name,
                    "设置文件缺少 active_profile，已回退到 claude-api。",
                    "运行 `ih provider use <profile>` 写入明确的 active_profile。",
                    severity="warning",
                )
            )

    # --- credentials.json (read-only) ---
    entries, usable, credentials_section = _read_credentials_file(
        credentials_path, problems
    )
    keyring_available = _keyring_available()
    credentials_section["keyring_available"] = keyring_available

    # --- effective flat key / env overrides ---
    active_profile_obj = profiles.get(active_name)
    active_api_format = (
        os.environ.get("ITERATE_API_FORMAT")
        or (active_profile_obj.api_format if active_profile_obj is not None else "anthropic")
    )
    flat_env_var, flat_env_value = _flat_env_api_key(active_api_format)
    raw_settings_api_key = ""
    raw_api_key = raw.get("api_key")
    if isinstance(raw_api_key, str) and raw_api_key.strip():
        raw_settings_api_key = raw_api_key.strip()
    lookup = _CredentialLookup(
        entries,
        usable,
        keyring_available=keyring_available,
        raw_settings_api_key=raw_settings_api_key,
        env_flat_var=flat_env_var,
        env_flat_value=flat_env_value,
    )

    # --- per-profile validation + auth rows ---
    for name, profile in profiles.items():
        problems.extend(_validate_profile(name, profile, profiles))
    problems.extend(_validate_slots(profiles))

    active_auth = _resolve_profile_auth(
        active_name,
        active_profile_obj
        or ProviderProfile(
            label=active_name,
            provider="",
            api_format="anthropic",
            auth_source="anthropic_api_key",
            default_model="",
        ),
        lookup,
    )
    active_configured, active_state, active_source, active_env_var, active_reason, active_remedy = (
        active_auth
    )
    if active_name not in profiles:
        active_configured, active_state = False, "invalid"
        active_source = "missing"
        active_remedy = (
            "运行 `ih provider use <profile>` 激活已有 profile，或用 `ih provider add` 创建该 profile。"
        )
    elif not active_configured and active_state != "invalid":
        problems.append(
            _problem(
                "auth",
                "active_credential_missing",
                active_name,
                f"活动 profile {active_name!r} 未配置可用凭证：{active_reason}",
                active_remedy,
                severity="warning",
            )
        )

    env_overrides = _env_overrides(profiles, active_name)
    active_effective = (
        _effective_active_fields(active_profile_obj, active_name)
        if active_profile_obj is not None
        else {
            "provider": "",
            "api_format": "",
            "base_url": "",
            "model": "",
        }
    )

    profile_rows: list[dict[str, Any]] = []
    for name, profile in profiles.items():
        configured, state, source, env_var, reason, remedy = _resolve_profile_auth(
            name, profile, lookup
        )
        configured_model = display_model_setting(profile)
        resolved_model = resolve_model_setting(
            configured_model, profile.provider, default_model=profile.default_model
        )
        namespace = credential_storage_provider_name(name, profile)
        issues = sorted(
            {
                p["kind"]
                for p in problems
                if p["section"] == "profiles" and p["target"] == name
            }
        )
        profile_rows.append(
            {
                "name": name,
                "label": display_label_for_profile(name, profile),
                "origin": origins.get(name, "custom"),
                "active": name == active_name,
                "valid": not issues,
                "issues": issues,
                "provider": profile.provider,
                "api_format": profile.api_format,
                "auth_source": profile.auth_source,
                "base_url": profile.base_url or "",
                "model": resolved_model,
                "configured_model": configured_model,
                "default_model": profile.default_model,
                "last_model": profile.last_model or "",
                "credential_slot": profile.credential_slot or "",
                "credential_namespace": namespace,
                "env_var": env_var,
                "allowed_models": list(profile.allowed_models),
                "context_window_tokens": profile.context_window_tokens,
                "auto_compact_threshold_tokens": profile.auto_compact_threshold_tokens,
                "signup_url": profile.signup_url or "",
                "configured": configured,
                "auth_state": state,
                "credential_source": source,
                "missing_reason": reason,
                "remedy": remedy,
            }
        )

    # Ensure the active profile is represented even when its config is invalid,
    # so the UI/CLI never shows an active name that has no row at all.
    if active_name not in profiles:
        detail = invalid_profiles.get(active_name, "profile not found")
        profile_rows.append(
            {
                "name": active_name,
                "label": active_name,
                "origin": "invalid",
                "active": True,
                "valid": False,
                "issues": ["profile_invalid" if active_name in invalid_profiles else "profile_missing"],
                "provider": "",
                "api_format": "",
                "auth_source": "",
                "base_url": "",
                "model": "",
                "configured_model": "",
                "default_model": "",
                "last_model": "",
                "credential_slot": "",
                "credential_namespace": "",
                "env_var": "",
                "allowed_models": [],
                "context_window_tokens": None,
                "auto_compact_threshold_tokens": None,
                "signup_url": "",
                "configured": False,
                "auth_state": "invalid",
                "credential_source": "missing",
                "missing_reason": detail,
                "remedy": active_remedy,
            }
        )
        if active_name not in invalid_profiles:
            problems.append(
                _problem(
                    "profiles",
                    "profile_missing",
                    active_name,
                    f"活动 profile {active_name!r} 不存在。",
                    active_remedy,
                    severity="error",
                )
            )

    # --- auth source rows ---
    auth_source_rows: list[dict[str, Any]] = []
    active_auth_source = active_profile_obj.auth_source if active_profile_obj else ""
    for source in AUTH_SOURCE_ENV_VARS:
        env_var = auth_source_env_var(source)
        namespace = auth_source_provider_name(source)
        configured = False
        credential_source = "missing"
        if os.environ.get(env_var):
            configured = True
            credential_source = f"env:{env_var}"
        else:
            stored = lookup.stored(namespace)
            if stored is not None and stored[0] != "unreadable":
                configured = True
                credential_source = stored[0]
            elif source == "anthropic_api_key" and raw_settings_api_key:
                configured = True
                credential_source = "settings"
        auth_source_rows.append(
            {
                "auth_source": source,
                "provider": namespace,
                "env_var": env_var,
                "configured": configured,
                "source": credential_source,
                "state": "configured" if configured else "missing",
                "active": source == active_auth_source,
            }
        )

    problems.sort(key=_problem_sort_key)
    error_count = sum(1 for p in problems if p.get("severity") == "error")
    warning_count = sum(1 for p in problems if p.get("severity") == "warning")
    configured_count = sum(1 for row in profile_rows if row["configured"])
    summary = {
        "profile_count": len(profile_rows),
        "custom_count": sum(1 for row in profile_rows if row["origin"] == "custom"),
        "override_count": sum(1 for row in profile_rows if row["origin"] == "override"),
        "configured_count": configured_count,
        "missing_count": len(profile_rows) - configured_count,
        "problem_count": len(problems),
        "error_count": error_count,
        "warning_count": warning_count,
        "severity": "error" if error_count else ("warning" if warning_count else "ok"),
        "active_profile": active_name,
        "active_configured": active_configured,
        "active_state": active_state,
        "active_source": active_source,
        "credentials_corrupted": bool(credentials_section.get("corrupted")),
        "env_override_count": len(env_overrides),
    }

    active_block = {
        "name": active_name,
        "label": (
            display_label_for_profile(active_name, active_profile_obj)
            if active_profile_obj is not None
            else active_name
        ),
        "valid": active_name in profiles and active_state != "invalid",
        "provider": active_effective["provider"],
        "api_format": active_effective["api_format"],
        "base_url": active_effective["base_url"],
        "model": active_effective["model"],
        "auth_source": active_profile_obj.auth_source if active_profile_obj else "",
        "configured": active_configured,
        "auth_state": active_state,
        "credential_source": active_source,
        "env_var": active_env_var,
        "missing_reason": active_reason,
        "remedy": active_remedy,
        "env_overrides": env_overrides,
    }

    return {
        "generated_at": datetime.datetime.now(UTC).isoformat(),
        "config_dir": str(config_dir),
        "settings_path": str(settings_path),
        "settings_exists": settings_exists,
        "credentials_path": str(credentials_path),
        "credentials_exists": bool(credentials_section.get("exists")),
        "env_overrides": env_overrides,
        "active": active_block,
        "profiles": profile_rows,
        "auth_sources": auth_source_rows,
        "credentials": credentials_section,
        "problems": problems,
        "summary": summary,
    }


def _severity_label(severity: str) -> str:
    return {"error": "错误", "warning": "警告", "info": "提示"}.get(severity, severity)


def render_provider_inventory(inventory: dict[str, Any]) -> str:
    """Render the inventory as copyable terminal text (never prints secrets)."""
    active = inventory.get("active") or {}
    summary = inventory.get("summary") or {}
    credentials = inventory.get("credentials") or {}

    lines = ["Provider 与认证工作台（配置 / 凭证 / 校验）"]
    lines.append(f"配置目录: {inventory.get('config_dir', '')}")
    lines.append(
        f"设置文件: {inventory.get('settings_path', '')}"
        f"（{'存在' if inventory.get('settings_exists') else '不存在，使用内置默认值'}）"
    )
    lines.append(
        f"凭证文件: {inventory.get('credentials_path', '')}"
        f"（{'存在' if credentials.get('exists') else '不存在'}）"
    )
    lines.append(
        f"当前 profile: {active.get('name', '')} — {active.get('label', '')}"
    )
    lines.append(
        f"  模型: {active.get('model', '') or '—'} · provider: "
        f"{active.get('provider', '') or '—'} · api_format: "
        f"{active.get('api_format', '') or '—'}"
    )
    lines.append(
        f"  base_url: {active.get('base_url', '') or '（provider 默认）'} · "
        f"auth_source: {active.get('auth_source', '') or '—'}"
    )
    if active.get("configured"):
        lines.append(
            f"  认证: configured（来源 {active.get('credential_source', '')}）"
        )
    else:
        lines.append(f"  认证: {active.get('auth_state', 'missing')}")
        if active.get("missing_reason"):
            lines.append(f"    原因: {active.get('missing_reason')}")
        if active.get("remedy"):
            lines.append(f"    修复: {active.get('remedy')}")
    if active.get("env_overrides"):
        lines.append("  环境变量覆盖: " + "、".join(active["env_overrides"]))

    lines.append("")
    lines.append(f"Profiles（{len(inventory.get('profiles') or [])}）：")
    for row in inventory.get("profiles") or []:
        marker = "*" if row.get("active") else "-"
        state = "ready" if row.get("configured") else row.get("auth_state", "missing")
        origin = row.get("origin", "custom")
        slot = row.get("credential_slot")
        slot_text = f" · slot={slot}" if slot else ""
        lines.append(
            f" {marker} {row.get('name')}: {row.get('label')} [{origin}] "
            f"auth={state} source={row.get('credential_source', 'missing')}{slot_text}"
        )
        lines.append(
            f"    provider={row.get('provider') or '—'} api_format={row.get('api_format') or '—'} "
            f"model={row.get('model') or '—'} base_url={row.get('base_url') or '(default)'}"
        )
        if row.get("missing_reason"):
            lines.append(f"    原因: {row.get('missing_reason')}")
        if not row.get("configured") and row.get("remedy"):
            lines.append(f"    修复: {row.get('remedy')}")
        if row.get("issues"):
            lines.append("    问题: " + "、".join(row["issues"]))

    lines.append("")
    lines.append("认证源：")
    for row in inventory.get("auth_sources") or []:
        marker = "*" if row.get("active") else " "
        state = "configured" if row.get("configured") else "missing"
        lines.append(
            f" {marker} {row.get('auth_source')} ({row.get('env_var')}) : "
            f"{state} · source={row.get('source')}"
        )

    lines.append("")
    lines.append("凭证存储：")
    lines.append(
        f"  文件权限: {credentials.get('file_mode') or '—'} "
        f"({'正常' if credentials.get('permissions_ok') else '过宽'}) · "
        f"keyring: {'可用' if credentials.get('keyring_available') else '不可用'}"
    )
    providers = credentials.get("providers") or []
    lines.append(
        "  已存命名空间: " + ("、".join(providers) if providers else "（无）")
    )
    if credentials.get("legacy_plaintext"):
        lines.append("  注意: 含旧版明文凭证（仅提示，下次访问自动迁移）")
    if credentials.get("undecryptable"):
        lines.append(
            "  无法解密: "
            + "、".join(
                f"{item.get('namespace')}/{item.get('key')}"
                for item in credentials["undecryptable"]
            )
        )

    problems = inventory.get("problems") or []
    lines.append("")
    if problems:
        lines.append(f"需要处理的问题（{len(problems)}）：")
        for problem in problems:
            lines.append(
                f"- [{_severity_label(problem.get('severity', 'warning'))}] "
                f"{problem.get('section', '?')}/{problem.get('kind', '?')}"
                + (f" ({problem.get('target')})" if problem.get("target") else "")
                + f": {problem.get('detail', '')}"
            )
            if problem.get("remedy"):
                lines.append(f"  修复: {problem['remedy']}")
    else:
        lines.append("没有发现问题。")
    lines.append(
        f"摘要: severity={summary.get('severity')} profiles={summary.get('profile_count', 0)} "
        f"configured={summary.get('configured_count', 0)} "
        f"problems={summary.get('problem_count', 0)} "
        f"(errors={summary.get('error_count', 0)}, warnings={summary.get('warning_count', 0)})"
    )
    return "\n".join(lines)


def provider_to_markdown(inventory: dict[str, Any]) -> str:
    """Render the inventory as a portable Markdown document."""
    active = inventory.get("active") or {}
    summary = inventory.get("summary") or {}
    credentials = inventory.get("credentials") or {}
    lines = [
        "# Provider 与认证 / Provider & Auth",
        "",
        f"- 配置目录：`{inventory.get('config_dir', '')}`",
        f"- 设置文件：`{inventory.get('settings_path', '')}`",
        f"- 凭证文件：`{inventory.get('credentials_path', '')}`",
        f"- 当前 profile：`{active.get('name', '')}` — {active.get('label', '')}",
        f"- 当前模型：`{active.get('model', '')}` · provider `{active.get('provider', '')}` · "
        f"api_format `{active.get('api_format', '')}`",
        f"- 当前 base_url：`{active.get('base_url', '') or '（provider 默认）'}`",
        f"- 当前认证：{'已配置' if active.get('configured') else '未配置'} · "
        f"来源 `{active.get('credential_source', 'missing')}`",
    ]
    if active.get("env_overrides"):
        lines.append(
            "- 环境变量覆盖：`" + "`, `".join(active["env_overrides"]) + "`"
        )
    lines.extend(
        [
            "",
            "## Profiles",
            "",
            "| Profile | 来源 | 当前 | Provider | 格式 | 认证源 | 模型 | 状态 | 凭证来源 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in inventory.get("profiles") or []:
        lines.append(
            f"| `{_cell(row.get('name'))}` | {_cell(row.get('origin'))} | "
            f"{'是' if row.get('active') else ''} | {_cell(row.get('provider'))} | "
            f"{_cell(row.get('api_format'))} | {_cell(row.get('auth_source'))} | "
            f"`{_cell(row.get('model'))}` | "
            f"{'configured' if row.get('configured') else _cell(row.get('auth_state'))} | "
            f"`{_cell(row.get('credential_source'))}` |"
        )
    lines.extend(
        [
            "",
            "## 认证源",
            "",
            "| Auth source | 环境变量 | 状态 | 来源 | 当前 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for row in inventory.get("auth_sources") or []:
        lines.append(
            f"| `{_cell(row.get('auth_source'))}` | `{_cell(row.get('env_var'))}` | "
            f"{'configured' if row.get('configured') else 'missing'} | "
            f"`{_cell(row.get('source'))}` | {'是' if row.get('active') else ''} |"
        )
    lines.extend(
        [
            "",
            "## 凭证存储",
            "",
            f"- 存在：{'是' if credentials.get('exists') else '否'}",
            f"- 权限：`{credentials.get('file_mode') or '—'}`（"
            f"{'正常' if credentials.get('permissions_ok') else '过宽'}）",
            f"- Keyring：{'可用' if credentials.get('keyring_available') else '不可用'}",
            "- 命名空间：" + (", ".join(f"`{p}`" for p in credentials.get("providers") or []) or "（无）"),
            f"- 旧版明文：{'是' if credentials.get('legacy_plaintext') else '否'}",
        ]
    )
    problems = inventory.get("problems") or []
    lines.extend(["", "## 问题", ""])
    if not problems:
        lines.append("没有发现问题。")
    else:
        for problem in problems:
            lines.append(
                f"- [{_cell(problem.get('severity'))}] "
                f"`{_cell(problem.get('section'))}/{_cell(problem.get('kind'))}` "
                f"({_cell(problem.get('target'))}): {_cell(problem.get('detail'))}"
            )
            if problem.get("remedy"):
                lines.append(f"  - 修复：{_cell(problem.get('remedy'))}")
    lines.extend(
        [
            "",
            "## 摘要",
            "",
            f"- severity: `{summary.get('severity')}`",
            f"- profiles: {summary.get('profile_count', 0)} · "
            f"configured: {summary.get('configured_count', 0)} · "
            f"missing: {summary.get('missing_count', 0)}",
            f"- problems: {summary.get('problem_count', 0)} "
            f"(errors: {summary.get('error_count', 0)}, "
            f"warnings: {summary.get('warning_count', 0)})",
        ]
    )
    return "\n".join(lines) + "\n"
