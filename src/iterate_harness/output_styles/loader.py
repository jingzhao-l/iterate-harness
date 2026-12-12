"""Output style loading.

Output styles are Markdown fragments appended to the system prompt when
selected. The builtin catalogue used to win every name collision, so a user
who created ``~/.iterate-harness/output_styles/compact.md`` and selected
``compact`` silently kept the builtin text. Custom styles now override a
builtin of the same name, and :func:`scan_output_styles` reports unreadable or
empty files instead of dropping them without a trace.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from iterate_harness.config.paths import resolve_config_dir


@dataclass(frozen=True)
class OutputStyle:
    """A named output style."""

    name: str
    content: str
    source: str


_BUILTIN_STYLES: tuple[OutputStyle, ...] = (
    OutputStyle(name="default", content="Standard rich console output.", source="builtin"),
    OutputStyle(name="minimal", content="Very terse plain-text output.", source="builtin"),
    OutputStyle(name="compact", content="Compact transcript and tool output.", source="builtin"),
)


def output_styles_dir() -> Path:
    """Return the custom output-styles directory **without creating it**."""
    return resolve_config_dir() / "output_styles"


def get_output_styles_dir() -> Path:
    """Return (and create) the custom output-styles directory for writers."""
    path = output_styles_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _problem(kind: str, target: str, detail: str, remedy: str) -> dict[str, str]:
    return {"kind": kind, "target": target, "detail": detail, "remedy": remedy}


def scan_output_styles() -> tuple[list[OutputStyle], list[dict[str, str]]]:
    """Load bundled and custom styles plus per-file diagnostics.

    Custom files are applied in name order and replace a builtin with the same
    name, which matches the documented precedence ("custom wins") and keeps the
    list free of duplicate names for the picker.
    """
    ordered: dict[str, OutputStyle] = {style.name: style for style in _BUILTIN_STYLES}
    problems: list[dict[str, str]] = []
    directory = output_styles_dir()
    if not (directory.exists() or directory.is_symlink()):
        return list(ordered.values()), problems
    if not directory.is_dir():
        problems.append(
            _problem(
                "styles_dir",
                str(directory),
                f"输出样式路径不是目录：{directory}",
                f"先把 {directory} 移走（例如 `mv {directory} {directory}.bak`），"
                "内置样式仍可使用。",
            )
        )
        return list(ordered.values()), problems

    for path in sorted(directory.glob("*.md")):
        target = str(path)
        try:
            content = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            problems.append(
                _problem(
                    "style_unreadable",
                    target,
                    f"无法读取样式文件：{exc}",
                    f"确认 {path.name} 是 UTF-8 文本且可读，然后重新运行会话。",
                )
            )
            continue
        name = path.stem
        if name in {style.name for style in _BUILTIN_STYLES}:
            problems.append(
                _problem(
                    "style_override",
                    target,
                    f"自定义样式 {name!r} 覆盖了同名内置样式。",
                    "这是预期行为；如需保留内置文本，请为自定义样式改用其他文件名。",
                )
            )
        if not content.strip():
            problems.append(
                _problem(
                    "style_empty",
                    target,
                    f"样式 {name!r} 是空文件，选择它不会改变任何行为。",
                    f"在 {path.name} 中写入样式说明，或删除该文件。",
                )
            )
        ordered[name] = OutputStyle(name=name, content=content, source="user")
    return [ordered[name] for name in sorted(ordered)], problems


def load_output_styles() -> list[OutputStyle]:
    """Load bundled and custom output styles (custom wins on name collisions)."""
    styles, _ = scan_output_styles()
    return styles


__all__ = [
    "OutputStyle",
    "get_output_styles_dir",
    "load_output_styles",
    "output_styles_dir",
    "scan_output_styles",
]
