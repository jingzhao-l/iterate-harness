"""Unified authentication manager for IterateHarness providers."""

from __future__ import annotations

import logging
import os
from typing import Any

from iterate_harness.config.settings import (
    ProviderProfile,
    Settings,
    auth_source_env_var,
    auth_source_provider_name,
    auth_source_uses_api_key,
    builtin_provider_profile_names,
    credential_storage_provider_name,
    default_auth_source_for_provider,
    display_label_for_profile,
    display_model_setting,
)
from iterate_harness.auth.storage import (
    clear_provider_credentials,
    load_credential,
    store_credential,
)

log = logging.getLogger(__name__)

# Providers that IterateHarness knows about (iterate-exclusive: API-key only).
_KNOWN_PROVIDERS = [
    "anthropic",
    "openai",
    "deepseek",
    "dashscope",
    "moonshot",
    "gemini",
    "minimax",
    "zhipu",
    "siliconflow",
    "nvidia",
    "orcarouter",
]

_AUTH_SOURCES = [
    "anthropic_api_key",
    "openai_api_key",
    "deepseek_api_key",
    "dashscope_api_key",
    "moonshot_api_key",
    "gemini_api_key",
    "minimax_api_key",
    "zhipu_api_key",
    "siliconflow_api_key",
    "nvidia_api_key",
    "orcarouter_api_key",
]

_PROFILE_BY_PROVIDER = {
    "anthropic": "claude-api",
    "openai": "openai",
    "deepseek": "deepseek",
    "dashscope": "qwen",
    "moonshot": "moonshot",
    "gemini": "gemini",
    "minimax": "minimax",
    "zhipu": "zhipu",
    "siliconflow": "siliconflow",
    "nvidia": "nvidia",
    "orcarouter": "orcarouter",
    "ollama": "ollama",
}


class AuthManager:
    """Central authority for provider authentication state.

    Reads/writes credentials via :mod:`iterate_harness.auth.storage` and keeps
    track of the currently active provider via settings.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        # Lazy-load settings when not provided so that the manager can be
        # instantiated without importing the full config subsystem.
        self._settings = settings

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @property
    def settings(self) -> Settings:
        if self._settings is None:
            from iterate_harness.config import load_settings

            self._settings = load_settings()
        return self._settings

    def _provider_from_settings(self) -> str:
        """Return the provider name derived from the active profile."""
        _, profile = self.settings.resolve_profile()
        return profile.provider

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_active_provider(self) -> str:
        """Return the name of the currently active provider."""
        return self._provider_from_settings()

    def get_active_profile(self) -> str:
        """Return the active provider profile name."""
        return self.settings.resolve_profile()[0]

    def list_profiles(self) -> dict[str, ProviderProfile]:
        """Return the configured provider profiles."""
        return self.settings.merged_profiles()

    def get_auth_source_statuses(self) -> dict[str, Any]:
        """Return auth source configuration status."""
        active_profile_name, active_profile = self.settings.resolve_profile()
        result: dict[str, Any] = {}
        for source in _AUTH_SOURCES:
            configured = False
            origin = "missing"
            state = "missing"
            detail = ""
            storage_provider = auth_source_provider_name(source)
            env_var = auth_source_env_var(source)
            if env_var and os.environ.get(env_var):
                # Every API-key source reads its own env var in resolve_auth;
                # only anthropic/openai used to be checked here, so the others
                # reported "missing" even when the key was exported.
                configured = True
                origin = "env"
                state = "configured"
                detail = f"environment variable {env_var}"
            elif load_credential(storage_provider, "api_key"):
                configured = True
                origin = "file"
                state = "configured"
            elif source == "anthropic_api_key" and self.settings.api_key:
                configured = True
                origin = "settings"
                state = "configured"
                detail = "settings.json api_key"
            result[source] = {
                "configured": configured,
                "source": origin,
                "state": state,
                "detail": detail,
                "active": source == active_profile.auth_source,
                "active_profile": active_profile_name,
            }
        return result

    def get_auth_status(self) -> dict[str, Any]:
        """Return authentication status for all known providers.

        Returns a dict keyed by provider name with the following structure::

            {
                "anthropic": {
                    "configured": True,
                    "source": "env",   # "env", "file", "keyring", or "missing"
                    "active": True,
                },
                ...
            }
        """
        active = self.get_active_provider()
        result: dict[str, Any] = {}

        env_vars: dict[str, str] = {
            "anthropic": "ANTHROPIC_API_KEY",
            "openai": "OPENAI_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
            "dashscope": "DASHSCOPE_API_KEY",
            "moonshot": "MOONSHOT_API_KEY",
            "gemini": "GEMINI_API_KEY",
            "minimax": "MINIMAX_API_KEY",
            "zhipu": "ZHIPUAI_API_KEY",
            "siliconflow": "SILICONFLOW_API_KEY",
            "nvidia": "NVIDIA_API_KEY",
            "orcarouter": "ORCA_KEY",
        }

        for provider in _KNOWN_PROVIDERS:
            configured = False
            source = "missing"
            env_var = env_vars.get(provider)
            if env_var and os.environ.get(env_var):
                configured = True
                source = "env"
            elif provider == "anthropic" and bool(self.settings.api_key):
                configured = True
                source = "file"
            elif load_credential(provider, "api_key"):
                configured = True
                source = "file"
            result[provider] = {
                "configured": configured,
                "source": source,
                "active": provider == active,
            }

        return result

    def get_profile_statuses(self) -> dict[str, Any]:
        """Return the available provider profiles and whether their auth is configured."""
        active = self.get_active_profile()
        auth_sources = self.get_auth_source_statuses()
        statuses: dict[str, Any] = {}
        for name, profile in self.list_profiles().items():
            source_status = auth_sources.get(profile.auth_source, {})
            configured = bool(source_status.get("configured"))
            auth_state = str(source_status.get("state", "missing"))
            if profile.auth_source == "local":
                # Local endpoints require no credential, so they are always ready.
                configured = True
                auth_state = "configured"
            elif auth_source_uses_api_key(profile.auth_source):
                # Mirror Settings.resolve_auth exactly: a profile-scoped
                # credential slot takes precedence, then the auth source's env
                # var, then an explicit flat settings.api_key (unless a slot is
                # set), then the profile's storage namespace. Provider-level
                # credentials/env status must not leak into a slotted profile.
                env_var = auth_source_env_var(profile.auth_source)
                env_configured = bool(env_var and os.environ.get(env_var))
                storage_provider = credential_storage_provider_name(name, profile)
                stored = bool(load_credential(storage_provider, "api_key"))
                explicit = bool(
                    name == active
                    and self.settings.api_key
                    and not profile.credential_slot
                )
                configured = stored or env_configured or explicit
                auth_state = "configured" if configured else "missing"
            statuses[name] = {
                "label": display_label_for_profile(name, profile),
                "provider": profile.provider,
                "api_format": profile.api_format,
                "auth_source": profile.auth_source,
                "configured": configured,
                "auth_state": auth_state,
                "active": name == active,
                "base_url": profile.base_url,
                "model": display_model_setting(profile),
                "credential_slot": profile.credential_slot,
            }
        return statuses

    def save_settings(self) -> None:
        """Persist the in-memory settings."""
        from iterate_harness.config import save_settings

        save_settings(self.settings)

    def use_profile(self, name: str) -> None:
        """Activate a provider profile."""
        profiles = self.settings.merged_profiles()
        if name not in profiles:
            raise ValueError(f"Unknown provider profile: {name!r}")
        updated = self.settings.model_copy(update={"active_profile": name}).materialize_active_profile()
        self._settings = updated
        self.save_settings()
        log.info("Switched active profile to %s", name)

    def upsert_profile(self, name: str, profile: ProviderProfile) -> None:
        """Create or replace a provider profile."""
        profiles = self.settings.merged_profiles()
        profiles[name] = profile
        updated = self.settings.model_copy(update={"profiles": profiles})
        self._settings = updated.materialize_active_profile()
        self.save_settings()

    def update_profile(
        self,
        name: str,
        *,
        label: str | None = None,
        provider: str | None = None,
        api_format: str | None = None,
        base_url: str | None = None,
        auth_source: str | None = None,
        default_model: str | None = None,
        last_model: str | None = None,
        credential_slot: str | None = None,
        allowed_models: list[str] | None = None,
        context_window_tokens: int | None = None,
        auto_compact_threshold_tokens: int | None = None,
    ) -> None:
        """Update a profile in-place."""
        profiles = self.settings.merged_profiles()
        if name not in profiles:
            raise ValueError(f"Unknown provider profile: {name!r}")
        current = profiles[name]
        next_provider = provider or current.provider
        next_format = api_format or current.api_format
        updates = {
            "label": label or current.label,
            "provider": next_provider,
            "api_format": next_format,
            "base_url": base_url if base_url is not None else current.base_url,
            "auth_source": auth_source or current.auth_source or default_auth_source_for_provider(next_provider, next_format),
            "default_model": default_model or current.default_model,
            "last_model": last_model if last_model is not None else current.last_model,
            "credential_slot": credential_slot if credential_slot is not None else current.credential_slot,
            "allowed_models": allowed_models if allowed_models is not None else current.allowed_models,
            "context_window_tokens": (
                context_window_tokens
                if context_window_tokens is not None
                else current.context_window_tokens
            ),
            "auto_compact_threshold_tokens": (
                auto_compact_threshold_tokens
                if auto_compact_threshold_tokens is not None
                else current.auto_compact_threshold_tokens
            ),
        }
        profiles[name] = current.model_copy(update=updates)
        updated = self.settings.model_copy(update={"profiles": profiles})
        self._settings = updated.materialize_active_profile()
        self.save_settings()

    def remove_profile(self, name: str) -> None:
        """Remove a non-built-in provider profile."""
        if name == self.get_active_profile():
            raise ValueError("Cannot remove the active profile.")
        if name in builtin_provider_profile_names():
            raise ValueError(f"Cannot remove built-in profile: {name}")
        profiles = self.settings.merged_profiles()
        if name not in profiles:
            raise ValueError(f"Unknown provider profile: {name!r}")
        del profiles[name]
        updated = self.settings.model_copy(update={"profiles": profiles})
        self._settings = updated.materialize_active_profile()
        self.save_settings()

    def switch_auth_source(self, auth_source: str, *, profile_name: str | None = None) -> None:
        """Switch the auth source for a profile."""
        if auth_source not in _AUTH_SOURCES:
            raise ValueError(f"Unknown auth source: {auth_source!r}. Known auth sources: {_AUTH_SOURCES}")
        target = profile_name or self.get_active_profile()
        self.update_profile(target, auth_source=auth_source)

    def switch_provider(self, name: str) -> None:
        """Backward-compatible switch entrypoint for profile/provider/auth source names."""
        if name in _AUTH_SOURCES:
            self.switch_auth_source(name)
            return
        profiles = self.list_profiles()
        if name in profiles:
            self.use_profile(name)
            return
        if name in _KNOWN_PROVIDERS:
            profile_name = _PROFILE_BY_PROVIDER.get(name)
            if profile_name is None:
                # Never guess a profile: silently landing on claude-api would
                # switch the user's active provider without saying so.
                raise ValueError(
                    f"Provider {name!r} has no default profile mapping. "
                    f"Mapped providers: {sorted(_PROFILE_BY_PROVIDER)}"
                )
            self.use_profile(profile_name)
            return
        raise ValueError(
            f"Unknown provider or auth source: {name!r}. "
            f"Known providers: {_KNOWN_PROVIDERS}; auth sources: {_AUTH_SOURCES}"
        )

    def store_credential(self, provider: str, key: str, value: str) -> None:
        """Store a credential for the given provider."""
        store_credential(provider, key, value)
        # Keep the flattened active settings snapshot aligned for compatibility.
        if key == "api_key" and provider == auth_source_provider_name(self.settings.resolve_profile()[1].auth_source):
            try:
                updated = self.settings.model_copy(update={"api_key": value})
                self._settings = updated.materialize_active_profile()
                self.save_settings()
            except Exception as exc:
                log.warning("Could not sync api_key to settings: %s", exc)

    def store_profile_credential(self, profile_name: str, key: str, value: str) -> None:
        """Store a credential using the active storage namespace for a profile."""
        profile = self.list_profiles().get(profile_name)
        if profile is None:
            raise ValueError(f"Unknown provider profile: {profile_name!r}")
        storage_provider = credential_storage_provider_name(profile_name, profile)
        store_credential(storage_provider, key, value)
        if key == "api_key" and profile_name == self.get_active_profile():
            try:
                updated = self.settings.model_copy(update={"api_key": value})
                self._settings = updated.materialize_active_profile()
                self.save_settings()
            except Exception as exc:
                log.warning("Could not sync api_key to settings: %s", exc)

    def clear_credential(self, provider: str) -> None:
        """Remove all stored credentials for the given provider."""
        clear_provider_credentials(provider)
        # Also clear api_key in settings if this is the active provider.
        if provider == auth_source_provider_name(self.settings.resolve_profile()[1].auth_source):
            try:
                updated = self.settings.model_copy(update={"api_key": ""})
                self._settings = updated.materialize_active_profile()
                self.save_settings()
            except Exception as exc:
                log.warning("Could not clear api_key from settings: %s", exc)

    def clear_profile_credential(self, profile_name: str) -> None:
        """Remove credentials stored for a specific profile."""
        profile = self.list_profiles().get(profile_name)
        if profile is None:
            raise ValueError(f"Unknown provider profile: {profile_name!r}")
        clear_provider_credentials(credential_storage_provider_name(profile_name, profile))
        if profile_name == self.get_active_profile():
            try:
                updated = self.settings.model_copy(update={"api_key": ""})
                self._settings = updated.materialize_active_profile()
                self.save_settings()
            except Exception as exc:
                log.warning("Could not clear api_key from settings: %s", exc)
