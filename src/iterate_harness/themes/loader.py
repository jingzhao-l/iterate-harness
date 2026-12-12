"""Theme loading utilities.

Custom themes live in ``~/.iterate-harness/themes/*.json``. The runtime loader
is intentionally tolerant: one malformed file must never stop the TUI from
starting. That tolerance used to be silent, though — a theme with a typo
simply vanished from ``/theme`` with no explanation. :func:`scan_custom_themes`
now returns the valid themes *and* a problem row per unusable file, which the
``ih appearance`` workbench, ``ih doctor`` and the WebUI page render.

Read paths never create the themes directory; only :func:`get_custom_themes_dir`
does, for writers (``ih appearance`` / tests).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from iterate_harness.config.paths import resolve_config_dir
from iterate_harness.themes.builtin import BUILTIN_THEMES
from iterate_harness.themes.schema import ThemeConfig

logger = logging.getLogger(__name__)


def custom_themes_dir() -> Path:
    """Return the custom themes directory **without creating it**."""
    return resolve_config_dir() / "themes"


def get_custom_themes_dir() -> Path:
    """Return (and create) the user custom themes directory for writers."""
    path = custom_themes_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _problem(kind: str, target: str, detail: str, remedy: str) -> dict[str, str]:
    return {"kind": kind, "target": target, "detail": detail, "remedy": remedy}


def scan_custom_themes() -> tuple[dict[str, ThemeConfig], list[dict[str, str]]]:
    """Load custom themes, returning valid themes plus per-file problems.

    The returned mapping keeps the tolerant behaviour of the old loader (bad
    files are skipped so a run can still start). Problems are additive
    diagnostics, never exceptions.
    """
    themes: dict[str, ThemeConfig] = {}
    problems: list[dict[str, str]] = []
    directory = custom_themes_dir()
    if not (directory.exists() or directory.is_symlink()):
        return themes, problems
    if not directory.is_dir():
        problems.append(
            _problem(
                "themes_dir",
                str(directory),
                f"自定义主题路径不是目录：{directory}",
                f"先把 {directory} 移走（例如 `mv {directory} {directory}.bak`），"
                "自定义主题会暂不可用，内置主题不受影响。",
            )
        )
        return themes, problems

    seen: dict[str, Path] = {}
    for path in sorted(directory.glob("*.json")):
        target = str(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            problems.append(
                _problem(
                    "theme_json",
                    target,
                    f"无法解析主题文件：{exc}",
                    f"修复 {path.name} 的 JSON 语法，或删除该文件后运行 "
                    "`ih appearance list` 确认主题已恢复。",
                )
            )
            continue
        try:
            theme = ThemeConfig.model_validate(raw)
        except Exception as exc:  # noqa: BLE001 - pydantic raises several types
            problems.append(
                _problem(
                    "theme_schema",
                    target,
                    f"主题字段不合法：{exc}",
                    f"按 `ih appearance list --json` 中的字段修复 {path.name}，"
                    "或删除该文件使用内置主题。",
                )
            )
            continue
        if not theme.name.strip():
            problems.append(
                _problem(
                    "theme_name",
                    target,
                    "主题缺少非空的 name 字段。",
                    f'在 {path.name} 中设置 `"name": "{path.stem}"` 后重试。',
                )
            )
            continue
        if theme.name != path.stem:
            problems.append(
                _problem(
                    "theme_name_mismatch",
                    target,
                    f"文件名 {path.stem}.json 与主题名 {theme.name!r} 不一致；"
                    f"主题会以 {theme.name!r} 出现在 /theme 中。",
                    f'把文件名改为 {theme.name}.json，或把 name 改为 "{path.stem}"。',
                )
            )
        if theme.name in seen:
            problems.append(
                _problem(
                    "theme_duplicate",
                    target,
                    f"主题名 {theme.name!r} 与 {seen[theme.name].name} 重复；"
                    "后读取的文件会覆盖前一个。",
                    f"删除或重命名 {path.name}，确保每个主题名只对应一个文件。",
                )
            )
        seen[theme.name] = path
        themes[theme.name] = theme
    return themes, problems


def load_custom_themes() -> dict[str, ThemeConfig]:
    """Load valid custom themes from ``~/.iterate-harness/themes/*.json``.

    Invalid files are skipped; use :func:`scan_custom_themes` to explain why.
    """
    themes, _ = scan_custom_themes()
    return themes


def list_themes() -> list[str]:
    """Return names of all available themes (builtin + custom)."""
    names = list(BUILTIN_THEMES.keys())
    for name in load_custom_themes():
        if name not in names:
            names.append(name)
    return names


def load_theme(name: str) -> ThemeConfig:
    """Load a theme by name.

    Looks up custom themes first, then falls back to builtins.
    Raises ``KeyError`` if the theme is not found.
    """
    custom = load_custom_themes()
    if name in custom:
        return custom[name]
    if name in BUILTIN_THEMES:
        return BUILTIN_THEMES[name]
    raise KeyError(f"Unknown theme: {name!r}. Available: {list_themes()}")


def theme_payload(name: str) -> dict[str, Any] | None:
    """Return a React-TUI ``ThemeConfig`` for a **custom** theme.

    The React frontend ships its own copy of the builtin palettes, so builtin
    names need no payload. A user theme, however, previously never reached the
    default React TUI: ``ThemeContext`` only looked names up in its local map
    and silently fell back to the default. Sending the palette over the state
    channel is what makes a custom theme actually visible.

    Returns ``None`` for builtins and unknown names (the frontend keeps its
    built-in fallback, so a stale theme name cannot blank the UI).
    """
    custom, _ = scan_custom_themes()
    theme = custom.get(name)
    if theme is None:
        return None
    colors = theme.colors.model_dump()
    return {
        "name": theme.name,
        "colors": {
            # The React palette needs these exact keys; the Python schema now
            # carries all of them, so a custom theme is not half-applied.
            "primary": colors["primary"],
            "secondary": colors["secondary"],
            "accent": colors["accent"],
            "foreground": colors["foreground"],
            "background": colors["background"],
            "muted": colors["muted"],
            "success": colors["success"],
            "warning": colors["warning"],
            "error": colors["error"],
            "info": colors["info"],
        },
        "icons": {
            "spinner": [theme.icons.spinner],
            "tool": f"  {theme.icons.tool} ",
            "assistant": f"{theme.icons.agent} ",
            "user": "> ",
            "system": "ℹ ",
            "success": f"{theme.icons.success} ",
            "error": f"{theme.icons.error} ",
        },
        "layout": theme.layout.model_dump(),
        "borders": theme.borders.model_dump(),
    }


__all__ = [
    "custom_themes_dir",
    "get_custom_themes_dir",
    "list_themes",
    "load_custom_themes",
    "load_theme",
    "scan_custom_themes",
    "theme_payload",
]
