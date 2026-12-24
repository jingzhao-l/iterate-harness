"""Settings model and loading logic for IterateHarness.

Settings are resolved with the following precedence (highest first):
1. CLI arguments
2. Environment variables (ANTHROPIC_API_KEY, ITERATE_MODEL, etc.)
3. Config file (~/.iterate-harness/settings.json)
4. Defaults
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, PrivateAttr, ValidationError

from iterate_harness.hooks.schemas import HookDefinition
from iterate_harness.iterate.settings import IterateSettings
from iterate_harness.mcp.types import McpServerConfig
from iterate_harness.permissions.modes import PermissionMode
from iterate_harness.utils.file_lock import exclusive_file_lock
from iterate_harness.utils.fs import atomic_write_text

log = logging.getLogger(__name__)


# ANSI escape sequence pattern
_ANSI_ESCAPE_PATTERN = re.compile(r"\x1b\[[0-9;]*m")


def strip_ansi_escape_sequences(text: str) -> str:
    """Remove ANSI escape sequences from text.

    This is used to clean environment variables that may contain terminal
    formatting codes (e.g., '[1m' for bold) which can corrupt API requests.
    """
    if not text:
        return text
    return _ANSI_ESCAPE_PATTERN.sub("", text)


class PathRuleConfig(BaseModel):
    """A glob-pattern path permission rule."""

    pattern: str
    allow: bool = True


# OrcaRouter referral link — registrations through this link are attributed
# to the project (the OSS revenue-share program).
ORCAROUTER_SIGNUP_URL = "https://www.orcarouter.ai/ref/ref_5eca75a9c809c95ab152"


class PermissionSettings(BaseModel):
    """Permission knobs (mode, tool lists, path rules, command lists)."""

    mode: PermissionMode = PermissionMode.DEFAULT
    allowed_tools: list[str] = Field(default_factory=list)
    denied_tools: list[str] = Field(default_factory=list)
    path_rules: list[PathRuleConfig] = Field(default_factory=list)
    denied_commands: list[str] = Field(default_factory=list)
    # Exact-match (after trim) command allowlist evaluated AFTER
    # denied_commands (a deny pattern is a hard boundary and always wins);
    # only bash-like tools carry a command payload.
    allowed_commands: list[str] = Field(default_factory=list)


class MemorySettings(BaseModel):
    """Memory system configuration."""

    enabled: bool = True
    max_files: int = 5
    max_entrypoint_lines: int = 200
    context_window_tokens: int | None = None
    auto_compact_threshold_tokens: int | None = None


class SandboxNetworkSettings(BaseModel):
    """OS-level network restrictions passed to sandbox-runtime."""

    allowed_domains: list[str] = Field(default_factory=list)
    denied_domains: list[str] = Field(default_factory=list)


class SandboxFilesystemSettings(BaseModel):
    """OS-level filesystem restrictions passed to sandbox-runtime."""

    allow_read: list[str] = Field(default_factory=list)
    deny_read: list[str] = Field(default_factory=list)
    allow_write: list[str] = Field(default_factory=lambda: ["."])
    deny_write: list[str] = Field(default_factory=list)


class DockerSandboxSettings(BaseModel):
    """Docker-specific sandbox configuration."""

    image: str = "iterate_harness-sandbox:latest"
    auto_build_image: bool = True
    cpu_limit: float = 0.0
    memory_limit: str = ""
    extra_mounts: list[str] = Field(default_factory=list)
    extra_env: dict[str, str] = Field(default_factory=dict)


class SandboxSettings(BaseModel):
    """Sandbox-runtime integration settings."""

    enabled: bool = False
    backend: str = "srt"
    fail_if_unavailable: bool = False
    enabled_platforms: list[str] = Field(default_factory=list)
    network: SandboxNetworkSettings = Field(default_factory=SandboxNetworkSettings)
    filesystem: SandboxFilesystemSettings = Field(default_factory=SandboxFilesystemSettings)
    docker: DockerSandboxSettings = Field(default_factory=DockerSandboxSettings)


class ProviderProfile(BaseModel):
    """Named provider workflow configuration."""

    label: str
    provider: str
    api_format: str
    auth_source: str
    default_model: str
    base_url: str | None = None
    last_model: str | None = None
    credential_slot: str | None = None
    signup_url: str | None = None
    allowed_models: list[str] = Field(default_factory=list)
    context_window_tokens: int | None = None
    auto_compact_threshold_tokens: int | None = None

    @property
    def resolved_model(self) -> str:
        """Return the active model for this profile."""
        return resolve_model_setting(
            (self.last_model or "").strip() or self.default_model,
            self.provider,
            default_model=self.default_model,
        )


@dataclass(frozen=True)
class ResolvedAuth:
    """Normalized auth material used to construct API clients."""

    provider: str
    auth_kind: str
    value: str
    source: str
    state: str = "configured"


CLAUDE_MODEL_ALIAS_OPTIONS: tuple[tuple[str, str, str], ...] = (
    ("default", "Default", "Recommended model for this profile"),
    ("best", "Best", "Most capable available model"),
    ("sonnet", "Sonnet", "Latest Sonnet for everyday coding"),
    ("opus", "Opus", "Latest Opus for complex reasoning"),
    ("haiku", "Haiku", "Fastest Claude model"),
    ("sonnet[1m]", "Sonnet (1M context)", "Latest Sonnet with 1M context"),
    ("opus[1m]", "Opus (1M context)", "Latest Opus with 1M context"),
    ("opusplan", "Opus Plan Mode", "Use Opus in plan mode and Sonnet otherwise"),
)

_CLAUDE_ALIAS_TARGETS: dict[str, str] = {
    "sonnet": "claude-sonnet-4-6",
    "opus": "claude-opus-4-6",
    "haiku": "claude-haiku-4-5",
    "sonnet[1m]": "claude-sonnet-4-6[1m]",
    "opus[1m]": "claude-opus-4-6[1m]",
}


def normalize_anthropic_model_name(model: str) -> str:
    """Normalize an Anthropic model name the same way Hermes does.

    - Strips the ``anthropic/`` prefix when present.
    - Converts dotted Claude version separators to Anthropic's hyphenated form.
    """
    normalized = model.strip()
    lower = normalized.lower()
    if lower.startswith("anthropic/"):
        normalized = normalized[len("anthropic/"):]
        lower = normalized.lower()
    if lower.startswith("claude-"):
        return normalized.replace(".", "-")
    return normalized


def default_provider_profiles() -> dict[str, ProviderProfile]:
    """Return the built-in provider workflow catalog.

    Iterate-exclusive: only direct API-key workflows. Subscription/OAuth
    flows are intentionally not supported.
    """
    return {
        "claude-api": ProviderProfile(
            label="Anthropic (Claude API)",
            provider="anthropic",
            api_format="anthropic",
            auth_source="anthropic_api_key",
            default_model="claude-sonnet-4-6",
        ),
        "openai-compatible": ProviderProfile(
            label="OpenAI / compatible",
            provider="openai",
            api_format="openai",
            auth_source="openai_api_key",
            default_model="gpt-5.4",
        ),
        "deepseek": ProviderProfile(
            label="DeepSeek",
            provider="deepseek",
            api_format="openai",
            auth_source="deepseek_api_key",
            default_model="deepseek-chat",
            base_url="https://api.deepseek.com/v1",
        ),
        "moonshot": ProviderProfile(
            label="Moonshot (Kimi)",
            provider="moonshot",
            api_format="openai",
            auth_source="moonshot_api_key",
            default_model="kimi-k2.5",
            base_url="https://api.moonshot.cn/v1",
        ),
        "gemini": ProviderProfile(
            label="Google Gemini",
            provider="gemini",
            api_format="openai",
            auth_source="gemini_api_key",
            default_model="gemini-2.5-flash",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        ),
        "minimax": ProviderProfile(
            label="MiniMax",
            provider="minimax",
            api_format="openai",
            auth_source="minimax_api_key",
            default_model="MiniMax-M2.7",
            base_url="https://api.minimax.io/v1",
        ),
        "zhipu": ProviderProfile(
            label="Zhipu AI (GLM)",
            provider="zhipu",
            api_format="openai",
            auth_source="zhipu_api_key",
            default_model="glm-4.6",
            base_url="https://open.bigmodel.cn/api/paas/v4",
        ),
        "siliconflow": ProviderProfile(
            label="SiliconFlow",
            provider="siliconflow",
            api_format="openai",
            auth_source="siliconflow_api_key",
            default_model="deepseek-ai/DeepSeek-V4-Flash",
            base_url="https://api.siliconflow.cn/v1",
        ),
        "orcarouter": ProviderProfile(
            label="OrcaRouter",
            provider="orcarouter",
            api_format="openai",
            auth_source="orcarouter_api_key",
            default_model="orcarouter/auto",
            base_url="https://api.orcarouter.ai/v1",
            signup_url=ORCAROUTER_SIGNUP_URL,
        ),
        "nvidia": ProviderProfile(
            label="NVIDIA NIM",
            provider="nvidia",
            api_format="openai",
            auth_source="nvidia_api_key",
            default_model="openai/gpt-oss-120b",
            base_url="https://integrate.api.nvidia.com/v1",
        ),
        "qwen": ProviderProfile(
            label="Qwen (DashScope)",
            provider="dashscope",
            api_format="openai",
            auth_source="dashscope_api_key",
            default_model="qwen-plus",
            base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        ),
        "openai": ProviderProfile(
            label="OpenAI (official)",
            provider="openai",
            api_format="openai",
            auth_source="openai_api_key",
            default_model="gpt-5.4",
            base_url="https://api.openai.com/v1",
        ),
        "ollama": ProviderProfile(
            label="Ollama (local)",
            provider="ollama",
            api_format="openai",
            auth_source="local",
            base_url="http://localhost:11434/v1",
            default_model="llama3.2",
        ),
    }


def builtin_provider_profile_names() -> set[str]:
    """Return the names of built-in provider profiles."""
    return set(default_provider_profiles())


def display_label_for_profile(profile_name: str, profile: ProviderProfile) -> str:
    """Return the user-facing label for a profile.

    Built-in profiles always use the current built-in catalog label so old
    persisted settings don't keep stale wording in menus.
    """
    builtin = default_provider_profiles().get(profile_name)
    if builtin is not None:
        return builtin.label
    return profile.label


def is_claude_family_provider(provider: str) -> bool:
    """Return True when the provider is a Claude/Anthropic workflow."""
    return provider == "anthropic"


def display_model_setting(profile: ProviderProfile) -> str:
    """Return the user-facing model setting for a profile."""
    configured = (profile.last_model or "").strip()
    if not configured and is_claude_family_provider(profile.provider):
        return "default"
    return configured or profile.default_model


def resolve_model_setting(
    model_setting: str,
    provider: str,
    *,
    default_model: str | None = None,
    permission_mode: str | None = None,
) -> str:
    """Resolve a user-facing model setting into the concrete runtime model ID."""
    configured = model_setting.strip()
    normalized = configured.lower()

    if not configured or normalized == "default":
        fallback = (default_model or "").strip()
        if fallback and fallback.lower() != "default":
            return resolve_model_setting(
                fallback,
                provider,
                default_model=None,
                permission_mode=permission_mode,
            )
        if is_claude_family_provider(provider):
            return _CLAUDE_ALIAS_TARGETS["sonnet"]
        return "gpt-5.4"

    if is_claude_family_provider(provider):
        if normalized == "best":
            return _CLAUDE_ALIAS_TARGETS["opus"]
        if normalized == "opusplan":
            if permission_mode == PermissionMode.PLAN.value:
                return _CLAUDE_ALIAS_TARGETS["opus"]
            return _CLAUDE_ALIAS_TARGETS["sonnet"]
        if normalized in _CLAUDE_ALIAS_TARGETS:
            return _CLAUDE_ALIAS_TARGETS[normalized]
        return normalize_anthropic_model_name(configured)

    if provider == "openai" and normalized in {"default", "best"}:
        return "gpt-5.4"

    return configured


#: Environment variable each API-key auth source reads, in resolution order
#: after a profile-scoped credential slot. Shared by ``resolve_auth``, the auth
#: manager, ``ih doctor`` and the provider workbench so adding a provider can
#: never leave one surface reporting "missing" while another accepts the key.
AUTH_SOURCE_ENV_VARS: dict[str, str] = {
    "anthropic_api_key": "ANTHROPIC_API_KEY",
    "openai_api_key": "OPENAI_API_KEY",
    "gemini_api_key": "GEMINI_API_KEY",
    "deepseek_api_key": "DEEPSEEK_API_KEY",
    "dashscope_api_key": "DASHSCOPE_API_KEY",
    "moonshot_api_key": "MOONSHOT_API_KEY",
    "minimax_api_key": "MINIMAX_API_KEY",
    "zhipu_api_key": "ZHIPUAI_API_KEY",
    "siliconflow_api_key": "SILICONFLOW_API_KEY",
    "nvidia_api_key": "NVIDIA_API_KEY",
    "orcarouter_api_key": "ORCA_KEY",
}


def auth_source_env_var(auth_source: str) -> str:
    """Return the environment variable read for *auth_source* ("" if none)."""
    return AUTH_SOURCE_ENV_VARS.get(auth_source, "")


def auth_source_provider_name(auth_source: str) -> str:
    """Map an auth source to the storage/runtime provider name."""
    mapping = {
        "anthropic_api_key": "anthropic",
        "openai_api_key": "openai",
        "deepseek_api_key": "deepseek",
        "dashscope_api_key": "dashscope",
        "moonshot_api_key": "moonshot",
        "gemini_api_key": "gemini",
        "minimax_api_key": "minimax",
        "zhipu_api_key": "zhipu",
        "siliconflow_api_key": "siliconflow",
        "nvidia_api_key": "nvidia",
        "orcarouter_api_key": "orcarouter",
        "local": "local",
    }
    return mapping.get(auth_source, auth_source)


def auth_source_uses_api_key(auth_source: str) -> bool:
    """Return True when the auth source is backed by a user-supplied API key."""
    return auth_source.endswith("_api_key")


def credential_storage_provider_name(profile_name: str, profile: ProviderProfile) -> str:
    """Return the storage namespace used for this profile's credential.

    Built-in API-key flows continue to use provider-level storage by default.
    Custom compatible profiles can set ``credential_slot`` to bind their own key.
    """
    del profile_name
    if auth_source_uses_api_key(profile.auth_source) and profile.credential_slot:
        return f"profile:{profile.credential_slot}"
    return auth_source_provider_name(profile.auth_source)


def default_auth_source_for_provider(provider: str, api_format: str | None = None) -> str:
    """Infer the default auth source for a provider/backend."""
    if provider == "dashscope":
        return "dashscope_api_key"
    if provider == "moonshot":
        return "moonshot_api_key"
    if provider == "gemini":
        return "gemini_api_key"
    if provider == "minimax":
        return "minimax_api_key"
    if provider == "deepseek":
        return "deepseek_api_key"
    if provider == "zhipu":
        return "zhipu_api_key"
    if provider == "siliconflow":
        return "siliconflow_api_key"
    if provider == "nvidia":
        return "nvidia_api_key"
    if provider == "orcarouter":
        return "orcarouter_api_key"
    if provider in {"local", "ollama"}:
        return "local"
    if provider == "openai" or api_format == "openai":
        return "openai_api_key"
    return "anthropic_api_key"


def _slugify_profile_name(value: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in value).strip("-")
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned or "custom"


def _infer_profile_name_from_flat_settings(settings: "Settings") -> str:
    provider = (settings.provider or "").strip()
    if provider == "openai" and not settings.base_url:
        return "openai-compatible"
    if provider == "anthropic" and not settings.base_url:
        return "claude-api"
    if settings.base_url:
        return _slugify_profile_name(Path(settings.base_url).name or settings.base_url)
    if provider:
        return _slugify_profile_name(provider)
    return "claude-api"


def _profile_from_flat_settings(settings: "Settings") -> tuple[str, ProviderProfile]:
    defaults = default_provider_profiles()
    name = _infer_profile_name_from_flat_settings(settings)
    existing = defaults.get(name)
    if existing is not None and (
        existing.provider == settings.provider or not settings.provider
    ) and (
        existing.api_format == settings.api_format
    ) and (
        existing.base_url == settings.base_url
    ):
        profile = existing.model_copy(
            update={
                "last_model": settings.model or existing.resolved_model,
            }
        )
        return name, profile

    provider = settings.provider or ("openai" if settings.api_format == "openai" else "anthropic")
    profile = ProviderProfile(
        label=f"Imported {provider}",
        provider=provider,
        api_format=settings.api_format,
        auth_source=default_auth_source_for_provider(provider, settings.api_format),
        default_model=settings.model or defaults.get("claude-api", ProviderProfile(
            label="Claude API",
            provider="anthropic",
            api_format="anthropic",
            auth_source="anthropic_api_key",
            default_model="sonnet",
        )).default_model,
        last_model=settings.model or None,
        base_url=settings.base_url,
    )
    return name, profile


class VisionModelConfig(BaseModel):
    """Configuration for the vision model used by the image_to_text tool.

    When the active model does not support multimodal input, the agent loop
    automatically falls back to this vision model to describe images.
    """

    model: str = ""
    api_key: str = ""
    base_url: str = ""

    @classmethod
    def from_env(cls) -> "VisionModelConfig":
        """Load vision model config from environment variables."""
        return cls(
            model=os.environ.get("ITERATE_VISION_MODEL", "").strip(),
            api_key=os.environ.get("ITERATE_VISION_API_KEY", "").strip(),
            base_url=os.environ.get("ITERATE_VISION_BASE_URL", "").strip(),
        )

    @property
    def is_configured(self) -> bool:
        """Return True when both model and api_key are set."""
        return bool(self.model and self.api_key)


class Settings(BaseModel):
    """Main settings model for IterateHarness."""

    # API configuration
    api_key: str = ""
    model: str = "claude-sonnet-4-6"
    max_tokens: int = 16384
    base_url: str | None = None
    timeout: float = 30.0
    context_window_tokens: int | None = None
    auto_compact_threshold_tokens: int | None = None
    api_format: str = "anthropic"  # "anthropic" or "openai"
    provider: str = ""
    active_profile: str = "claude-api"
    profiles: dict[str, ProviderProfile] = Field(default_factory=default_provider_profiles)
    max_turns: int = 200

    # Behavior
    system_prompt: str | None = None
    permission: PermissionSettings = Field(default_factory=PermissionSettings)
    hooks: dict[str, list[HookDefinition]] = Field(default_factory=dict)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    sandbox: SandboxSettings = Field(default_factory=SandboxSettings)
    enabled_plugins: dict[str, bool] = Field(default_factory=dict)
    allow_project_plugins: bool = False
    mcp_servers: dict[str, McpServerConfig] = Field(default_factory=dict)
    iterate: IterateSettings = Field(default_factory=IterateSettings)

    # UI
    theme: str = "default"
    output_style: str = "default"
    vim_mode: bool = False
    voice_mode: bool = False
    fast_mode: bool = False
    effort: str = "medium"
    passes: int = 1
    verbose: bool = False

    # Vision model (image-to-text fallback)
    vision: VisionModelConfig = Field(default_factory=VisionModelConfig)

    # Bookkeeping for environment overrides (never serialized):
    # ``_env_api_key`` is the key stamped from the environment by
    # ``_apply_env_overrides``; ``_file_api_key`` is the value the config file
    # itself held before that override. ``save_settings`` needs both so it can
    # avoid persisting a secret that only ever came from the environment.
    _env_api_key: str = PrivateAttr(default="")
    _file_api_key: str | None = PrivateAttr(default=None)
    #: Flat fields explicitly overridden by the environment. ``materialize_
    #: active_profile`` must not overwrite these from the profile: the profile
    #: layer used to undo ``ITERATE_BASE_URL`` / ``ITERATE_API_FORMAT`` /
    #: ``ITERATE_PROVIDER`` a few lines after they were applied.
    _env_overridden: set[str] = PrivateAttr(default_factory=set)

    def merged_profiles(self) -> dict[str, ProviderProfile]:
        """Return the saved profiles merged over the built-in catalog."""
        merged = default_provider_profiles()
        for name, raw_profile in self.profiles.items():
            profile = (
                raw_profile.model_copy(deep=True)
                if isinstance(raw_profile, ProviderProfile)
                else ProviderProfile.model_validate(raw_profile)
            )
            builtin = merged.get(name)
            if builtin is not None and profile.base_url is None and builtin.base_url is not None:
                profile = profile.model_copy(update={"base_url": builtin.base_url})
            if builtin is not None and profile.signup_url is None and builtin.signup_url is not None:
                profile = profile.model_copy(update={"signup_url": builtin.signup_url})
            merged[name] = profile
        return merged

    def resolve_profile(self, name: str | None = None) -> tuple[str, ProviderProfile]:
        """Return the active provider profile."""
        profiles = self.merged_profiles()
        profile_name = (name or self.active_profile or "").strip() or "claude-api"
        if profile_name not in profiles:
            fallback_name, fallback = _profile_from_flat_settings(self)
            profiles[fallback_name] = fallback
            profile_name = fallback_name
        return profile_name, profiles[profile_name].model_copy(deep=True)

    def materialize_active_profile(self) -> Settings:
        """Project the active profile back onto legacy flat settings fields."""
        profile_name, profile = self.resolve_profile()
        configured_model = (profile.last_model or "").strip() or profile.default_model
        updates: dict[str, Any] = {
            "active_profile": profile_name,
            "profiles": self.merged_profiles(),
            "provider": profile.provider,
            "api_format": profile.api_format,
            "base_url": profile.base_url,
            "context_window_tokens": profile.context_window_tokens,
            "auto_compact_threshold_tokens": profile.auto_compact_threshold_tokens,
            "model": resolve_model_setting(
                configured_model,
                profile.provider,
                default_model=profile.default_model,
                permission_mode=self.permission.mode.value,
            ),
        }
        # Environment wins over the profile (that is the documented precedence):
        # keep the flat field the environment stamped instead of projecting the
        # profile's value over it.
        for key in self._env_overridden:
            updates.pop(key, None)
        return self.model_copy(update=updates)

    def sync_active_profile_from_flat_fields(self) -> Settings:
        """Fold legacy flat provider fields back into the active profile.

        This preserves compatibility for callers that still construct `Settings`
        by setting top-level `provider` / `api_format` / `base_url` / `model`
        directly before the profile layer is used everywhere.
        """
        profile_name, profile = self.resolve_profile()
        next_provider = (self.provider or "").strip() or profile.provider
        next_api_format = (self.api_format or "").strip() or profile.api_format
        next_base_url = self.base_url if self.base_url is not None else profile.base_url
        next_context_window_tokens = (
            self.context_window_tokens
            if self.context_window_tokens is not None
            else profile.context_window_tokens
        )
        next_auto_compact_threshold_tokens = (
            self.auto_compact_threshold_tokens
            if self.auto_compact_threshold_tokens is not None
            else profile.auto_compact_threshold_tokens
        )
        flat_model = (self.model or "").strip()
        resolved_profile_model = resolve_model_setting(
            (profile.last_model or "").strip() or profile.default_model,
            profile.provider,
            default_model=profile.default_model,
            permission_mode=self.permission.mode.value,
        )
        next_model: str | None
        if flat_model and flat_model != resolved_profile_model:
            next_model = flat_model
        else:
            next_model = profile.last_model
        current_default_auth = default_auth_source_for_provider(profile.provider, profile.api_format)
        next_auth_source = profile.auth_source
        if not next_auth_source or next_auth_source == current_default_auth:
            next_auth_source = default_auth_source_for_provider(next_provider, next_api_format)

        updated_profile = profile.model_copy(
            update={
                "provider": next_provider,
                "api_format": next_api_format,
                "base_url": next_base_url,
                "auth_source": next_auth_source,
                "last_model": next_model,
                "context_window_tokens": next_context_window_tokens,
                "auto_compact_threshold_tokens": next_auto_compact_threshold_tokens,
            }
        )
        profiles = self.merged_profiles()
        profiles[profile_name] = updated_profile
        return self.model_copy(
            update={
                "active_profile": profile_name,
                "profiles": profiles,
            }
        )

    def resolve_api_key(self) -> str:
        """Resolve API key with precedence: instance value > profile auth > env var > empty.

        Returns the API key string. Raises ValueError if no key is found.
        """
        if self.api_key:
            return self.api_key

        try:
            auth = self.resolve_auth()
            if auth.auth_kind == "api_key" and auth.value:
                return auth.value
        except ValueError:
            pass

        env_key = os.environ.get("ANTHROPIC_API_KEY", "")
        if env_key:
            return env_key

        openai_key = os.environ.get("OPENAI_API_KEY", "")
        if openai_key:
            return openai_key

        raise ValueError(
            "No API key found. Set ANTHROPIC_API_KEY (or OPENAI_API_KEY for openai-format "
            "providers) environment variable, or configure api_key in "
            "~/.iterate-harness/settings.json"
        )

    def resolve_auth(self) -> ResolvedAuth:
        """Resolve auth for the current provider."""
        profile_name, profile = self.resolve_profile()
        provider = profile.provider.strip()
        auth_source = profile.auth_source.strip() or default_auth_source_for_provider(provider, profile.api_format)

        if auth_source == "local":
            # Local openai-compatible endpoints (llama.cpp, lmstudio, vllm,
            # ollama) do not require API-key authentication.
            return ResolvedAuth(
                provider=provider or "local",
                auth_kind="none",
                value="",
                source="local",
                state="configured",
            )

        storage_provider = auth_source_provider_name(auth_source)

        from iterate_harness.auth.storage import load_credential

        if profile.credential_slot:
            scoped_storage_provider = f"profile:{profile.credential_slot}"
            scoped = load_credential(scoped_storage_provider, "api_key", use_keyring=False)
            if scoped is None:
                scoped = load_credential(scoped_storage_provider, "api_key")
            if scoped:
                return ResolvedAuth(
                    provider=provider or auth_source_provider_name(auth_source),
                    auth_kind="api_key",
                    value=scoped,
                    source=f"file:{scoped_storage_provider}",
                    state="configured",
                )

        storage_provider = credential_storage_provider_name(profile_name, profile)

        env_var = auth_source_env_var(auth_source)
        if env_var:
            env_value = os.environ.get(env_var, "")
            if env_value:
                return ResolvedAuth(
                    provider=provider or storage_provider,
                    auth_kind="api_key",
                    value=env_value,
                    source=f"env:{env_var}",
                    state="configured",
                )

        explicit_key = "" if profile.credential_slot else self.api_key
        if explicit_key:
            return ResolvedAuth(
                provider=provider or storage_provider,
                auth_kind="api_key",
                value=explicit_key,
                source="settings_or_env",
                state="configured",
            )

        stored = load_credential(storage_provider, "api_key")
        if stored:
            return ResolvedAuth(
                provider=provider or auth_source_provider_name(auth_source),
                auth_kind="api_key",
                value=stored,
                source=f"file:{storage_provider}",
                state="configured",
            )

        raise ValueError(
            f"No credentials found for auth source '{auth_source}'. "
            "Configure the matching provider or environment variable first."
        )

    def merge_cli_overrides(self, **overrides: Any) -> Settings:
        """Return a new Settings with CLI overrides applied (non-None values only).

        Permission knobs arrive as flat CLI concepts (``--permission-mode``,
        ``--allowed-tools``, ``--disallowed-tools``) but live on the nested
        ``Settings.permission`` submodel, so they are routed there instead of
        setting a stray, never-read attribute on the Settings instance.
        """
        updates = {k: v for k, v in overrides.items() if v is not None}
        # Strip ANSI escape sequences from model name if present
        if "model" in updates and isinstance(updates["model"], str):
            updates["model"] = strip_ansi_escape_sequences(updates["model"])

        permission_updates: dict[str, Any] = {}
        permission_mode = updates.pop("permission_mode", None)
        if permission_mode is not None:
            try:
                permission_updates["mode"] = PermissionMode(str(permission_mode))
            except ValueError:
                log.warning(
                    "Ignoring invalid --permission-mode %r (expected default/plan/full_auto)",
                    permission_mode,
                )
                permission_updates["mode"] = PermissionMode.DEFAULT
        allowed_tools = updates.pop("allowed_tools", None)
        if allowed_tools:
            permission_updates["allowed_tools"] = list(dict.fromkeys(allowed_tools))
        disallowed_tools = updates.pop("disallowed_tools", None)
        if disallowed_tools:
            permission_updates["denied_tools"] = list(dict.fromkeys(disallowed_tools))
        # ``denied_tools`` is the spawn/engine spelling of the same concept;
        # route it into the permission model exactly like ``disallowed_tools``.
        denied_tools = updates.pop("denied_tools", None)
        if denied_tools:
            permission_updates["denied_tools"] = list(dict.fromkeys(denied_tools))

        merged = self.model_copy(update=updates)
        if permission_updates:
            merged = merged.model_copy(
                update={"permission": merged.permission.model_copy(update=permission_updates)}
            )

        if not updates:
            return merged
        profile_keys = {
            "model",
            "base_url",
            "api_format",
            "provider",
            "api_key",
            "active_profile",
            "profiles",
            "context_window_tokens",
            "auto_compact_threshold_tokens",
        }
        profile_updates = profile_keys.intersection(updates)
        if not profile_updates:
            return merged
        if profile_updates.issubset({"active_profile"}):
            return merged.materialize_active_profile()
        return merged.sync_active_profile_from_flat_fields().materialize_active_profile()


#: ``api_format`` values that speak the OpenAI wire protocol (including the
#: historical spellings used by older settings files).
_OPENAI_API_FORMATS = frozenset({"openai", "openai_compat", "openai-compatible"})


def _apply_env_overrides(settings: Settings) -> Settings:
    """Apply supported environment variable overrides over loaded settings.

    Provider-scoped env vars (``ANTHROPIC_BASE_URL``, ``ANTHROPIC_MODEL``,
    ``OPENAI_BASE_URL``) only apply when the active profile does *not*
    explicitly configure the corresponding field.  ``ITERATE_*`` env vars
    always override (explicit user intent).
    """
    updates: dict[str, Any] = {}

    # Resolve the active profile to check for explicit settings.
    _, active_profile = settings.resolve_profile()
    profile_has_base_url = active_profile.base_url is not None
    profile_explicit_model = (active_profile.last_model or "").strip()
    profile_has_explicit_model = bool(profile_explicit_model) and profile_explicit_model.lower() not in {"", "default"}

    # --- model ---
    iterate_harness_model = os.environ.get("ITERATE_MODEL")
    if iterate_harness_model:
        updates["model"] = strip_ansi_escape_sequences(iterate_harness_model)
    elif not profile_has_explicit_model:
        anthropic_model = os.environ.get("ANTHROPIC_MODEL")
        if anthropic_model:
            updates["model"] = strip_ansi_escape_sequences(anthropic_model)

    # --- base_url ---
    iterate_harness_base = os.environ.get("ITERATE_BASE_URL")
    if iterate_harness_base:
        updates["base_url"] = iterate_harness_base
    elif not profile_has_base_url:
        generic_base = os.environ.get("ANTHROPIC_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
        if generic_base:
            updates["base_url"] = generic_base

    max_tokens = os.environ.get("ITERATE_MAX_TOKENS")
    if max_tokens:
        try:
            updates["max_tokens"] = int(max_tokens)
        except ValueError:
            log.warning("Invalid ITERATE_MAX_TOKENS value: %r (skipping)", max_tokens)

    timeout = os.environ.get("ITERATE_TIMEOUT")
    if timeout:
        try:
            updates["timeout"] = float(timeout)
        except ValueError:
            log.warning("Invalid ITERATE_TIMEOUT value: %r (skipping)", timeout)

    max_turns = os.environ.get("ITERATE_MAX_TURNS")
    if max_turns:
        try:
            updates["max_turns"] = int(max_turns)
        except ValueError:
            log.warning("Invalid ITERATE_MAX_TURNS value: %r (skipping)", max_turns)

    context_window_tokens = os.environ.get("ITERATE_CONTEXT_WINDOW_TOKENS")
    if context_window_tokens:
        try:
            updates["context_window_tokens"] = int(context_window_tokens)
        except ValueError:
            log.warning("Invalid ITERATE_CONTEXT_WINDOW_TOKENS value: %r (skipping)", context_window_tokens)

    auto_compact_threshold_tokens = os.environ.get("ITERATE_AUTO_COMPACT_THRESHOLD_TOKENS")
    if auto_compact_threshold_tokens:
        try:
            updates["auto_compact_threshold_tokens"] = int(auto_compact_threshold_tokens)
        except ValueError:
            log.warning("Invalid ITERATE_AUTO_COMPACT_THRESHOLD_TOKENS value: %r (skipping)", auto_compact_threshold_tokens)

    # Provider-format-aware key selection: the flat ``api_key`` field must
    # carry a key that matches the format actually in use, otherwise an
    # OpenAI-format profile silently receives an Anthropic key (and vice
    # versa) whenever both environment variables happen to be set.
    effective_api_format = (
        os.environ.get("ITERATE_API_FORMAT") or settings.api_format or ""
    ).strip().lower()
    if effective_api_format in _OPENAI_API_FORMATS:
        api_key = os.environ.get("OPENAI_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
    else:
        api_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if api_key:
        updates["api_key"] = api_key

    api_format = os.environ.get("ITERATE_API_FORMAT")
    if api_format:
        updates["api_format"] = api_format

    provider = os.environ.get("ITERATE_PROVIDER")
    if provider:
        updates["provider"] = provider

    sandbox_enabled = os.environ.get("ITERATE_SANDBOX_ENABLED")
    sandbox_fail = os.environ.get("ITERATE_SANDBOX_FAIL_IF_UNAVAILABLE")
    sandbox_backend = os.environ.get("ITERATE_SANDBOX_BACKEND")
    sandbox_docker_image = os.environ.get("ITERATE_SANDBOX_DOCKER_IMAGE")
    sandbox_updates: dict[str, Any] = {}
    if sandbox_enabled is not None:
        sandbox_updates["enabled"] = _parse_bool_env(sandbox_enabled)
    if sandbox_fail is not None:
        sandbox_updates["fail_if_unavailable"] = _parse_bool_env(sandbox_fail)
    if sandbox_backend is not None:
        sandbox_updates["backend"] = sandbox_backend
    if sandbox_docker_image is not None:
        sandbox_updates["docker"] = settings.sandbox.docker.model_copy(
            update={"image": sandbox_docker_image}
        )
        # Preserve existing docker sub-fields by merging into the current model
        docker_data = settings.sandbox.docker.model_dump()
        docker_data["image"] = sandbox_docker_image
        sandbox_updates["docker"] = DockerSandboxSettings.model_validate(docker_data)
    if sandbox_updates:
        updates["sandbox"] = settings.sandbox.model_copy(update=sandbox_updates)

    # Bookkeeping for ``save_settings``: remember which key the environment
    # contributed and which one the config file itself held, so a later save
    # never persists a secret that only ever came from the environment.
    # Read the *pre-override* state first: on the first pass ``api_key`` is
    # the file's value unless an earlier pass already stamped an env key.
    file_api_key = settings._file_api_key
    if file_api_key is None and not settings._env_api_key:
        file_api_key = settings.api_key or None
    if not updates:
        result = settings
    else:
        result = settings.model_copy(update=updates)
    result._env_api_key = api_key or ""
    result._file_api_key = file_api_key
    result._env_overridden = set(settings._env_overridden) | set(updates)
    return result


def _parse_bool_env(value: str) -> bool:
    """Parse a boolean environment override."""
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _quarantine_invalid_settings(config_path: Path, exc: Exception) -> None:
    """Preserve an unparseable settings file before falling back to defaults.

    Falling back to defaults without a copy was silent data loss: the next
    ``save_settings`` (e.g. ``ih auth login``) rewrote the file with defaults,
    permanently erasing the user's profiles/hooks/iterate config. A timestamped
    sibling keeps the original recoverable.
    """
    log.warning("Invalid settings in %s: %s — using defaults", config_path, exc)
    try:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = config_path.with_name(f"{config_path.name}.invalid-{stamp}")
        if not backup.exists():
            backup.write_bytes(config_path.read_bytes())
            log.warning("Invalid settings preserved at %s", backup)
    except OSError as backup_exc:  # pragma: no cover - best-effort preservation
        log.warning("Could not preserve invalid settings file %s: %s", config_path, backup_exc)


def load_settings(config_path: Path | None = None) -> Settings:
    """Load settings from config file, merging with defaults.

    Args:
        config_path: Path to settings.json. If None, uses the default location.

    Returns:
        Settings instance with file values merged over defaults.
    """
    if config_path is None:
        from iterate_harness.config.paths import get_config_file_path

        config_path = get_config_file_path()

    if config_path.exists():
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
            settings = Settings.model_validate(raw)
        except ValidationError as exc:
            # ``ValidationError`` subclasses ValueError, so it must be caught
            # first: a syntactically valid file with the wrong value types
            # used to escape this handler and crash the CLI on startup.
            _quarantine_invalid_settings(config_path, exc)
            return _apply_env_overrides(Settings().materialize_active_profile())
        except (json.JSONDecodeError, ValueError, TypeError, OSError, UnicodeDecodeError) as exc:
            # OSError/UnicodeDecodeError included: an unreadable or non-UTF-8
            # file must degrade like a malformed one instead of crashing.
            _quarantine_invalid_settings(config_path, exc)
            return _apply_env_overrides(Settings().materialize_active_profile())
        if "profiles" not in raw or "active_profile" not in raw:
            profile_name, profile = _profile_from_flat_settings(settings)
            merged_profiles = settings.merged_profiles()
            merged_profiles[profile_name] = profile
            settings = settings.model_copy(
                update={
                    "active_profile": profile_name,
                    "profiles": merged_profiles,
                }
            )
        return _apply_env_overrides(settings.materialize_active_profile())

    return _apply_env_overrides(Settings().materialize_active_profile())


def save_settings(settings: Settings, config_path: Path | None = None) -> None:
    """Persist settings to the config file.

    Args:
        settings: Settings instance to save.
        config_path: Path to write. If None, uses the default location.
    """
    if config_path is None:
        from iterate_harness.config.paths import get_config_file_path

        config_path = get_config_file_path()

    settings = settings.sync_active_profile_from_flat_fields().materialize_active_profile()
    if settings.api_key and settings.api_key == settings._env_api_key:
        # The live key was stamped from the environment. Persisting it would
        # write a secret the user never put in settings.json and would shadow
        # the environment variable from then on — keep the file's own value.
        settings = settings.model_copy(update={"api_key": settings._file_api_key or ""})
    lock_path = config_path.with_suffix(config_path.suffix + ".lock")
    with exclusive_file_lock(lock_path):
        atomic_write_text(
            config_path,
            settings.model_dump_json(indent=2) + "\n",
            mode=0o600,
        )
