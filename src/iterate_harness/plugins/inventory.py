"""Read-only plugin workbench (``ih plugins`` + ``GET /api/v1/plugins``).

Plugins are the harness's richest extension surface — one directory can add
skills, slash commands, subagents, tools, lifecycle hooks and MCP servers — but
before this module the only way to see them was a single count in
``ih capabilities`` (``plugins: 0 (0 enabled)``) or a log line emitted during a
run. That left every question an operator actually has unanswered:

* is my plugin discovered at all, or is it sitting in the project directory
  while ``allow_project_plugins`` is false?
* did it load, or did one invalid ``plugin.json`` make it disappear with no
  trace in the console?
* which skills/commands/agents/hooks/MCP servers does it contribute, and which
  of those are inactive because the plugin is disabled?
* does a plugin skill shadow a bundled skill (and therefore change review
  behaviour) without anyone noticing?
* is there a directory under the plugin root that *looks* like a plugin but has
  no manifest (the usual "I copied the repo one level too deep" mistake)?

:func:`build_plugin_inventory` answers those by reading the same manifests,
the same discovery roots and the same loader the runtime uses, and returns one
normalized, JSON-ready model for the CLI, ``ih doctor`` and the WebUI page. It
is read-only: no plugin code is imported unless the runtime loader would import
it for an enabled plugin's tools, no hook is executed, no MCP server is started
and no directory is created.
"""

from __future__ import annotations

import datetime
import difflib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from ..config.settings import Settings, load_settings
from ..mcp.inventory import mcp_transport_preview
from ..skills.bundled import get_bundled_skills
from ..skills.loader import load_user_skills
from .loader import (
    _find_manifest,
    get_project_plugins_dir,
    load_plugin,
    read_plugin_manifest,
    resolve_user_plugins_dir,
)
from .types import LoadedPlugin

UTC = datetime.timezone.utc

#: Source labels used consistently by the CLI, the page and the JSON output.
SOURCE_LABELS = {
    "user": "用户",
    "project": "项目",
    "extra": "额外目录",
}

#: Files whose presence suggests a directory was meant to be a plugin. Used
#: only to explain a missing manifest, never to load anything.
_PLUGIN_HINTS = ("SKILL.md", "skills", "commands", "agents", "tools", "hooks.json", "mcp.json")


@dataclass
class _Candidate:
    directory: Path
    source: str
    root: Path


@dataclass
class _Scan:
    candidates: list[_Candidate] = field(default_factory=list)
    orphans: list[dict[str, str]] = field(default_factory=list)
    root_problems: list[dict[str, str]] = field(default_factory=list)


def _problem(
    kind: str,
    target: str,
    detail: str,
    remedy: str,
    *,
    severity: str = "error",
    path: str = "",
) -> dict[str, str]:
    return {
        "kind": kind,
        "target": target,
        "detail": detail,
        "remedy": remedy,
        "severity": severity,
        "path": path,
    }


def _tilde(path: Path) -> str:
    """Shorten the home directory so paths stay readable in a terminal."""
    try:
        home = Path.home().resolve()
        resolved = path.resolve()
        relative = resolved.relative_to(home)
    except (OSError, ValueError):
        return str(path)
    return "~" + ("" if str(relative) == "." else f"/{relative}")


def _roots(
    settings: Settings,
    project_root: Path,
    extra_roots: Iterable[str | Path] | None = None,
) -> list[tuple[Path, str]]:
    roots: list[tuple[Path, str]] = [(resolve_user_plugins_dir(), "user")]
    if settings.allow_project_plugins:
        roots.append((get_project_plugins_dir(project_root), "project"))
    if extra_roots:
        for root in extra_roots:
            roots.append((Path(root).expanduser().resolve(), "extra"))
    return roots


def _looks_like_plugin(directory: Path) -> bool:
    if _find_manifest(directory) is not None:
        return True
    return any((directory / hint).exists() for hint in _PLUGIN_HINTS)


def _scan_roots(
    settings: Settings,
    project_root: Path,
    extra_roots: Iterable[str | Path] | None = None,
    *,
    include_blocked_project: bool = True,
) -> _Scan:
    """Discover candidates, including project plugins the loader would skip.

    ``include_blocked_project`` is what makes the page able to explain the
    most common "my plugin does nothing" case: a project plugin is present on
    disk but ``allow_project_plugins`` is false, so the runtime never even
    looks at it.
    """
    scan = _Scan()
    roots = _roots(settings, project_root, extra_roots)
    if include_blocked_project and not settings.allow_project_plugins:
        blocked = get_project_plugins_dir(project_root)
        if blocked.is_dir():
            roots.append((blocked, "project-blocked"))

    for root, source in roots:
        normalized_source = "project" if source == "project-blocked" else source
        if not root.exists():
            continue
        if not root.is_dir():
            scan.root_problems.append(
                _problem(
                    "root_not_directory",
                    _tilde(root),
                    f"插件根路径被非目录占用，无法扫描（{source}）。",
                    "把这个文件移走或改名，再重新打开插件工作台。",
                    path=_tilde(root),
                )
            )
            continue
        try:
            children = sorted(root.iterdir())
        except OSError as exc:
            scan.root_problems.append(
                _problem(
                    "root_unreadable",
                    _tilde(root),
                    f"插件根目录不可读：{exc}",
                    "检查目录权限（chmod u+rx）后重试。",
                    path=_tilde(root),
                )
            )
            continue
        for child in children:
            if not child.is_dir():
                continue
            if _find_manifest(child) is not None:
                scan.candidates.append(
                    _Candidate(directory=child, source=normalized_source, root=root)
                )
            elif _looks_like_plugin(child) and not child.name.startswith("."):
                scan.orphans.append(
                    _problem(
                        "missing_manifest",
                        child.name,
                        f"{_tilde(child)} 看起来是插件目录（含技能/命令/钩子文件），但没有 plugin.json，运行时不会加载它。",
                        "在该目录里补一个 plugin.json（至少 `{\"name\": \"...\"}`），或确认是否把仓库内容多套了一层目录。",
                        severity="warning",
                        path=_tilde(child),
                    )
                )
    return scan


def _enabled_state(
    settings: Settings,
    plugin: LoadedPlugin,
    source: str,
) -> tuple[bool, str]:
    if source == "project" and not settings.allow_project_plugins:
        return False, "项目插件默认禁用：settings.json 中 allow_project_plugins=false"
    if plugin.manifest.name in settings.enabled_plugins:
        value = settings.enabled_plugins[plugin.manifest.name]
        return value, (
            "由 settings.enabled_plugins 显式启用"
            if value
            else "由 settings.enabled_plugins 显式停用"
        )
    if plugin.enabled:
        return True, "按 manifest.enabled_by_default 启用"
    return False, "manifest.enabled_by_default=false"


def _contribution_rows(plugin: LoadedPlugin) -> dict[str, list[dict[str, str]]]:
    skills = [
        {
            "kind": "skill",
            "name": skill.name,
            "description": skill.description,
            "detail": skill.command_name or skill.name,
            "path": skill.path or "",
        }
        for skill in plugin.skills
    ]
    commands = [
        {
            "kind": "command",
            "name": command.name,
            "description": command.description,
            "detail": command.argument_hint or "",
            "path": command.path or "",
        }
        for command in plugin.commands
    ]
    agents = [
        {
            "kind": "agent",
            "name": agent.name,
            "description": agent.description,
            "detail": agent.model or agent.subagent_type or "",
            "path": agent.base_dir or agent.filename or "",
        }
        for agent in plugin.agents
    ]
    tools = [
        {
            "kind": "tool",
            "name": tool.name,
            "description": getattr(tool, "description", "") or "",
            "detail": type(tool).__name__,
            "path": "",
        }
        for tool in plugin.tools
    ]
    hooks: list[dict[str, str]] = []
    for event, definitions in sorted(plugin.hooks.items()):
        for definition in definitions:
            detail = getattr(definition, "command", "") or getattr(definition, "url", "")
            if not detail:
                prompt = getattr(definition, "prompt", "")
                detail = prompt[:120] if isinstance(prompt, str) else ""
            hooks.append(
                {
                    "kind": "hook",
                    "name": event,
                    "description": getattr(definition, "type", "command"),
                    "detail": detail,
                    "path": "",
                }
            )
    mcp_servers = []
    for name, config in sorted(plugin.mcp_servers.items()):
        preview = mcp_transport_preview(config)
        mcp_servers.append(
            {
                "kind": "mcp",
                "name": name,
                "description": preview.get("transport", ""),
                "detail": preview.get("target", ""),
                "path": "",
            }
        )
    return {
        "skills": skills,
        "commands": commands,
        "agents": agents,
        "tools": tools,
        "hooks": hooks,
        "mcp_servers": mcp_servers,
    }


def _scan_skill_files(plugin: LoadedPlugin) -> list[dict[str, str]]:
    """Report SKILL.md files that exist but cannot be read as UTF-8 text."""
    root = Path(plugin.path) / plugin.manifest.skills_dir
    if not root.is_dir():
        return []
    problems: list[dict[str, str]] = []
    for path in sorted(root.rglob("SKILL.md")):
        try:
            path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            problems.append(
                _problem(
                    "unreadable_skill",
                    plugin.manifest.name,
                    f"技能文件无法按 UTF-8 读取，运行时已跳过：{_tilde(path)}（{exc.__class__.__name__}）",
                    "把该 SKILL.md 保存为 UTF-8 文本并确保可读；或删除/移走这个文件。",
                    path=_tilde(path),
                )
            )
    return problems


def _scan_json_file(
    path: Path,
    *,
    kind: str,
    plugin_name: str,
) -> list[dict[str, str]]:
    if not path.exists() or not path.is_file():
        return []
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [
            _problem(
                kind,
                plugin_name,
                f"{_tilde(path)} 不是可解析的 JSON，运行时已跳过其中全部条目（{exc.__class__.__name__}）。",
                "修正 JSON 语法（常见原因：尾随逗号、单引号、注释）；改好后重新加载页面即可。",
                path=_tilde(path),
            )
        ]
    return []


def _plugin_problems(
    plugin: LoadedPlugin,
    source: str,
    enabled: bool,
) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    if source == "project" and not enabled:
        problems.append(
            _problem(
                "project_plugins_blocked",
                plugin.manifest.name,
                "插件位于项目目录，但 settings.json 的 allow_project_plugins=false，运行时会完全忽略它。",
                "信任该工作区后把 `allow_project_plugins` 设为 true；否则把它安装到用户目录（`ih plugins install <路径>`）。",
                severity="warning",
                path=_tilde(Path(plugin.path)),
            )
        )
    if enabled:
        totals = sum(
            len(value)
            for value in (
                plugin.skills,
                plugin.commands,
                plugin.agents,
                plugin.tools,
                plugin.hooks,
                plugin.mcp_servers,
            )
        )
        if totals == 0:
            problems.append(
                _problem(
                    "no_contributions",
                    plugin.manifest.name,
                    "插件已启用，但没有发现技能、命令、agent、工具、钩子或 MCP 服务器。",
                    "检查 plugin.json 的 skills_dir / commands / agents / hooks_file / mcp_file 是否指向真实存在的文件或目录。",
                    severity="warning",
                    path=_tilde(Path(plugin.path)),
                )
            )
    problems.extend(_scan_skill_files(plugin))
    hooks_file = Path(plugin.path) / plugin.manifest.hooks_file
    problems.extend(_scan_json_file(hooks_file, kind="invalid_hooks_json", plugin_name=plugin.manifest.name))
    structured_hooks = Path(plugin.path) / "hooks" / "hooks.json"
    if structured_hooks != hooks_file:
        problems.extend(
            _scan_json_file(structured_hooks, kind="invalid_hooks_json", plugin_name=plugin.manifest.name)
        )
    mcp_file = Path(plugin.path) / plugin.manifest.mcp_file
    problems.extend(_scan_json_file(mcp_file, kind="invalid_mcp_json", plugin_name=plugin.manifest.name))
    dot_mcp = Path(plugin.path) / ".mcp.json"
    if dot_mcp != mcp_file:
        problems.extend(_scan_json_file(dot_mcp, kind="invalid_mcp_json", plugin_name=plugin.manifest.name))
    return problems


def _skill_key(skill: object) -> str:
    return str(getattr(skill, "command_name", "") or getattr(skill, "name", "") or "")


def _row_for_plugin(
    plugin: LoadedPlugin,
    candidate: _Candidate,
    settings: Settings,
) -> dict[str, Any]:
    enabled, enabled_reason = _enabled_state(settings, plugin, candidate.source)
    contributions = _contribution_rows(plugin)
    return {
        "name": plugin.manifest.name,
        "directory": candidate.directory.name,
        "version": plugin.manifest.version,
        "description": plugin.manifest.description,
        "path": _tilde(candidate.directory),
        "source": candidate.source,
        "source_label": "项目（被设置禁用）"
        if candidate.source == "project" and not enabled
        else SOURCE_LABELS.get(candidate.source, candidate.source),
        "enabled": enabled,
        "enabled_reason": enabled_reason,
        "installed": candidate.source == "user",
        "manifest_path": _tilde(_find_manifest(candidate.directory) or candidate.directory),
        "load_error": "",
        "contributions": contributions,
        "counts": {key: len(value) for key, value in contributions.items()},
        "problems": _plugin_problems(plugin, candidate.source, enabled),
        "shadowed_skills": [],
    }


def build_plugin_inventory(
    settings: Settings | None = None,
    project_root: str | Path | None = None,
    *,
    query: str = "",
    source: str = "",
    extra_roots: Iterable[str | Path] | None = None,
) -> dict[str, Any]:
    """Build the normalized plugin inventory.

    Discovery is read-only and never raises for one bad plugin: an invalid
    manifest becomes a row with ``load_error`` plus an executable remedy.
    ``query`` matches name, description, path and contribution names;
    ``source`` filters ``user`` / ``project`` / ``extra`` (``invalid`` selects
    plugins whose manifest failed to parse).
    """
    resolved = settings or load_settings()
    root = Path(project_root or Path.cwd()).expanduser().resolve()
    scan = _scan_roots(resolved, root, extra_roots)

    rows: list[dict[str, Any]] = []
    problems: list[dict[str, str]] = list(scan.root_problems)
    warnings: list[dict[str, str]] = list(scan.orphans)
    by_name: dict[str, dict[str, Any]] = {}

    for candidate in scan.candidates:
        row: dict[str, Any]
        manifest, manifest_problem, manifest_path = read_plugin_manifest(candidate.directory)
        if manifest is None:
            row = {
                "name": candidate.directory.name,
                "directory": candidate.directory.name,
                "version": "",
                "description": "",
                "path": _tilde(candidate.directory),
                "source": candidate.source,
                "source_label": SOURCE_LABELS.get(candidate.source, candidate.source),
                "enabled": False,
                "enabled_reason": "manifest 无法解析，运行时跳过",
                "installed": candidate.source == "user",
                "manifest_path": _tilde(manifest_path or candidate.directory),
                "load_error": manifest_problem,
                "contributions": {
                    key: [] for key in ("skills", "commands", "agents", "tools", "hooks", "mcp_servers")
                },
                "counts": {key: 0 for key in ("skills", "commands", "agents", "tools", "hooks", "mcp_servers")},
                "problems": [
                    _problem(
                        "invalid_manifest",
                        candidate.directory.name,
                        f"plugin.json 无法加载：{manifest_problem}",
                        "修正 plugin.json 的 JSON 语法与字段（至少需要 name），保存后刷新；运行时目前完全跳过该插件。",
                        path=_tilde(manifest_path or candidate.directory),
                    )
                ],
                "shadowed_skills": [],
            }
        else:
            try:
                plugin = load_plugin(candidate.directory, resolved.enabled_plugins)
            except Exception as exc:  # noqa: BLE001 - one plugin must not hide the rest
                plugin = None
                manifest_problem = f"{type(exc).__name__}: {exc}"
            if plugin is None:
                row = {
                    "name": manifest.name,
                    "directory": candidate.directory.name,
                    "version": manifest.version,
                    "description": manifest.description,
                    "path": _tilde(candidate.directory),
                    "source": candidate.source,
                    "source_label": SOURCE_LABELS.get(candidate.source, candidate.source),
                    "enabled": False,
                    "enabled_reason": "加载失败，运行时跳过",
                    "installed": candidate.source == "user",
                    "manifest_path": _tilde(manifest_path or candidate.directory),
                    "load_error": manifest_problem or "plugin loader returned no plugin",
                    "contributions": {
                        key: []
                        for key in ("skills", "commands", "agents", "tools", "hooks", "mcp_servers")
                    },
                    "counts": {
                        key: 0
                        for key in ("skills", "commands", "agents", "tools", "hooks", "mcp_servers")
                    },
                    "problems": [
                        _problem(
                            "load_error",
                            manifest.name,
                            f"插件加载失败：{manifest_problem}",
                            "查看 plugin.json 引用的文件（技能目录、hooks、MCP 配置）是否存在且可读，修正后重试。",
                            path=_tilde(candidate.directory),
                        )
                    ],
                    "shadowed_skills": [],
                }
            else:
                row = _row_for_plugin(plugin, candidate, resolved)

        previous = by_name.get(row["name"])
        if previous is not None:
            warning = _problem(
                "duplicate_name",
                row["name"],
                f"两个插件声明了同一个名字：{previous['path']} 与 {row['path']}；技能/命令都会带命名空间，但 enabled_plugins 只能同时作用于两者。",
                "把其中一个插件改名，或删除/停用一个重复项。",
                severity="warning",
            )
            previous["problems"].append(warning)
            row["problems"].append(warning)
        else:
            by_name[row["name"]] = row

        problems.extend(p for p in row["problems"] if p.get("severity") == "error")
        warnings.extend(p for p in row["problems"] if p.get("severity") == "warning")
        rows.append(row)

    _mark_shadows(rows)
    for row in rows:
        for shadow in row["shadowed_skills"]:
            warnings.append(
                _problem(
                    "shadowed_skill",
                    row["name"],
                    shadow["detail"],
                    "这是有意覆盖时无需处理；否则重命名插件技能命令，或停用该插件以保留内置行为。",
                    severity="warning",
                    path=row["path"],
                )
            )
    problems = _dedupe(problems)
    warnings = _dedupe(warnings)

    filtered = _filter_rows(rows, query=query, source=source)
    summary = {
        "discovered": len(rows),
        "loaded": sum(1 for row in rows if not row["load_error"]),
        "enabled": sum(1 for row in rows if row["enabled"]),
        "disabled": sum(1 for row in rows if not row["enabled"]),
        "invalid": sum(1 for row in rows if row["load_error"]),
        "installed": sum(1 for row in rows if row["installed"]),
        "skills": sum(row["counts"]["skills"] for row in rows if row["enabled"]),
        "commands": sum(row["counts"]["commands"] for row in rows if row["enabled"]),
        "agents": sum(row["counts"]["agents"] for row in rows if row["enabled"]),
        "tools": sum(row["counts"]["tools"] for row in rows if row["enabled"]),
        "hooks": sum(row["counts"]["hooks"] for row in rows if row["enabled"]),
        "mcp_servers": sum(row["counts"]["mcp_servers"] for row in rows if row["enabled"]),
        "problems": len(problems),
        "warnings": len(warnings),
    }

    search_paths = [
        {
            "path": _tilde(resolve_user_plugins_dir()),
            "source": "user",
            "source_label": SOURCE_LABELS["user"],
            "exists": resolve_user_plugins_dir().is_dir(),
            "active": True,
            "note": "",
        },
        {
            "path": _tilde(get_project_plugins_dir(root)),
            "source": "project",
            "source_label": SOURCE_LABELS["project"],
            "exists": get_project_plugins_dir(root).is_dir(),
            "active": bool(resolved.allow_project_plugins),
            "note": ""
            if resolved.allow_project_plugins
            else "allow_project_plugins=false：项目插件不会被加载",
        },
    ]
    if extra_roots:
        for extra in extra_roots:
            path = Path(extra).expanduser().resolve()
            search_paths.append(
                {
                    "path": _tilde(path),
                    "source": "extra",
                    "source_label": SOURCE_LABELS["extra"],
                    "exists": path.is_dir(),
                    "active": True,
                    "note": "",
                }
            )

    return {
        "project_root": str(root),
        "generated_at": datetime.datetime.now(UTC).isoformat(),
        "query": query,
        "source": source,
        "allow_project_plugins": bool(resolved.allow_project_plugins),
        "search_paths": search_paths,
        "summary": summary,
        "plugins": filtered,
        "problems": problems,
        "warnings": warnings,
        "notes": _notes(rows, resolved, problems, warnings),
    }


def _dedupe(entries: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[str, str, str]] = set()
    result: list[dict[str, str]] = []
    for entry in entries:
        key = (entry.get("kind", ""), entry.get("target", ""), entry.get("detail", ""))
        if key in seen:
            continue
        seen.add(key)
        result.append(entry)
    return result


def _mark_shadows(
    rows: list[dict[str, Any]],
) -> None:
    """Mark plugin skills that replace a bundled or user skill.

    Plugin skills load last, so an equal command key silently takes over. This
    is legitimate (that is how overrides work) but it changes review behaviour,
    so the workbench names both sides instead of leaving it to chance.
    """
    builtin_keys = {_skill_key(skill) for skill in get_bundled_skills() if _skill_key(skill)}
    try:
        user_keys = {_skill_key(skill) for skill in load_user_skills() if _skill_key(skill)}
    except Exception:  # noqa: BLE001 - an unreadable user skill dir is reported by `ih skills`
        user_keys = set()
    owner: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not row["enabled"]:
            continue
        for skill in row["contributions"]["skills"]:
            key = skill.get("detail") or skill.get("name") or ""
            if not key:
                continue
            if key in builtin_keys:
                row["shadowed_skills"].append(
                    {
                        "key": key,
                        "kind": "bundled",
                        "detail": f"覆盖内置技能 {key}（插件层最后加载，内置定义在本项目不再生效）",
                    }
                )
            elif key in user_keys:
                row["shadowed_skills"].append(
                    {
                        "key": key,
                        "kind": "user",
                        "detail": f"覆盖用户技能 {key}（插件层最后加载）",
                    }
                )
            else:
                earlier = owner.get(key)
                if earlier is not None and earlier["name"] != row["name"]:
                    row["shadowed_skills"].append(
                        {
                            "key": key,
                            "kind": "plugin",
                            "detail": f"插件 {row['name']} 的技能命令 {key} 与插件 {earlier['name']} 重名，后加载的会覆盖前者",
                        }
                    )
            owner.setdefault(key, row)


def _filter_rows(
    rows: list[dict[str, Any]],
    *,
    query: str,
    source: str,
) -> list[dict[str, Any]]:
    needle = query.strip().lower()
    wanted_source = source.strip().lower()
    result: list[dict[str, Any]] = []
    for row in rows:
        if wanted_source == "invalid":
            if not row["load_error"]:
                continue
        elif wanted_source and row["source"] != wanted_source:
            continue
        if not needle:
            result.append(row)
            continue
        haystack = " ".join(
            [
                row.get("name", ""),
                row.get("directory", ""),
                row.get("description", ""),
                row.get("path", ""),
                *(
                    f"{item.get('name', '')} {item.get('description', '')} {item.get('detail', '')}"
                    for items in row.get("contributions", {}).values()
                    for item in items
                ),
            ]
        ).lower()
        if needle in haystack:
            result.append(row)
    return result


def _notes(
    rows: list[dict[str, Any]],
    settings: Settings,
    problems: list[dict[str, str]],
    warnings: list[dict[str, str]],
) -> list[str]:
    notes: list[str] = []
    if not rows:
        notes.append(
            "还没有安装任何插件。用 `ih plugins install <目录>` 安装一个，"
            "或把插件放到 ~/.iterate-harness/plugins/<名称>/。"
        )
    blocked = [
        row
        for row in rows
        if row["source"] == "project" and not row["enabled"] and not settings.allow_project_plugins
    ]
    if blocked:
        notes.append(
            f"{len(blocked)} 个项目插件因 allow_project_plugins=false 不会加载；"
            "信任该工作区后可在 settings.json 打开，或改用用户级安装。"
        )
    if any(problem["kind"] == "missing_manifest" for problem in warnings):
        notes.append("存在缺少 plugin.json 的疑似插件目录；运行时不会加载它们（见下方警告）。")
    if not problems and not warnings and rows:
        notes.append("未发现插件问题。")
    return notes


def suggest_plugin_names(
    settings: Settings | None = None,
    project_root: str | Path | None = None,
    name: str = "",
    *,
    extra_roots: Iterable[str | Path] | None = None,
) -> list[str]:
    """Return close matches for a mistyped plugin name or directory."""
    inventory = build_plugin_inventory(settings, project_root, extra_roots=extra_roots)
    candidates: list[str] = []
    for row in inventory["plugins"]:
        for value in (row.get("name", ""), row.get("directory", "")):
            if value and value not in candidates:
                candidates.append(value)
    return difflib.get_close_matches(name, candidates, n=3, cutoff=0.5)


def get_plugin(
    settings: Settings | None = None,
    project_root: str | Path | None = None,
    name: str = "",
    *,
    extra_roots: Iterable[str | Path] | None = None,
) -> dict[str, Any] | None:
    """Return one plugin row by manifest name or directory name."""
    inventory = build_plugin_inventory(settings, project_root, extra_roots=extra_roots)
    plugins: list[dict[str, Any]] = inventory["plugins"]
    for row in plugins:
        if name in {row.get("name"), row.get("directory")}:
            return row
    return None


def render_plugin_inventory(inventory: dict[str, Any], *, limit: int = 100) -> str:
    """Render the inventory for the terminal (``ih plugins``)."""
    summary = inventory["summary"]
    lines = [
        f"Plugins — {inventory['project_root']}",
        f"插件 {summary['discovered']} · 启用 {summary['enabled']} · 停用 {summary['disabled']} · "
        f"无效 {summary['invalid']} · 贡献（启用项）：技能 {summary['skills']} / 命令 {summary['commands']} / "
        f"agent {summary['agents']} / 工具 {summary['tools']} / 钩子 {summary['hooks']} / MCP {summary['mcp_servers']}",
        "",
        "搜索路径:",
    ]
    for entry in inventory["search_paths"]:
        state = "存在" if entry["exists"] else "不存在"
        suffix = f" — {entry['note']}" if entry.get("note") else ""
        lines.append(f"  [{entry['source_label']}] {entry['path']}（{state}）{suffix}")

    rows = inventory["plugins"]
    if rows:
        lines.append("")
        lines.append("插件:")
        for row in rows[:limit]:
            badge = "enabled" if row["enabled"] else "disabled"
            lines.append(
                f"  {row['name']} {row['version'] or '(no version)'} [{row['source_label']}/{badge}] "
                f"{row['path']}"
            )
            if row["description"]:
                lines.append(f"    {row['description']}")
            counts = row["counts"]
            lines.append(
                "    贡献: "
                + ", ".join(
                    f"{label} {counts[key]}"
                    for key, label in (
                        ("skills", "技能"),
                        ("commands", "命令"),
                        ("agents", "agent"),
                        ("tools", "工具"),
                        ("hooks", "钩子"),
                        ("mcp_servers", "MCP"),
                    )
                )
            )
            if row["load_error"]:
                lines.append(f"    加载失败: {row['load_error']}")
            for shadow in row["shadowed_skills"]:
                lines.append(f"    覆盖: {shadow['detail']}")
        if len(rows) > limit:
            lines.append(f"  … 其余 {len(rows) - limit} 个插件已省略（--limit 调大或 --json）")

    for title, entries in (("问题", inventory["problems"]), ("警告", inventory["warnings"])):
        if not entries:
            continue
        lines.append("")
        lines.append(f"{title}:")
        for entry in entries:
            location = f"（{entry['path']}）" if entry.get("path") else ""
            lines.append(f"  [{entry['kind']}] {entry['target']}{location}: {entry['detail']}")
            lines.append(f"    修复: {entry['remedy']}")

    if inventory["notes"]:
        lines.append("")
        for note in inventory["notes"]:
            lines.append(f"· {note}")
    return "\n".join(lines)


__all__ = [
    "SOURCE_LABELS",
    "build_plugin_inventory",
    "get_plugin",
    "render_plugin_inventory",
    "suggest_plugin_names",
]
