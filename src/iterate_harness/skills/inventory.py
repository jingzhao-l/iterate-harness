"""Read-only skill workbench (``ih skills`` + ``GET /api/v1/skills``).

Skills are the main extensibility surface the engine loads at runtime, but the
only places a user could see them were the full capability inventory (name,
description and path) and the REPL's ``/skills`` command. Neither answered the
questions that actually matter when a custom skill "does not work":

* which definition is *effective* when a user/plugin skill has the same command
  name as a bundled one, and which one lost;
* what is actually in the skill the model will read;
* whether a SKILL.md is unreadable or has broken YAML frontmatter (the runtime
  currently falls back to a made-up description and carries on);
* which skills are reachable only through an alias/display name after a partial
  shadowing;
* which skills are completely unreachable (neither the model nor the user can
  invoke them).

This module builds one normalized, JSON-ready model for the CLI and the WebUI
page. It loads the exact same layers in the exact same order as
:func:`iterate_harness.skills.loader.load_skill_registry`, then replays the
registry so the effective/shadowed split cannot drift from runtime behaviour.
It is read-only and network-free: no skill is executed, no model is called and
no directory is created.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml  # type: ignore[import-untyped]  # PyYAML ships no stubs in this env

from ..config.paths import get_config_dir
from ..config.settings import Settings, load_settings
from ..plugins.loader import load_plugins
from .bundled import get_bundled_skills
from .loader import load_user_skills
from .registry import SkillRegistry
from .types import SkillDefinition

UTC = datetime.timezone.utc

#: Content returned by the detail view is bounded; a skill is prompt material,
#: not a data dump, and a 10 MB SKILL.md must not turn a route into an OOM.
MAX_CONTENT_CHARS = 256 * 1024

_WHITESPACE = re.compile(r"\s")


@dataclass(frozen=True)
class _Entry:
    """One definition plus where it came from."""

    skill: SkillDefinition
    layer: str
    layer_label: str


def _keys(skill: SkillDefinition) -> tuple[str, ...]:
    return tuple(
        key
        for key in (skill.name, skill.command_name, skill.display_name, *skill.aliases)
        if key
    )


def _primary_key(skill: SkillDefinition) -> str:
    return skill.command_name or skill.name


def _valid_command_name(name: str) -> bool:
    return bool(name) and not _WHITESPACE.search(name) and "/" not in name


def _source_label(source: str) -> str:
    return {
        "bundled": "内置",
        "user": "用户",
        "plugin": "插件",
        "extra": "扩展目录",
        "project": "项目",
    }.get(source, source or "未知")


def _row(entry: _Entry, *, primary_available: bool) -> dict[str, Any]:
    skill = entry.skill
    command = _primary_key(skill)
    invocable = bool(skill.user_invocable) and _valid_command_name(command)
    return {
        "name": skill.name,
        "command_name": skill.command_name or "",
        "display_name": skill.display_name or "",
        "aliases": list(skill.aliases),
        "description": skill.description,
        "source": skill.source,
        "source_label": _source_label(skill.source),
        "layer": entry.layer,
        "layer_label": entry.layer_label,
        "path": skill.path or "",
        "base_dir": skill.base_dir or "",
        "user_invocable": bool(skill.user_invocable),
        "disable_model_invocation": bool(skill.disable_model_invocation),
        "model": skill.model or "",
        "argument_hint": skill.argument_hint or "",
        "invocation": f"/{command}" if invocable else "",
        "model_available": not skill.disable_model_invocation,
        "primary_available": primary_available,
        "content_chars": len(skill.content),
    }


def _problem(
    kind: str,
    name: str,
    path: str,
    detail: str,
    remedy: str,
    *,
    severity: str = "problem",
) -> dict[str, str]:
    return {
        "kind": kind,
        "severity": severity,
        "name": name or "(unnamed)",
        "path": path,
        "detail": detail,
        "remedy": remedy,
    }


def _load_layers(
    root: Path, settings: Settings
) -> tuple[list[_Entry], list[dict[str, str]], list[Path]]:
    """Load every skill layer in registry order, without one failure hiding the rest."""
    entries: list[_Entry] = []
    problems: list[dict[str, str]] = []
    plugin_skill_dirs: list[Path] = []

    def add_layer(source: str, label: str, skills: Iterable[SkillDefinition]) -> None:
        for skill in skills:
            entries.append(_Entry(skill, source, label))

    try:
        add_layer("bundled", "内置技能包", get_bundled_skills())
    except Exception as exc:  # noqa: BLE001 - a broken install is a reportable problem
        problems.append(
            _problem(
                "loader",
                "bundled",
                "",
                f"{type(exc).__name__}: {exc}",
                "重新安装 iterate-harness（内置技能包应当随 wheel 一同安装）。",
            )
        )

    try:
        add_layer("user", "用户技能目录", load_user_skills())
    except Exception as exc:  # noqa: BLE001
        problems.append(
            _problem(
                "loader",
                "user",
                "",
                f"{type(exc).__name__}: {exc}",
                "检查用户技能目录（config 目录下 skills/）是否存在且可读。",
            )
        )

    try:
        for plugin in load_plugins(settings, root):
            if not plugin.enabled:
                continue
            skills_dir = Path(plugin.path) / plugin.manifest.skills_dir
            if skills_dir.is_dir():
                plugin_skill_dirs.append(skills_dir)
            add_layer("plugin", f"插件 {plugin.manifest.name}", plugin.skills)
    except Exception as exc:  # noqa: BLE001
        problems.append(
            _problem(
                "loader",
                "plugins",
                "",
                f"{type(exc).__name__}: {exc}",
                "运行 `ih capabilities` 定位损坏的插件，或暂时禁用该插件后重试。",
            )
        )

    return entries, problems, plugin_skill_dirs


def _scan_skill_file(path: Path) -> list[dict[str, str]]:
    """Validate one SKILL.md's encoding and frontmatter (never executes it)."""
    name = path.parent.name if path.name == "SKILL.md" else path.stem
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [
            _problem(
                "unreadable",
                name,
                str(path),
                f"{type(exc).__name__}: {exc}",
                "把文件保存为 UTF-8 文本并确保当前用户可读；二进制 SKILL.md 会被运行时跳过。",
            )
        ]

    problems: list[dict[str, str]] = []
    normalized = raw[1:] if raw.startswith("\ufeff") else raw
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        return problems
    end = normalized.find("\n---\n", 4)
    if end == -1:
        problems.append(
            _problem(
                "frontmatter",
                name,
                str(path),
                "YAML frontmatter 没有结束标记（缺少第二行 ---）。",
                "在 frontmatter 末尾补一行 `---`，或删掉开头的 `---` 改为正文写法。",
            )
        )
        return problems
    block = normalized[4:end]
    try:
        parsed = yaml.safe_load(block)
    except yaml.YAMLError as exc:
        problems.append(
            _problem(
                "frontmatter",
                name,
                str(path),
                f"YAML 无法解析：{exc.__class__.__name__}: {exc}",
                "修正 frontmatter 的 YAML 语法（常见原因：冒号后缺空格、缩进不一致、未闭合引号）。",
            )
        )
        return problems
    if parsed is not None and not isinstance(parsed, dict):
        problems.append(
            _problem(
                "frontmatter",
                name,
                str(path),
                "frontmatter 顶层必须是键值映射，而不是列表或标量。",
                "把 `name:` 与 `description:` 放回顶层键值结构。",
            )
        )
    elif not isinstance(parsed, dict):
        problems.append(
            _problem(
                "frontmatter",
                name,
                str(path),
                "frontmatter 为空；运行时将退回从正文猜测名称/描述。",
                "至少写上 `name:` 与 `description:`，或删除空的 frontmatter 块。",
            )
        )
    return problems


def _scan_layers(
    entries: list[_Entry], plugin_skill_dirs: list[Path]
) -> list[dict[str, str]]:
    """Validate the files behind loaded skills plus files the loaders skipped."""
    problems: list[dict[str, str]] = []
    checked: set[Path] = set()

    def check(path: Path) -> None:
        try:
            resolved = path.resolve()
        except OSError:
            return
        if resolved in checked or not path.is_file():
            return
        checked.add(resolved)
        problems.extend(_scan_skill_file(path))

    # Skills that loaded fine still deserve a frontmatter/encoding check: YAML
    # errors are swallowed into a bogus description today.
    for entry in entries:
        if entry.skill.path:
            check(Path(entry.skill.path))

    # Files the loader skipped at the directory level (unreadable user skills,
    # unreadable plugin skills) are exactly the ones a user cannot discover.
    roots = [get_config_dir() / "skills", *plugin_skill_dirs]
    for root_dir in roots:
        if root_dir.is_dir():
            check(root_dir / "SKILL.md")
            for child in sorted(root_dir.glob("*/SKILL.md")):
                check(child)
    return problems


def _conflicts(entries: list[_Entry], registry: SkillRegistry) -> list[dict[str, Any]]:
    """Report every key whose winner differs from an earlier claimant."""
    claims: dict[str, list[_Entry]] = {}
    for entry in entries:
        for key in _keys(entry.skill):
            claims.setdefault(key, []).append(entry)
    conflicts: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()
    by_identity = {id(entry.skill): entry for entry in entries}
    for key, claimants in sorted(claims.items()):
        winner = registry.get(key)
        if winner is None or len(claimants) < 2:
            continue
        for loser_entry in claimants:
            if loser_entry.skill is winner:
                continue
            marker = (key, id(winner), id(loser_entry.skill))
            if marker in seen:
                continue
            seen.add(marker)
            conflicts.append(
                {
                    "key": key,
                    "winner": _conflict_side(by_identity.get(id(winner))),
                    "loser": _conflict_side(loser_entry),
                }
            )
    return conflicts


def _conflict_side(entry: _Entry | None) -> dict[str, str]:
    if entry is None:
        return {
            "name": "?",
            "command_name": "",
            "source": "?",
            "source_label": "?",
            "path": "",
        }
    return {
        "name": entry.skill.name,
        "command_name": entry.skill.command_name or "",
        "source": entry.skill.source,
        "source_label": _source_label(entry.skill.source),
        "path": entry.skill.path or "",
    }


def _warnings(entries: list[_Entry], registry: SkillRegistry) -> list[dict[str, str]]:
    """Advisory findings: unreachable skills, unusable invocations, dead skills."""
    warnings: list[dict[str, str]] = []
    for entry in entries:
        skill = entry.skill
        keys = _keys(skill)
        reachable = any(registry.get(key) is skill for key in keys)
        if not reachable:
            winner = registry.get(_primary_key(skill)) or (
                registry.get(skill.name) if skill.name else None
            )
            where = (
                f"被 {winner.source} 来源的 {winner.name!r} 完全覆盖"
                if winner is not None
                else "没有任何可用键指向它"
            )
            warnings.append(
                _problem(
                    "shadowed",
                    skill.name,
                    skill.path or "",
                    f"这份定义不可达：{where}。",
                    "重命名技能目录/名称，或移除被覆盖的那一份；`ih skills --all --json` 可查看被覆盖内容。",
                    severity="warning",
                )
            )
            continue
        command = _primary_key(skill)
        if not _valid_command_name(command):
            warnings.append(
                _problem(
                    "command-name",
                    skill.name,
                    skill.path or "",
                    f"命令名 {command!r} 含空白或斜杠，无法注册为 /{command}。",
                    "把技能目录改成不含空白/斜杠的名字（例如 `my-skill`）。",
                    severity="warning",
                )
            )
        if skill.disable_model_invocation and not skill.user_invocable:
            warnings.append(
                _problem(
                    "inactive",
                    skill.name,
                    skill.path or "",
                    "该技能既禁止模型调用，也禁止用户调用，因此永远不会被使用。",
                    "至少把 `user-invocable` 或 `disable-model-invocation` 之一改为允许。",
                    severity="warning",
                )
            )
    return warnings


def build_skill_inventory(
    project_root: str | Path,
    *,
    query: str = "",
    source: str = "",
    include_content: bool = False,
) -> dict[str, Any]:
    """Build the read-only skill inventory for *project_root*.

    ``query`` matches name, command, description and body (case-insensitive);
    ``source`` filters by ``bundled`` / ``user`` / ``plugin``. The summary,
    problems, warnings and conflicts always describe the whole project; the
    filtered slice is reported separately via ``matched``.
    """
    root = Path(project_root).expanduser().resolve()
    settings = _settings_for_scan()
    entries, problems, plugin_skill_dirs = _load_layers(root, settings)
    registry = SkillRegistry()
    for entry in entries:
        registry.register(entry.skill)

    conflicts = _conflicts(entries, registry)
    warnings = _warnings(entries, registry)
    problems.extend(_scan_layers(entries, plugin_skill_dirs))

    rows: list[dict[str, Any]] = []
    shadowed: list[dict[str, Any]] = []
    for entry in entries:
        skill = entry.skill
        keys = _keys(skill)
        reachable = any(registry.get(key) is skill for key in keys)
        primary_available = registry.get(_primary_key(skill)) is skill
        row = _row(entry, primary_available=primary_available)
        if include_content:
            row["content"] = skill.content[:MAX_CONTENT_CHARS]
            row["content_truncated"] = len(skill.content) > MAX_CONTENT_CHARS
            row["content_chars"] = len(skill.content)
        if not reachable:
            winner = registry.get(_primary_key(skill)) or (
                registry.get(skill.name) if skill.name else None
            )
            row["shadowed_by"] = {
                "name": winner.name if winner is not None else "?",
                "source": winner.source if winner is not None else "?",
                "source_label": _source_label(winner.source) if winner is not None else "?",
                "path": winner.path if winner is not None and winner.path else "",
            }
            shadowed.append(row)
            continue
        if not primary_available:
            winner = registry.get(_primary_key(skill))
            row["primary_shadowed_by"] = {
                "name": winner.name if winner is not None else "?",
                "source": winner.source if winner is not None else "?",
                "source_label": _source_label(winner.source) if winner is not None else "?",
            }
        rows.append(row)

    filtered = _filter_rows(rows, entries, query=query, source=source)
    filtered_shadowed = _filter_rows(shadowed, entries, query=query, source=source)

    by_source: dict[str, int] = {}
    for row in rows:
        by_source[row["source"]] = by_source.get(row["source"], 0) + 1

    return {
        "project_root": str(root),
        "generated_at": datetime.datetime.now(UTC).isoformat(),
        "query": query,
        "source": source,
        "summary": {
            "effective": len(rows),
            "available": len(entries),
            "shadowed": len(shadowed),
            "matched": len(filtered),
            "problems": len(problems),
            "warnings": len(warnings),
            "conflicts": len(conflicts),
            "by_source": by_source,
        },
        "skills": sorted(
            filtered, key=lambda row: (row["command_name"] or row["name"], row["name"])
        ),
        "shadowed": sorted(
            filtered_shadowed, key=lambda row: (row["command_name"] or row["name"], row["name"])
        ),
        "problems": problems,
        "warnings": warnings,
        "conflicts": conflicts,
    }


def _filter_rows(
    rows: list[dict[str, Any]],
    entries: list[_Entry],
    *,
    query: str,
    source: str,
) -> list[dict[str, Any]]:
    needle = query.strip().casefold()
    selected: list[dict[str, Any]] = []
    for row in rows:
        if source and row.get("source") != source:
            continue
        if needle and not _matches(row, entries, needle):
            continue
        selected.append(row)
    return selected


def _matches(row: dict[str, Any], entries: list[_Entry], needle: str) -> bool:
    haystacks = [
        row.get("name", ""),
        row.get("command_name", ""),
        row.get("display_name", ""),
        row.get("description", ""),
        *row.get("aliases", []),
    ]
    if any(needle in str(value).casefold() for value in haystacks if value):
        return True
    for entry in entries:
        if (entry.skill.path or "") == row.get("path"):
            return needle in entry.skill.content.casefold()
    return False


def read_skill(
    project_root: str | Path,
    name: str,
    *,
    include_shadowed: bool = True,
) -> dict[str, Any] | None:
    """Return one skill's full record (plus content), or ``None``.

    Resolution order is: exact command/name on an effective definition, then
    display name/alias, then a shadowed definition when *include_shadowed* is
    true (so the operator can compare an override with what it replaced).
    """
    root = Path(project_root).expanduser().resolve()
    inventory = build_skill_inventory(root, include_content=True)
    pools: list[tuple[bool, dict[str, Any]]] = [
        (True, row) for row in inventory["skills"]
    ]
    if include_shadowed:
        pools.extend((False, row) for row in inventory["shadowed"])

    target = name.strip()
    folded = target.casefold()
    candidates: list[tuple[int, bool, dict[str, Any]]] = []
    for effective, row in pools:
        score = 0
        keys = [
            row.get("command_name", ""),
            row.get("name", ""),
            row.get("display_name", ""),
            *row.get("aliases", []),
        ]
        for index, key in enumerate(keys):
            if not key:
                continue
            if key == target:
                score = 100 - index
                break
            if str(key).casefold() == folded:
                score = max(score, 80 - index)
        # The invocation form /name is accepted as a convenience.
        if not score and target.startswith("/") and row.get("command_name") == target[1:]:
            score = 90
        if score:
            candidates.append((score, effective, row))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, effective, chosen = candidates[0]
    detail = dict(chosen)
    detail["content"] = str(chosen.get("content", ""))
    detail["content_truncated"] = bool(chosen.get("content_truncated", False))
    detail["content_chars"] = int(chosen.get("content_chars", len(detail["content"])))
    detail["effective"] = effective
    detail["problems"] = [
        problem
        for problem in inventory["problems"] + inventory["warnings"]
        if problem.get("path") and problem.get("path") == chosen.get("path")
    ]
    return detail


def suggest_skill_names(project_root: str | Path, name: str, *, limit: int = 5) -> list[str]:
    """Close matches for a mistyped skill name (CLI typo tolerance)."""
    import difflib

    inventory = build_skill_inventory(project_root)
    names: list[str] = []
    for row in inventory["skills"] + inventory["shadowed"]:
        for key in (row.get("command_name"), row.get("name")):
            if key and key not in names:
                names.append(key)
    return difflib.get_close_matches(name, names, n=limit, cutoff=0.5)


def render_skill_inventory(
    inventory: dict[str, Any], *, limit: int = 100, show_shadowed: bool = True
) -> str:
    """Render the inventory as human-readable terminal text."""
    summary = inventory.get("summary") or {}
    lines = [
        f"Skills — {inventory.get('project_root', '')}",
        (
            f"effective: {summary.get('effective', 0)} · available: {summary.get('available', 0)} · "
            f"shadowed: {summary.get('shadowed', 0)} · conflicts: {summary.get('conflicts', 0)} · "
            f"problems: {summary.get('problems', 0)} · warnings: {summary.get('warnings', 0)}"
        ),
    ]
    by_source = summary.get("by_source") or {}
    if by_source:
        lines.append(
            "by source: "
            + " · ".join(
                f"{_source_label(source)} {count}" for source, count in sorted(by_source.items())
            )
        )

    def block(title: str, rows: list[dict[str, Any]], formatter: Any) -> None:
        if not rows:
            return
        lines.append("")
        lines.append(f"{title} ({len(rows)}):")
        for row in rows:
            lines.append(f"  {formatter(row)}")

    block(
        "Problems",
        inventory.get("problems") or [],
        lambda row: (
            f"[{row.get('kind')}] {row.get('name')}: {row.get('detail')}\n"
            f"    path: {row.get('path') or '(unknown)'}\n"
            f"    remedy: {row.get('remedy')}"
        ),
    )
    block(
        "Warnings",
        inventory.get("warnings") or [],
        lambda row: (
            f"[{row.get('kind')}] {row.get('name')}: {row.get('detail')}\n"
            f"    remedy: {row.get('remedy')}"
        ),
    )
    block(
        "Conflicts",
        inventory.get("conflicts") or [],
        lambda row: (
            f"{row.get('key')}: {row['winner'].get('name')} "
            f"[{row['winner'].get('source_label')}] wins over "
            f"{row['loser'].get('name')} [{row['loser'].get('source_label')}]"
        ),
    )

    skills = inventory.get("skills") or []
    lines.append("")
    lines.append(f"Skills ({len(skills)}):")
    if not skills:
        lines.append("  (none matched)")
    for row in skills[:limit]:
        flags = []
        if not row.get("model_available"):
            flags.append("仅手动")
        if not row.get("user_invocable"):
            flags.append("仅模型")
        if row.get("primary_available") is False:
            flags.append("仅别名可达")
        suffix = f" [{', '.join(flags)}]" if flags else ""
        invocation = row.get("invocation") or "(无 /命令)"
        lines.append(
            f"  {row.get('command_name') or row.get('name')} [{row.get('source_label')}]"
            f"{suffix} · {invocation}"
        )
        if row.get("description"):
            lines.append(f"    {row.get('description')}")
    if len(skills) > limit:
        lines.append(f"  … 还有 {len(skills) - limit} 条（--limit 调整）")

    shadowed = inventory.get("shadowed") or []
    if shadowed and show_shadowed:
        lines.append("")
        lines.append(
            f"Shadowed ({len(shadowed)}; `ih skills --all` / `ih skills show <name>` 查看被覆盖内容):"
        )
        for row in shadowed:
            winner = row.get("shadowed_by") or {}
            lines.append(
                f"  {row.get('command_name') or row.get('name')} [{row.get('source_label')}] "
                f"← {winner.get('name')} [{winner.get('source_label')}]"
            )
    return "\n".join(lines)


def _settings_for_scan() -> Settings:
    try:
        return load_settings()
    except Exception:  # noqa: BLE001 - inventory must survive a broken settings file
        return Settings()


__all__ = [
    "MAX_CONTENT_CHARS",
    "build_skill_inventory",
    "read_skill",
    "render_skill_inventory",
    "suggest_skill_names",
]
