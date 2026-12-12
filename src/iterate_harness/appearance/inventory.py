"""Appearance & input workbench: one read-only view of theme/style/key/voice.

The engine has supported themes, output styles, custom keybindings and a voice
toggle for a long time, but almost none of it was discoverable:

* ``~/.iterate-harness/themes`` and ``output_styles`` were undocumented, and a
  malformed custom file silently disappeared from the picker;
* ``keybindings.json`` was parsed, copied into the UI state and then never
  applied anywhere, so editing it changed nothing;
* voice mode could be enabled while the build has no STT backend, with the
  reason hidden behind a REPL-only ``/voice`` reply.

:func:`build_appearance_inventory` is **read-only** (it never creates the
config directory) and returns the single normalized model shared by
``ih appearance``, ``GET /api/v1/appearance`` and the WebUI page. Problems
carry a copyable remedy so a broken file can be fixed from the same screen that
reports it.

Until this module existed, selecting a custom theme only changed the legacy
Textual UI; the default React terminal looked names up in its own builtin map
and fell back to ``default``. Custom themes now travel in the state payload
(see :func:`iterate_harness.themes.loader.theme_payload`).
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from iterate_harness.api.provider import detect_provider
from iterate_harness.config.paths import resolve_config_dir, resolve_config_file_path
from iterate_harness.config.settings import Settings
from iterate_harness.keybindings.default_bindings import supported_actions
from iterate_harness.keybindings.loader import scan_keybindings
from iterate_harness.keybindings.validation import action_support
from iterate_harness.output_styles.loader import scan_output_styles
from iterate_harness.themes.builtin import BUILTIN_THEMES
from iterate_harness.themes.loader import custom_themes_dir, scan_custom_themes
from iterate_harness.voice.voice_mode import inspect_voice_capabilities

UTC = datetime.timezone.utc


def _problem(
    section: str, kind: str, target: str, detail: str, remedy: str
) -> dict[str, str]:
    return {
        "section": section,
        "kind": kind,
        "target": target,
        "detail": detail,
        "remedy": remedy,
    }


def _read_settings_snapshot() -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Read the few settings the workbench needs without creating anything.

    ``load_settings`` creates the config directory and quarantines (copies) an
    invalid file. Both are wrong for a read-only inspector, so this parses the
    file directly and reports a broken file as a problem instead.
    """
    path = resolve_config_file_path()
    defaults: dict[str, Any] = {
        "theme": "default",
        "output_style": "default",
        "voice_mode": False,
        "model": "",
        "base_url": "",
        "api_format": "",
        "api_key": "",
    }
    problems: list[dict[str, str]] = []
    if not (path.exists() or path.is_symlink()):
        return defaults, problems
    if not path.is_file():
        problems.append(
            _problem(
                "settings",
                "settings_file",
                str(path),
                f"设置路径不是普通文件：{path}",
                f"先把 {path} 移走（例如 `mv {path} {path}.bak`），"
                "再运行 `ih setup` 重建配置。",
            )
        )
        return defaults, problems
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        problems.append(
            _problem(
                "settings",
                "settings_json",
                str(path),
                f"设置文件无法解析：{exc}",
                f"修复 {path} 的 JSON 语法，或运行 `ih setup` 重建；"
                "当前展示的是默认外观设置。",
            )
        )
        return defaults, problems
    if not isinstance(raw, dict):
        problems.append(
            _problem(
                "settings",
                "settings_json",
                str(path),
                "设置文件必须是 JSON 对象。",
                f"修复 {path} 为 JSON 对象，或运行 `ih setup` 重建。",
            )
        )
        return defaults, problems
    snapshot = dict(defaults)
    for key in ("theme", "output_style", "model", "base_url", "api_format", "api_key"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            snapshot[key] = value.strip()
    snapshot["voice_mode"] = bool(raw.get("voice_mode"))
    return snapshot, problems


def _theme_rows(active: str) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, str]]]:
    custom, problems = scan_custom_themes()
    names = list(BUILTIN_THEMES)
    for name in custom:
        if name not in names:
            names.append(name)
    rows: list[dict[str, Any]] = []
    for name in names:
        theme = custom.get(name) or BUILTIN_THEMES.get(name)
        if theme is None:  # pragma: no cover - defensive
            continue
        rows.append(
            {
                "name": name,
                "source": "user" if name in custom else "builtin",
                "active": name == active,
                "colors": theme.colors.model_dump(),
                "border_style": theme.borders.style,
                "compact": theme.layout.compact,
            }
        )
    section = {
        "active": active,
        "active_valid": active in names,
        "directory": str(custom_themes_dir()),
        "available": rows,
        "custom_count": len(custom),
    }
    if active not in names:
        problems.append(
            _problem(
                "themes",
                "active_theme_missing",
                active,
                f"当前主题 {active!r} 不存在（可能文件损坏或被删除）。",
                "运行 `ih appearance set theme default` 恢复；"
                "或在 `ih appearance list` 中查看哪些主题文件被跳过。",
            )
        )
    return rows, section, problems


def _style_rows(active: str) -> tuple[dict[str, Any], list[dict[str, str]]]:
    styles, problems = scan_output_styles()
    names = [style.name for style in styles]
    rows = [
        {
            "name": style.name,
            "source": style.source,
            "chars": len(style.content),
            "active": style.name == active,
        }
        for style in styles
    ]
    from iterate_harness.output_styles.loader import output_styles_dir

    section = {
        "active": active,
        "active_valid": active in names,
        "directory": str(output_styles_dir()),
        "available": rows,
        "custom_count": sum(1 for style in styles if style.source == "user"),
    }
    if active not in names:
        problems.append(
            _problem(
                "output_styles",
                "active_style_missing",
                active,
                f"当前输出样式 {active!r} 不存在。",
                "运行 `ih appearance set output-style default` 恢复，"
                "或确认样式 Markdown 文件在 "
                f"`{output_styles_dir()}` 中。",
            )
        )
    return section, problems


def _keybinding_rows(scan: dict[str, Any]) -> list[dict[str, Any]]:
    bindings = scan["bindings"]
    overrides = scan["overrides"]
    rows: list[dict[str, Any]] = []
    for action in supported_actions():
        keys = [key for key, value in bindings.items() if value == action.id]
        rows.append(
            {
                "id": action.id,
                "label": action.label,
                "description": action.description,
                "keys": keys,
                "custom": any(key in overrides for key in keys),
                "supported_in": action_support(action.id),
            }
        )
    return rows


def build_appearance_inventory() -> dict[str, Any]:
    """Return the normalized, read-only appearance & input inventory."""
    snapshot, problems = _read_settings_snapshot()
    active_theme = str(snapshot["theme"])
    active_style = str(snapshot["output_style"])

    theme_rows, themes_section, theme_problems = _theme_rows(active_theme)
    for item in theme_problems:
        item.setdefault("section", "themes")
    problems.extend(theme_problems)

    styles_section, style_problems = _style_rows(active_style)
    for item in style_problems:
        item.setdefault("section", "output_styles")
    problems.extend(style_problems)

    key_scan = scan_keybindings()
    problems.extend(
        _problem(
            "keybindings",
            item["kind"],
            item["target"],
            item["detail"],
            item["remedy"],
        )
        for item in key_scan["problems"]
    )
    keybindings_section = {
        "path": key_scan["path"],
        "exists": key_scan["exists"],
        "malformed": key_scan["malformed"],
        "overrides": key_scan["overrides"],
        "bindings": key_scan["bindings"],
        "actions": _keybinding_rows(key_scan),
        "custom_count": len(key_scan["overrides"]),
    }

    provider = detect_provider(
        Settings(
            model=str(snapshot["model"]),
            base_url=str(snapshot["base_url"]) or None,
            api_format=str(snapshot["api_format"]) or "anthropic",
            api_key=str(snapshot["api_key"]),
        )
    )
    voice = inspect_voice_capabilities(provider)
    voice_enabled = bool(snapshot["voice_mode"])
    voice_section = {
        "enabled": voice_enabled,
        "available": voice.available,
        "reason": voice.reason,
        "recorder": voice.recorder,
        "provider": provider.name,
    }
    if voice_enabled and not voice.available:
        problems.append(
            _problem(
                "voice",
                "voice_unavailable",
                "voice",
                f"语音模式已开启但当前不可用：{voice.reason}",
                "运行 `ih appearance set voice off` 关闭，或按提示配置 "
                "STT/录音器后再开启；`ih doctor` 也会报告此项。",
            )
        )

    config_dir = resolve_config_dir()
    summary = {
        "themes": len(theme_rows),
        "custom_themes": themes_section["custom_count"],
        "styles": len(styles_section["available"]),
        "custom_styles": styles_section["custom_count"],
        "bindings": len(key_scan["bindings"]),
        "custom_bindings": keybindings_section["custom_count"],
        "problems": len(problems),
        "voice_enabled": voice_enabled,
        "voice_available": voice.available,
    }
    return {
        "generated_at": datetime.datetime.now(UTC).isoformat(),
        "config_dir": str(config_dir),
        "settings_path": str(resolve_config_file_path()),
        "exists": config_dir.exists(),
        "active": {
            "theme": active_theme,
            "output_style": active_style,
            "voice_mode": voice_enabled,
        },
        "themes": themes_section,
        "output_styles": styles_section,
        "keybindings": keybindings_section,
        "voice": voice_section,
        "problems": problems,
        "summary": summary,
    }


def render_appearance_summary(inventory: dict[str, Any]) -> str:
    """Render the inventory as copyable terminal text."""
    summary = inventory.get("summary") or {}
    active = inventory.get("active") or {}
    themes = inventory.get("themes") or {}
    styles = inventory.get("output_styles") or {}
    keys = inventory.get("keybindings") or {}
    voice = inventory.get("voice") or {}

    lines = ["外观与输入（主题 / 输出样式 / 按键 / 语音）"]
    lines.append(f"配置目录: {inventory.get('config_dir', '')}")
    lines.append(
        f"当前主题: {active.get('theme', '')}"
        f"（{'有效' if themes.get('active_valid') else '无效'}）"
    )
    lines.append(
        f"当前输出样式: {active.get('output_style', '')}"
        f"（{'有效' if styles.get('active_valid') else '无效'}）"
    )
    lines.append(
        f"主题: {int(summary.get('themes') or 0)} 个"
        f"（自定义 {int(summary.get('custom_themes') or 0)}）"
        f" · 样式: {int(summary.get('styles') or 0)} 个"
        f"（自定义 {int(summary.get('custom_styles') or 0)}）"
    )
    lines.append(
        f"按键: {int(summary.get('bindings') or 0)} 个"
        f"（自定义 {int(summary.get('custom_bindings') or 0)}）"
    )
    voice_state = "开" if voice.get("enabled") else "关"
    voice_ok = "可用" if voice.get("available") else "不可用"
    lines.append(f"语音: {voice_state} · {voice_ok}")
    if voice.get("reason"):
        lines.append(f"  原因: {voice.get('reason')}")

    theme_rows = themes.get("available") or []
    if theme_rows:
        lines.append("")
        lines.append("主题：")
        for row in theme_rows:
            marker = "*" if row.get("active") else "-"
            source = "自定义" if row.get("source") == "user" else "内置"
            lines.append(f" {marker} {row.get('name')} [{source}]")

    style_rows = styles.get("available") or []
    if style_rows:
        lines.append("")
        lines.append("输出样式：")
        for row in style_rows:
            marker = "*" if row.get("active") else "-"
            source = "自定义" if row.get("source") == "user" else "内置"
            lines.append(
                f" {marker} {row.get('name')} [{source}] "
                f"{int(row.get('chars') or 0)} 字符"
            )

    action_rows = keys.get("actions") or []
    if action_rows:
        lines.append("")
        lines.append("按键动作：")
        for row in action_rows:
            keys_text = "、".join(row.get("keys") or []) or "(未绑定)"
            surfaces = "/".join(row.get("supported_in") or [])
            lines.append(
                f" - {row.get('label')}（{row.get('id')}）: {keys_text}"
                f" · 生效于 {surfaces or '无'}"
            )

    problems = inventory.get("problems") or []
    if problems:
        lines.append("")
        lines.append("需要处理的问题：")
        for problem in problems:
            lines.append(
                f"- [{problem.get('section', '?')}/{problem.get('kind', '?')}] "
                f"{problem.get('detail', '')}"
            )
            remedy = str(problem.get("remedy") or "")
            if remedy:
                lines.append(f"  修复: {remedy}")
    else:
        lines.append("")
        lines.append("没有发现问题。")
    return "\n".join(lines)


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def appearance_to_markdown(inventory: dict[str, Any]) -> str:
    """Render the inventory as a portable Markdown document."""
    active = inventory.get("active") or {}
    summary = inventory.get("summary") or {}
    themes = inventory.get("themes") or {}
    styles = inventory.get("output_styles") or {}
    keys = inventory.get("keybindings") or {}
    voice = inventory.get("voice") or {}
    lines = [
        "# 外观与输入 / Appearance & Input",
        "",
        f"- 配置目录：`{inventory.get('config_dir', '')}`",
        f"- 当前主题：`{active.get('theme', '')}`",
        f"- 当前输出样式：`{active.get('output_style', '')}`",
        f"- 主题 {int(summary.get('themes') or 0)} 个（自定义 "
        f"{int(summary.get('custom_themes') or 0)}）",
        f"- 输出样式 {int(summary.get('styles') or 0)} 个（自定义 "
        f"{int(summary.get('custom_styles') or 0)}）",
        f"- 按键 {int(summary.get('bindings') or 0)} 个（自定义 "
        f"{int(summary.get('custom_bindings') or 0)}）",
        f"- 语音：{'开启' if voice.get('enabled') else '关闭'} · "
        f"{'可用' if voice.get('available') else '不可用'}",
        "",
        "## 主题",
        "",
        "| 主题 | 来源 | 当前 |",
        "| --- | --- | --- |",
    ]
    for row in themes.get("available") or []:
        lines.append(
            f"| {_cell(row.get('name'))} | {_cell(row.get('source'))} | "
            f"{'是' if row.get('active') else ''} |"
        )
    lines.extend(
        [
            "",
            "## 输出样式",
            "",
            "| 样式 | 来源 | 字符数 | 当前 |",
            "| --- | --- | --- | --- |",
        ]
    )
    for row in styles.get("available") or []:
        lines.append(
            f"| {_cell(row.get('name'))} | {_cell(row.get('source'))} | "
            f"{int(row.get('chars') or 0)} | {'是' if row.get('active') else ''} |"
        )
    lines.extend(
        [
            "",
            "## 按键",
            "",
            "| 动作 | 按键 | 生效界面 |",
            "| --- | --- | --- |",
        ]
    )
    for row in keys.get("actions") or []:
        lines.append(
            f"| {_cell(row.get('label'))} (`{_cell(row.get('id'))}`) | "
            f"{_cell('、'.join(row.get('keys') or []) or '(未绑定)')} | "
            f"{_cell('/'.join(row.get('supported_in') or []) or '无')} |"
        )
    problems = inventory.get("problems") or []
    lines.extend(["", "## 问题", ""])
    if problems:
        for problem in problems:
            lines.append(
                f"- **{_cell(problem.get('section'))}/"
                f"{_cell(problem.get('kind'))}**：{_cell(problem.get('detail'))}"
            )
            remedy = str(problem.get("remedy") or "")
            if remedy:
                lines.append(f"  - 修复：{_cell(remedy)}")
    else:
        lines.append("_没有发现问题。_")
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "appearance_to_markdown",
    "build_appearance_inventory",
    "render_appearance_summary",
]
