"""Personalization workbench: inspect and prune auto-learned local rules.

The engine extracts environment facts from conversation history (SSH hosts,
data paths, API endpoints, Python environments, ...) and injects the rendered
rules into **every** system prompt. Before this module the store lived in an
undocumented ``~/.iterate-harness/local_rules`` directory: a wrong fact (an IP
that matched a version string, a path from a different project) silently
steered every future session and there was no CLI or console surface to see,
export, remove, or clear it.

:func:`build_personalization_inventory` is read-only and never creates the
store. It returns one normalized, JSON-ready model shared by the CLI and the
WebUI page. :func:`render_personalization_summary` and
:func:`personalization_to_markdown` are the two text renderings used by
``ih personalization list`` / ``export`` and pinned by tests so the CLI cannot
disagree with the page.
"""

from __future__ import annotations

import datetime
from typing import Any

from .extractor import facts_to_rules_markdown
from .rules import (
    facts_path,
    load_facts_with_problem,
    load_local_rules,
    rules_path,
)

UTC = datetime.timezone.utc

#: Human labels for the extractor's fact types. Unknown types fall back to a
#: title-cased form so a future extractor pattern still renders sensibly.
TYPE_LABELS: dict[str, str] = {
    "ssh_host": "SSH 主机",
    "ip_address": "服务器地址",
    "data_path": "数据路径",
    "conda_env": "Conda 环境",
    "python_env": "Python 版本",
    "api_endpoint": "API 端点",
    "env_var": "环境变量",
    "git_remote": "Git 仓库",
    "ray_cluster": "Ray 集群",
    "cron_schedule": "定时计划",
}


def _label_for(fact_type: str) -> str:
    return TYPE_LABELS.get(fact_type, fact_type.replace("_", " ").title())


def _problem(kind: str, detail: str, remedy: str) -> dict[str, str]:
    return {"kind": kind, "detail": detail, "remedy": remedy}


def _facts_problem_row(problem: str) -> dict[str, str]:
    """Classify a facts-store problem with a matching, non-destructive remedy.

    Three very different failures used to share one ``facts_json`` label and a
    "delete everything" remedy: unparsable JSON, a path occupied by a
    directory, and rows that were merely missing a key/value. Labeling the last
    two as corrupt JSON pushed users to erase recoverable facts, so each now
    gets its own kind and remedy.
    """
    if problem.startswith("skipped "):
        return _problem(
            "facts_rows",
            problem,
            "这些行缺少 key/value，已被忽略且不会注入提示词；在 facts.json 中"
            "删除这些行即可保留其余事实，或运行 `ih personalization clear --yes` 全部重建。",
        )
    if "not a regular file" in problem:
        return _problem(
            "facts_file",
            problem,
            "facts.json 的位置被目录或设备占用。先把它移走（例如 "
            "`mv ~/.iterate-harness/local_rules/facts.json "
            "~/.iterate-harness/local_rules/facts.json.bak`），再重新运行会话或本页；"
            "工作台不会删除非普通文件。",
        )
    return _problem(
        "facts_json",
        problem,
        "修复或删除 facts 文件后重新运行一次会话，或在工作台点「清空全部事实」；"
        "`ih personalization clear --yes` 也能恢复。",
    )


def build_personalization_inventory() -> dict[str, Any]:
    """Return the read-only local-rules inventory.

    A corrupt ``facts.json`` is reported in ``problems`` (with a copyable
    remedy) rather than raising; the page must be able to explain a broken
    store, not fail because of it. ``rules`` is the exact text injected into
    prompts, so "what is the model told?" is answered by the same file the
    runtime reads.
    """
    facts_data, facts_problem = load_facts_with_problem()
    raw_facts = facts_data.get("facts")
    facts = raw_facts if isinstance(raw_facts, list) else []

    problems: list[dict[str, str]] = []
    if facts_problem:
        problems.append(_facts_problem_row(facts_problem))

    rules = load_local_rules()
    rules_file = rules_path()
    store_dir = rules_file.parent
    if (store_dir.exists() or store_dir.is_symlink()) and not store_dir.is_dir():
        problems.append(
            _problem(
                "rules_dir",
                f"规则目录不是目录：{store_dir}",
                f"先把 {store_dir} 移走（例如 `mv {store_dir} {store_dir}.bak`），"
                f"再重新运行一次会话；工作台不会删除它。",
            )
        )
    rules_non_regular = (rules_file.exists() or rules_file.is_symlink()) and not rules_file.is_file()
    if rules_non_regular:
        problems.append(
            _problem(
                "rules_md",
                f"规则文件不是普通文件：{rules_file}",
                f"先把 {rules_file} 移走（例如 `mv {rules_file} {rules_file}.bak`），"
                f"再重新运行一次会话以重建；工作台不会删除非普通文件。",
            )
        )

    # A stale rules.md means the injected text no longer matches facts.json
    # (hand-edited, or written by an older build). The workbench can repair it
    # by removing/re-adding a fact; surface it instead of letting the model
    # read text the store does not agree with.
    if facts:
        generated = facts_to_rules_markdown(facts).strip()
        if generated and not rules_non_regular and rules.strip() != generated:
            problems.append(
                _problem(
                    "rules_stale",
                    "rules.md 与 facts.json 不一致；提示词注入的是 rules.md 的旧内容。",
                    "在工作台删除任意一条事实（会自动重建 rules.md），或运行 "
                    "`ih personalization clear --yes` 后重新积累。",
                )
            )

    by_type: dict[str, int] = {}
    for fact in facts:
        fact_type = str(fact.get("type") or "unknown")
        by_type[fact_type] = by_type.get(fact_type, 0) + 1
    type_rows = [
        {"type": key, "label": _label_for(key), "count": count}
        for key, count in sorted(by_type.items(), key=lambda item: (-item[1], item[0]))
    ]

    sorted_facts = sorted(
        facts,
        key=lambda fact: (str(fact.get("type") or ""), str(fact.get("value") or "")),
    )

    exists = facts_path().exists() or rules_file.exists()
    facts_file_exists = facts_path().exists()
    summary = {
        "count": len(sorted_facts),
        "types": len(type_rows),
        "injected": bool(rules.strip()),
        "rules_chars": len(rules),
        "problems": len(problems),
        "exists": exists,
    }
    return {
        "generated_at": datetime.datetime.now(UTC).isoformat(),
        "rules_path": str(rules_file),
        "facts_path": str(facts_path()),
        "exists": exists,
        "facts_file_exists": facts_file_exists,
        "rules": rules,
        "rules_chars": len(rules),
        "injected": bool(rules.strip()),
        "facts": sorted_facts,
        "by_type": type_rows,
        "last_updated": facts_data.get("last_updated"),
        "problems": problems,
        "summary": summary,
    }


def render_personalization_summary(inventory: dict[str, Any], *, show_rules: bool = False) -> str:
    """Render the inventory for a terminal (copyable, no wide tables)."""
    summary = inventory.get("summary") or {}
    lines = ["本地环境规则（自动从历史会话学习，并注入每次提示词）"]
    lines.append(f"事实文件: {inventory.get('facts_path', '')}")
    lines.append(f"规则文件: {inventory.get('rules_path', '')}")
    injected = "是" if inventory.get("injected") else "否"
    lines.append(
        f"注入提示词: {injected}"
        f"（{int(inventory.get('rules_chars') or 0)} 字符）"
    )
    lines.append(
        f"事实数量: {int(summary.get('count') or 0)}"
        f"（{int(summary.get('types') or 0)} 类）"
    )
    last_updated = inventory.get("last_updated")
    if isinstance(last_updated, str) and last_updated:
        lines.append(f"最近更新: {last_updated}")

    facts = inventory.get("facts") or []
    if facts:
        lines.append("")
        lines.append("已学习的事实：")
        for fact in facts:
            fact_type = str(fact.get("type") or "unknown")
            label = str(fact.get("label") or _label_for(fact_type))
            confidence = fact.get("confidence")
            try:
                confidence_text = f"{float(confidence):.2f}"
            except (TypeError, ValueError):
                confidence_text = "0.00"
            lines.append(
                f"- [{fact_type}] {label}: {fact.get('value', '')} "
                f"(置信度 {confidence_text})"
            )
            lines.append(f"  key: {fact.get('key', '')}")
    else:
        lines.append("")
        lines.append("尚未学习到任何环境事实。正常使用会话后会自动积累。")

    problems = inventory.get("problems") or []
    if problems:
        lines.append("")
        lines.append("需要处理的问题：")
        for problem in problems:
            lines.append(f"- [{problem.get('kind', 'problem')}] {problem.get('detail', '')}")
            remedy = str(problem.get("remedy") or "")
            if remedy:
                lines.append(f"  修复: {remedy}")

    if show_rules:
        lines.append("")
        lines.append("当前注入的规则文本：")
        rules = str(inventory.get("rules") or "")
        lines.append(rules if rules else "(空)")
    return "\n".join(lines)


def _markdown_cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def personalization_to_markdown(inventory: dict[str, Any]) -> str:
    """Render the inventory as a portable Markdown document."""
    summary = inventory.get("summary") or {}
    lines = [
        "# 本地环境规则 / Local Environment Rules",
        "",
        f"- 事实文件：`{inventory.get('facts_path', '')}`",
        f"- 规则文件：`{inventory.get('rules_path', '')}`",
        f"- 注入提示词：{'是' if inventory.get('injected') else '否'}"
        f"（{int(inventory.get('rules_chars') or 0)} 字符）",
        f"- 事实数量：{int(summary.get('count') or 0)}",
    ]
    last_updated = inventory.get("last_updated")
    if isinstance(last_updated, str) and last_updated:
        lines.append(f"- 最近更新：{last_updated}")
    lines.append("")

    facts = inventory.get("facts") or []
    lines.append("## 事实")
    lines.append("")
    if facts:
        lines.append("| 类型 | 标签 | 值 | 置信度 |")
        lines.append("| --- | --- | --- | --- |")
        for fact in facts:
            confidence = fact.get("confidence")
            try:
                confidence_text = f"{float(confidence):.2f}"
            except (TypeError, ValueError):
                confidence_text = "0.00"
            lines.append(
                "| "
                + " | ".join(
                    [
                        _markdown_cell(fact.get("type", "")),
                        _markdown_cell(fact.get("label", "")),
                        _markdown_cell(fact.get("value", "")),
                        confidence_text,
                    ]
                )
                + " |"
            )
    else:
        lines.append("_尚未学习到任何环境事实。_")
    lines.append("")

    problems = inventory.get("problems") or []
    if problems:
        lines.append("## 问题")
        lines.append("")
        for problem in problems:
            lines.append(
                f"- **{_markdown_cell(problem.get('kind', 'problem'))}**："
                f"{_markdown_cell(problem.get('detail', ''))}"
            )
            remedy = str(problem.get("remedy") or "")
            if remedy:
                lines.append(f"  - 修复：{_markdown_cell(remedy)}")
        lines.append("")

    rules = str(inventory.get("rules") or "")
    lines.append("## 注入的规则文本")
    lines.append("")
    if rules:
        lines.append("```markdown")
        lines.append(rules)
        lines.append("```")
    else:
        lines.append("_当前没有规则会被注入。_")
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "TYPE_LABELS",
    "build_personalization_inventory",
    "personalization_to_markdown",
    "render_personalization_summary",
]
