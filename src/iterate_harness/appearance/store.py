"""Write-side helpers for the appearance & input workbench.

Reads live in :mod:`iterate_harness.appearance.inventory` and never create the
config directory. Writes are explicit, validated and atomic; the WebUI route
adds its own ``confirm=true`` + audit on top.
"""

from __future__ import annotations

from iterate_harness.config.settings import load_settings, save_settings
from iterate_harness.output_styles.loader import scan_output_styles
from iterate_harness.themes.loader import list_themes
from iterate_harness.voice.voice_mode import toggle_voice_mode


class AppearanceStoreError(ValueError):
    """A requested appearance value is not available."""


def set_theme(name: str) -> str:
    """Persist *name* as the active theme, validating it first."""
    value = name.strip()
    available = list_themes()
    if value not in available:
        raise AppearanceStoreError(
            f"未知主题 {value!r}；可用主题：{', '.join(available)}"
        )
    settings = load_settings()
    settings.theme = value
    save_settings(settings)
    return value


def set_output_style(name: str) -> str:
    """Persist *name* as the active output style, validating it first."""
    value = name.strip()
    available = [style.name for style in scan_output_styles()[0]]
    if value not in available:
        raise AppearanceStoreError(
            f"未知输出样式 {value!r}；可用样式：{', '.join(available)}"
        )
    settings = load_settings()
    settings.output_style = value
    save_settings(settings)
    return value


def set_voice_enabled(enabled: bool) -> bool:
    """Persist the voice-mode toggle (the same store ``/voice`` writes)."""
    return toggle_voice_mode(enabled)


__all__ = [
    "AppearanceStoreError",
    "set_output_style",
    "set_theme",
    "set_voice_enabled",
]
