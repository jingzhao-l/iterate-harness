"""CLI entry point using typer."""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
from contextlib import redirect_stderr
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from types import ModuleType
from typing import Any, Optional, Sequence

import typer

from iterate_harness import __version__
from iterate_harness.auth.manager import AuthManager
from iterate_harness.capabilities import (
    command_behavior as _dry_run_command_behavior,
    schema_argument_preview as _schema_argument_preview,
    validate_mcp_server as _validate_mcp_server,
)
from iterate_harness.config.settings import ProviderProfile
from iterate_harness.iterate.batch import DEFAULT_SCHEDULE_TIMEOUT_SECONDS
from iterate_harness.iterate.decision_log import DecisionLogEntry

log = logging.getLogger(__name__)

#: Set to "0" to disable the best-effort "new version available" hint on --version.
_UPDATE_CHECK_ENV_VAR = "ITERATE_HARNESS_UPDATE_CHECK"

_PREVIEW_STOPWORDS = {
    "a",
    "an",
    "and",
    "bug",
    "by",
    "fix",
    "for",
    "get",
    "help",
    "in",
    "of",
    "on",
    "or",
    "please",
    "show",
    "test",
    "that",
    "the",
    "this",
    "to",
    "with",
}


def _safe_short(text: str, *, limit: int = 140) -> str:
    normalized = " ".join(text.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[: limit - 3] + "..."


def _tokenize_preview_text(text: str) -> list[str]:
    lowered = text.lower()
    ascii_tokens = re.findall(r"[a-z0-9_/-]+", lowered)
    cjk_tokens = [char for char in lowered if "\u4e00" <= char <= "\u9fff"]
    seen: set[str] = set()
    ordered: list[str] = []
    for token in [*ascii_tokens, *cjk_tokens]:
        normalized = token.strip("-_/")
        if len(normalized) < 2 and normalized not in cjk_tokens:
            continue
        if normalized in _PREVIEW_STOPWORDS:
            continue
        if normalized and normalized not in seen:
            seen.add(normalized)
            ordered.append(normalized)
    return ordered


def _score_candidate_match(prompt: str, *fields: str) -> tuple[int, list[str]]:
    prompt_lower = prompt.lower()
    prompt_tokens = _tokenize_preview_text(prompt)
    haystack = " ".join(field.lower() for field in fields if field).strip()
    if not haystack:
        return 0, []

    score = 0
    reasons: list[str] = []
    for token in prompt_tokens:
        if token in haystack:
            score += max(2, min(len(token), 8))
            if len(reasons) < 3:
                reasons.append(token)
    primary_name = fields[0].lower() if fields and fields[0] else ""
    if primary_name and primary_name in prompt_lower:
        score += 10
        if fields[0] not in reasons:
            reasons.insert(0, fields[0])
    return score, reasons[:3]


def _candidate_entry(name: str, description: str, *, score: int, reasons: list[str]) -> dict[str, object]:
    return {
        "name": name,
        "description": description,
        "score": score,
        "reasons": reasons,
    }


def _entry_sort_key(entry: dict[str, object]) -> tuple[int, str]:
    """Sort matched candidates by descending score, then name."""
    raw_score = entry["score"]
    score = int(raw_score) if isinstance(raw_score, (int, str)) else 0
    return (-score, str(entry["name"]))


def _recommend_preview_candidates(
    prompt: str | None,
    *,
    skills: Sequence[object],
    tool_schemas: list[dict[str, object]],
    command_entries: list[dict[str, object]],
) -> dict[str, list[dict[str, object]]]:
    if not prompt:
        return {"skills": [], "tools": [], "commands": []}
    stripped = prompt.strip()
    if not stripped or stripped.startswith("/"):
        return {"skills": [], "tools": [], "commands": []}

    skill_matches: list[dict[str, object]] = []
    for skill in skills:
        score, reasons = _score_candidate_match(
            stripped,
            str(getattr(skill, "name", "")),
            str(getattr(skill, "description", "")),
            str(getattr(skill, "content", ""))[:800],
        )
        if score >= 4:
            skill_matches.append(
                _candidate_entry(
                    str(getattr(skill, "name", "")),
                    str(getattr(skill, "description", "")),
                    score=score,
                    reasons=reasons,
                )
            )

    tool_matches: list[dict[str, object]] = []
    for tool in tool_schemas:
        optional_args = tool.get("optional_args")
        required_args = tool.get("required_args")
        optional = ", ".join(str(item) for item in (optional_args if isinstance(optional_args, list) else []))
        required = ", ".join(str(item) for item in (required_args if isinstance(required_args, list) else []))
        score, reasons = _score_candidate_match(
            stripped,
            str(tool.get("name") or ""),
            str(tool.get("description") or ""),
            required,
            optional,
        )
        if score >= 4:
            tool_matches.append(
                _candidate_entry(
                    str(tool.get("name") or ""),
                    str(tool.get("description") or ""),
                    score=score,
                    reasons=reasons,
                )
            )

    command_matches: list[dict[str, object]] = []
    for command in command_entries:
        behavior = command.get("behavior")
        behavior_detail = str(behavior.get("detail") or "") if isinstance(behavior, dict) else ""
        score, reasons = _score_candidate_match(
            stripped,
            str(command.get("name") or ""),
            str(command.get("description") or ""),
            behavior_detail,
        )
        if score >= 8:
            command_matches.append(
                _candidate_entry(
                    str(command.get("name") or ""),
                    str(command.get("description") or ""),
                    score=score,
                    reasons=reasons,
                )
            )

    skill_matches.sort(key=_entry_sort_key)
    tool_matches.sort(key=_entry_sort_key)
    command_matches.sort(key=_entry_sort_key)
    return {
        "skills": skill_matches[:5],
        "tools": tool_matches[:8],
        "commands": command_matches[:5],
    }


def _evaluate_dry_run_readiness(
    *,
    prompt: str | None,
    entrypoint: dict[str, object],
    validation: dict[str, object],
) -> dict[str, object]:
    level = "ready"
    reasons: list[str] = []
    next_actions: list[str] = []

    if entrypoint.get("kind") == "unknown_slash_command":
        level = "blocked"
        reasons.append("The prompt starts with '/' but does not match any registered slash command.")
        next_actions.append("Check the command name and run `ih --dry-run -p \"/help\"` to inspect available slash commands.")

    api_client = validation.get("api_client")
    if isinstance(api_client, dict) and api_client.get("status") == "error":
        if entrypoint.get("kind") == "model_prompt":
            level = "blocked"
            detail = str(api_client.get("detail") or "").strip()
            reasons.append(detail or "Runtime client resolution failed for a prompt that would require a model call.")
            next_actions.append("Fix authentication or provider profile configuration before running this prompt.")
        elif level != "blocked":
            level = "warning"
            reasons.append("Runtime client resolution failed. Interactive commands may still work, but model execution would fail.")
            next_actions.append("If you expect a model call later, fix authentication or provider profile configuration first.")

    raw_mcp_errors = validation.get("mcp_errors")
    mcp_errors = int(raw_mcp_errors) if isinstance(raw_mcp_errors, (int, str)) else 0
    if mcp_errors > 0 and level != "blocked":
        level = "warning"
        reasons.append(f"{mcp_errors} configured MCP server(s) have obvious configuration errors.")
        next_actions.append("Fix or disable the broken MCP server configuration before relying on MCP-backed tools.")

    auth_status = str(validation.get("auth_status") or "")
    if auth_status.startswith("missing") and entrypoint.get("kind") in {"interactive_session", "model_prompt"} and level != "blocked":
        level = "warning"
        reasons.append("Authentication is missing, so live model execution would not start successfully.")
        next_actions.append("Run `ih auth login` or configure the active profile credentials before executing.")

    if not prompt and level == "ready":
        reasons.append("No prompt provided; dry-run only validated the session setup path.")
        next_actions.append("Provide `-p/--print` for a single prompt preview, or start `ih` normally to enter an interactive session.")
    elif level == "ready":
        reasons.append("Resolved configuration, prompt assembly, and static discovery checks all look usable.")
        if entrypoint.get("kind") == "slash_command":
            next_actions.append(f"You can run `ih -p \"{prompt}\"` directly.")
        elif entrypoint.get("kind") == "model_prompt":
            next_actions.append("You can run this prompt directly with `ih -p '...'` or open the interactive UI with `ih`.")
        else:
            next_actions.append("You can run IterateHarness normally with the current configuration.")

    deduped_actions: list[str] = []
    seen_actions: set[str] = set()
    for action in next_actions:
        normalized = action.strip()
        if not normalized or normalized in seen_actions:
            continue
        seen_actions.add(normalized)
        deduped_actions.append(normalized)

    return {"level": level, "reasons": reasons, "next_actions": deduped_actions}


def _split_tool_names(values: list[str] | None) -> list[str] | None:
    """Split Click's list values on commas/whitespace into individual names.

    Click does NOT split a list option: ``--allowed-tools "Read,Bash"`` arrives
    as one literal item, producing a nonexistent tool name and a silently inert
    allowlist. The help advertises comma/space separation, so honor it.
    """
    if not values:
        return None
    names: list[str] = []
    for value in values:
        for part in re.split(r"[,\s]+", value):
            if part and part not in names:
                names.append(part)
    return names or None


def _build_dry_run_preview(
    *,
    prompt: str | None,
    cwd: str,
    model: str | None,
    max_turns: int | None,
    base_url: str | None,
    system_prompt: str | None,
    append_system_prompt: str | None,
    api_key: str | None,
    api_format: str | None,
    permission_mode: str | None,
    config_path: str | None = None,
    effort: str | None = None,
    verbose: bool | None = False,
    allowed_tools: list[str] | None = None,
    disallowed_tools: list[str] | None = None,
) -> dict[str, object]:
    from iterate_harness.api.provider import auth_status, detect_provider
    from iterate_harness.commands import create_default_command_registry
    from iterate_harness.config import get_config_file_path, load_settings
    from iterate_harness.mcp.config import load_mcp_server_configs
    from iterate_harness.plugins import load_plugins
    from iterate_harness.prompts.context import build_runtime_system_prompt
    from iterate_harness.skills import load_skill_registry
    from iterate_harness.tools import create_default_tool_registry
    from iterate_harness.ui.runtime import _resolve_api_client_from_settings

    resolved_cwd = str(Path(cwd).expanduser().resolve())
    resolved_config = Path(config_path).expanduser().resolve() if config_path else None
    settings = load_settings(resolved_config).merge_cli_overrides(
        model=model,
        max_turns=max_turns,
        base_url=base_url,
        system_prompt=system_prompt,
        api_key=api_key,
        api_format=api_format,
        permission_mode=permission_mode,
        effort=effort,
        verbose=verbose,
        allowed_tools=_split_tool_names(allowed_tools),
        disallowed_tools=_split_tool_names(disallowed_tools),
    )
    provider = detect_provider(settings)
    auth = auth_status(settings)
    profile_name, profile = settings.resolve_profile()

    plugins = load_plugins(settings, resolved_cwd)
    plugin_commands = [
        command
        for plugin in plugins
        if plugin.enabled
        for command in plugin.commands
    ]
    command_registry = create_default_command_registry(plugin_commands=plugin_commands)
    command_match = command_registry.lookup(prompt) if prompt else None
    skill_registry = load_skill_registry(resolved_cwd, settings=settings)
    skills = skill_registry.list_skills()
    mcp_servers = load_mcp_server_configs(settings, plugins)
    tool_registry = create_default_tool_registry()
    tool_schemas = []
    for tool_schema in tool_registry.to_api_schema():
        args_preview = _schema_argument_preview(tool_schema)
        tool_schemas.append(
            {
                "name": str(tool_schema.get("name") or ""),
                "description": str(tool_schema.get("description") or ""),
                **args_preview,
            }
        )

    client_validation = {"status": "ok", "detail": ""}
    try:
        with redirect_stderr(StringIO()):
            _resolve_api_client_from_settings(settings)
    except SystemExit:
        client_validation = {"status": "error", "detail": "runtime client could not be resolved with current auth/config"}
    except Exception as exc:  # pragma: no cover - defensive diagnostic path
        client_validation = {"status": "error", "detail": str(exc)}

    preview_prompt = prompt.strip() if prompt else None
    prompt_seed = preview_prompt
    if append_system_prompt:
        appended = append_system_prompt.strip()
        if appended:
            existing = settings.system_prompt or ""
            settings = settings.model_copy(update={"system_prompt": f"{existing}\n\n{appended}".strip()})
    system_prompt_text = build_runtime_system_prompt(
        settings,
        cwd=resolved_cwd,
        latest_user_prompt=prompt_seed,
    )

    command_entries = []
    for command in command_registry.list_commands():
        behavior = _dry_run_command_behavior(command.name)
        command_entries.append(
            {
                "name": command.name,
                "description": command.description,
                "remote_invocable": command.remote_invocable,
                "remote_admin_opt_in": command.remote_admin_opt_in,
                "behavior": behavior,
            }
        )

    recommendations = _recommend_preview_candidates(
        preview_prompt,
        skills=skills,
        tool_schemas=tool_schemas,
        command_entries=command_entries,
    )

    if preview_prompt:
        if preview_prompt.startswith("/") and command_match is not None:
            matched_command = command_match[0]
            behavior = _dry_run_command_behavior(matched_command.name)
            entrypoint = {
                "kind": "slash_command",
                "command": matched_command.name,
                "args": command_match[1],
                "description": matched_command.description,
                "remote_invocable": matched_command.remote_invocable,
                "remote_admin_opt_in": matched_command.remote_admin_opt_in,
                "behavior": behavior["kind"],
                "detail": (
                    f"Input resolves to /{matched_command.name}. "
                    f"{behavior['detail']} Dry-run does not execute the command handler."
                ),
            }
        elif preview_prompt.startswith("/") and command_match is None:
            entrypoint = {
                "kind": "unknown_slash_command",
                "detail": "Input starts with / but does not match a registered slash command.",
            }
        else:
            entrypoint = {
                "kind": "model_prompt",
                "detail": (
                    "The first live step would be a model request. "
                    "Exact tool calls and parameters are decided by the model at runtime."
                ),
            }
    else:
        entrypoint = {
            "kind": "interactive_session",
            "detail": "IterateHarness would start and wait for user input. No model or tool call happens until you submit one.",
        }

    preview: dict[str, object] = {
        "mode": "dry-run",
        "cwd": resolved_cwd,
        "config_path": str(resolved_config) if resolved_config else str(get_config_file_path()),
        "prompt": preview_prompt,
        "prompt_preview": _safe_short(preview_prompt or "", limit=220) if preview_prompt else "",
        "settings": {
            "active_profile": profile_name,
            "profile_label": profile.label,
            "provider": provider.name,
            "api_format": settings.api_format,
            "model": settings.model,
            "base_url": settings.base_url or "",
            "permission_mode": settings.permission.mode.value,
            "max_turns": settings.max_turns,
            "effort": settings.effort,
            "passes": settings.passes,
        },
        "validation": {
            "auth_status": auth,
            "api_client": client_validation,
            "system_prompt_chars": len(system_prompt_text),
            "mcp_validation": "skipped in dry-run (configured only; external servers are not started)",
        },
        "entrypoint": entrypoint,
        "commands": command_entries,
        "skills": [
            {
                "name": skill.name,
                "description": skill.description,
                "source": skill.source,
            }
            for skill in skills
        ],
        "tools": tool_schemas,
        "recommendations": recommendations,
        "plugins": [
            {
                "name": plugin.manifest.name,
                "enabled": plugin.enabled,
                "skills": len(plugin.skills),
                "commands": len(plugin.commands),
                "agents": len(plugin.agents),
                "mcp_servers": len(plugin.mcp_servers),
            }
            for plugin in plugins
        ],
    }
    validated_mcp_servers: list[dict[str, object]] = [
        _validate_mcp_server(name, config)
        for name, config in sorted(mcp_servers.items())
    ]
    preview["mcp_servers"] = validated_mcp_servers
    preview["system_prompt_preview"] = _safe_short(system_prompt_text, limit=600)
    mcp_errors = sum(1 for entry in validated_mcp_servers if entry.get("status") == "error")
    validation_section = preview["validation"]
    if isinstance(validation_section, dict):
        validation_section["mcp_errors"] = mcp_errors
    raw_entrypoint = preview["entrypoint"]
    raw_validation = preview["validation"]
    preview["readiness"] = _evaluate_dry_run_readiness(
        prompt=preview_prompt,
        entrypoint=raw_entrypoint if isinstance(raw_entrypoint, dict) else {},
        validation=raw_validation if isinstance(raw_validation, dict) else {},
    )
    return preview


def _format_dry_run_preview(preview: dict[str, object]) -> str:
    raw_settings = preview.get("settings")
    settings = raw_settings if isinstance(raw_settings, dict) else {}
    raw_validation = preview.get("validation")
    validation = raw_validation if isinstance(raw_validation, dict) else {}
    raw_entrypoint = preview.get("entrypoint")
    entrypoint = raw_entrypoint if isinstance(raw_entrypoint, dict) else {}
    raw_readiness = preview.get("readiness")
    readiness = raw_readiness if isinstance(raw_readiness, dict) else {}
    raw_recommendations = preview.get("recommendations")
    recommendations = raw_recommendations if isinstance(raw_recommendations, dict) else {}
    raw_plugins = preview.get("plugins")
    plugins = raw_plugins if isinstance(raw_plugins, list) else []
    raw_skills = preview.get("skills")
    skills = raw_skills if isinstance(raw_skills, list) else []
    raw_commands = preview.get("commands")
    commands = raw_commands if isinstance(raw_commands, list) else []
    raw_tools = preview.get("tools")
    tools = raw_tools if isinstance(raw_tools, list) else []
    raw_mcp_servers = preview.get("mcp_servers")
    mcp_servers = raw_mcp_servers if isinstance(raw_mcp_servers, list) else []

    lines = [
        "IterateHarness Dry Run",
        "",
        "Readiness",
        f"- level: {readiness.get('level', 'unknown')}",
    ]
    readiness_reasons = readiness.get("reasons")
    if isinstance(readiness_reasons, list):
        for reason in readiness_reasons[:4]:
            lines.append(f"- {reason}")
    readiness_actions = readiness.get("next_actions")
    if isinstance(readiness_actions, list) and readiness_actions:
        lines.append("- next actions:")
        for action in readiness_actions[:4]:
            lines.append(f"  - {action}")
    lines.extend(
        [
        "",
        "Execution",
        f"- cwd: {preview.get('cwd')}",
        f"- prompt: {preview.get('prompt_preview') or '(none)'}",
        f"- entrypoint: {entrypoint.get('kind', 'unknown')}",
        f"- detail: {entrypoint.get('detail', '')}",
        "",
        "Resolved Settings",
        f"- profile: {settings.get('active_profile')} ({settings.get('profile_label')})",
        f"- provider: {settings.get('provider')}",
        f"- api_format: {settings.get('api_format')}",
        f"- model: {settings.get('model')}",
        f"- base_url: {settings.get('base_url') or '(default)'}",
        f"- permission_mode: {settings.get('permission_mode')}",
        f"- max_turns: {settings.get('max_turns')}",
        f"- effort: {settings.get('effort')} / passes={settings.get('passes')}",
        "",
        "Validation",
        f"- auth: {validation.get('auth_status')}",
        f"- api client: {validation.get('api_client', {}).get('status', 'unknown')}",
        f"- system prompt chars: {validation.get('system_prompt_chars')}",
        f"- mcp: {validation.get('mcp_validation')}",
        f"- mcp config errors: {validation.get('mcp_errors', 0)}",
        "",
        "Discovery",
        f"- plugins: {len(plugins)}",
        f"- skills: {len(skills)}",
        f"- slash commands: {len(commands)}",
        f"- built-in tools: {len(tools)}",
        f"- configured mcp servers: {len(mcp_servers)}",
        ]
    )

    if mcp_servers:
        lines.extend(["", "Configured MCP"])
        for entry in mcp_servers[:8]:
            status = entry.get("status") or "unknown"
            suffix = ""
            issues = entry.get("issues")
            if isinstance(issues, list) and issues:
                suffix = f" [{'; '.join(str(item) for item in issues)}]"
            lines.append(
                f"- {entry.get('name')}: {entry.get('transport')} -> {entry.get('target')} ({status}){suffix}"
            )
        if len(mcp_servers) > 8:
            lines.append(f"- ... (+{len(mcp_servers) - 8} more)")

    if tools:
        lines.extend(["", "Available Tools"])
        for entry in tools[:12]:
            required = entry.get("required_args") or []
            optional = entry.get("optional_args") or []
            signature_parts: list[str] = []
            if required:
                signature_parts.append("required: " + ", ".join(required))
            if optional:
                signature_parts.append("optional: " + ", ".join(optional[:4]))
            suffix = f" ({'; '.join(signature_parts)})" if signature_parts else ""
            lines.append(f"- {entry.get('name')}{suffix}")
        if len(tools) > 12:
            lines.append(f"- ... (+{len(tools) - 12} more)")

    if skills:
        lines.extend(["", "Available Skills"])
        for entry in skills[:8]:
            lines.append(f"- {entry.get('name')}: {_safe_short(str(entry.get('description') or ''), limit=100)}")
        if len(skills) > 8:
            lines.append(f"- ... (+{len(skills) - 8} more)")

    recommended_skills = recommendations.get("skills") if isinstance(recommendations.get("skills"), list) else []
    recommended_tools = recommendations.get("tools") if isinstance(recommendations.get("tools"), list) else []
    recommended_commands = recommendations.get("commands") if isinstance(recommendations.get("commands"), list) else []
    if recommended_skills or recommended_tools or recommended_commands:
        lines.extend(["", "Likely Matches"])
        if recommended_skills:
            lines.append("- skills:")
            for entry in recommended_skills[:4]:
                reasons = ", ".join(str(item) for item in entry.get("reasons") or [])
                suffix = f" [{reasons}]" if reasons else ""
                lines.append(f"  - {entry.get('name')} (score={entry.get('score')}){suffix}")
        if recommended_tools:
            lines.append("- tools:")
            for entry in recommended_tools[:6]:
                reasons = ", ".join(str(item) for item in entry.get("reasons") or [])
                suffix = f" [{reasons}]" if reasons else ""
                lines.append(f"  - {entry.get('name')} (score={entry.get('score')}){suffix}")
        if recommended_commands:
            lines.append("- slash commands:")
            for entry in recommended_commands[:4]:
                reasons = ", ".join(str(item) for item in entry.get("reasons") or [])
                suffix = f" [{reasons}]" if reasons else ""
                lines.append(f"  - /{entry.get('name')} (score={entry.get('score')}){suffix}")

    if entrypoint.get("kind") == "slash_command":
        lines.extend(
            [
                "",
                "Slash Command Detail",
                f"- command: /{entrypoint.get('command')}",
                f"- description: {entrypoint.get('description')}",
                f"- behavior: {entrypoint.get('behavior')}",
                f"- remote_invocable: {entrypoint.get('remote_invocable')}",
                f"- remote_admin_opt_in: {entrypoint.get('remote_admin_opt_in')}",
            ]
        )
        args = str(entrypoint.get("args") or "").strip()
        if args:
            lines.append(f"- args: {args}")

    preview_text = str(preview.get("system_prompt_preview") or "").strip()
    if preview_text:
        lines.extend(["", "System Prompt Preview", preview_text])

    return "\n".join(lines)


def _version_callback(value: bool) -> None:
    if value:
        print(f"iterate_harness {__version__}")
        if os.environ.get(_UPDATE_CHECK_ENV_VAR, "1") == "1":
            from iterate_harness.update import maybe_print_update_hint

            maybe_print_update_hint(current=__version__)
        raise typer.Exit()


def _maybe_start_background_auto_update() -> None:
    """Start a best-effort background auto-update check (daemon thread).

    The check is throttled (default: once per 24h), skips CI environments
    and never raises — it must never delay or break CLI startup.
    """
    try:
        from iterate_harness import update as update_module

        if not update_module.auto_update_enabled():
            return
        if update_module._is_ci_environment():
            return
        threading.Thread(
            target=update_module.run_auto_update,
            daemon=True,
        ).start()
    except Exception:  # pragma: no cover - defensive; startup must not fail
        return


app = typer.Typer(
    name="iterate_harness",
    help=(
        "iterate — the multi-round review & fix harness for AI coding workflows.\n\n"
        "Starts an interactive session by default, use -p/--print for non-interactive output."
    ),
    add_completion=False,
    rich_markup_mode="rich",
    invoke_without_command=True,
)


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

auth_app = typer.Typer(name="auth", help="Manage authentication")
provider_app = typer.Typer(name="provider", help="Manage provider profiles")
iterate_app = typer.Typer(name="iterate", help="Iterate review/fix loop (init/review/run/resume/control/log/trend/diff/triage/agents/report/batch/schedule/hook/onboard/personalize/doctor/status/validate/sessions/cron/refresh/reonboard)")
web_app = typer.Typer(name="web", help="WebUI management console")
memory_app = typer.Typer(name="memory", help="Read and write the project memory bank (list/search/show/preview/add/remove)")
skills_app = typer.Typer(
    name="skills",
    help="Inspect, search and validate loaded skills (list/show/validate)",
    invoke_without_command=True,
    no_args_is_help=False,
)
hooks_app = typer.Typer(name="hooks", help="Inspect lifecycle hooks (list/log/test)")
permissions_app = typer.Typer(
    name="permissions",
    help="Inspect the effective permission policy and simulate a tool decision (show/check)",
)
defense_app = typer.Typer(
    name="defense",
    help="Inspect the code-mode defensive guard and its rollback journal (show/journal/check)",
)
triage_app = typer.Typer(
    name="triage",
    help="List findings and mark intentional ones so the engine stops reporting them (list/ignore/restore)",
)
control_app = typer.Typer(
    name="control",
    help="Send pause/stop/nudge to a running headless loop (status/nudge/pause/stop/clear)",
)
personalization_app = typer.Typer(
    name="personalization",
    help=(
        "Inspect, export and prune the local environment rules auto-learned from "
        "past sessions (list/show/remove/clear/export)"
    ),
)
appearance_app = typer.Typer(
    name="appearance",
    help=(
        "Inspect and change themes, output styles, keybindings and voice mode "
        "(list/set/bind/unbind/validate/export)"
    ),
)
mcp_app = typer.Typer(
    name="mcp",
    help=(
        "Probe configured MCP servers and test their tools/resources "
        "(status/list/tools/call/read)"
    ),
)
plugins_app = typer.Typer(
    name="plugins",
    help=(
        "Inspect, install and remove plugins and their skills/commands/agents/hooks/MCP "
        "contributions (list/show/validate/install/remove)"
    ),
    invoke_without_command=True,
    no_args_is_help=False,
)
sandbox_app = typer.Typer(
    name="sandbox",
    help=(
        "Inspect sandbox backend availability, network/filesystem policy and path "
        "boundaries (status/check/validate/export)"
    ),
    invoke_without_command=True,
    no_args_is_help=False,
)
sessions_app = typer.Typer(
    name="sessions",
    help=(
        "Inspect saved session snapshots and recovery checkpoints "
        "(list/show/validate/export/remove)"
    ),
    invoke_without_command=True,
    no_args_is_help=False,
)
teams_app = typer.Typer(
    name="teams",
    help=(
        "Inspect persisted swarm teams, members, permissions and inboxes "
        "(list/show/validate/export/remove)"
    ),
    invoke_without_command=True,
    no_args_is_help=False,
)

app.add_typer(auth_app)
app.add_typer(provider_app)
app.add_typer(sessions_app)
app.add_typer(teams_app)
app.add_typer(iterate_app)
iterate_app.add_typer(triage_app)
iterate_app.add_typer(control_app)
app.add_typer(web_app)
app.add_typer(memory_app)
app.add_typer(skills_app)
app.add_typer(hooks_app)
app.add_typer(permissions_app)
app.add_typer(defense_app)
app.add_typer(personalization_app)
app.add_typer(appearance_app)
app.add_typer(mcp_app)
app.add_typer(plugins_app)
app.add_typer(sandbox_app)


# ---- iterate subcommands ----

#: Timeout for the ``--branch`` git operations (checkout / worktree add).
_BRANCH_GIT_TIMEOUT_SECONDS = 60


def _current_git_branch(cwd: str | Path) -> str | None:
    """Return the current branch name, or ``None`` outside a repo / detached."""
    import subprocess

    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=_BRANCH_GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    branch = proc.stdout.strip()
    return branch if branch and branch != "HEAD" else None


def _ensure_review_branch(branch: str) -> _BranchSwitch | None:
    """Switch to ``branch`` before a review/run when it differs from the current one.

    Prefers a plain ``git checkout``; when the working tree is dirty (checkout
    fails) it falls back to an isolated ``git worktree add`` and chdirs into
    it. Returns a :class:`_BranchSwitch` the caller must ``restore()`` in a
    ``finally`` (restores the cwd and — when the isolated worktree is still
    clean — removes it so stale linked worktrees never pile up in
    ``.git/worktrees``), or ``None`` when nothing changed.
    """
    import os
    import subprocess
    import tempfile

    if not branch:
        return None
    cwd = Path.cwd()
    current = _current_git_branch(cwd)
    if current and current == branch:
        print(f"Already on target branch {branch} — continuing.")
        return None

    checkout = subprocess.run(
        ["git", "checkout", branch],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=_BRANCH_GIT_TIMEOUT_SECONDS,
        check=False,
    )
    if checkout.returncode == 0:
        print(f"Switched to branch {branch} (was {current or 'HEAD'}) for this run.")
        return None

    # Plain checkout failed (dirty tree, local changes, ...) — review from an
    # isolated linked worktree instead, then restore the cwd afterwards.
    worktree_path = Path(tempfile.mkdtemp(prefix="iterate-branch-")) / "worktree"
    worktree_add = subprocess.run(
        ["git", "worktree", "add", str(worktree_path), branch],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=_BRANCH_GIT_TIMEOUT_SECONDS,
        check=False,
    )
    if worktree_add.returncode != 0:
        print(
            f"Could not switch to branch {branch} (both `git checkout` and "
            f"`git worktree add` failed): {worktree_add.stderr.strip()}",
            file=sys.stderr,
        )
        raise typer.Exit(1)
    os.chdir(worktree_path)
    print(f"Created isolated worktree for branch {branch} at {worktree_path} — reviewing there.")
    return _BranchSwitch(prev_cwd=str(cwd), worktree_path=worktree_path)


@dataclass
class _BranchSwitch:
    """Undo context for a ``--branch`` review run that created an isolated worktree.

    ``restore()`` chdirs back to the previous working directory, then tries to
    remove the isolated worktree **only when it is still clean** (a normal-mode
    run commits its fixes to ``branch`` — a plain ``git worktree remove`` then
    succeeds because the fix batch was committed, and the branch retains the
    history; ``--force`` is never used so uncommitted model edits are never
    silently discarded). A dirty worktree is left in place with an explicit
    removal hint instead of being lost.
    """

    prev_cwd: str | None
    worktree_path: Path | None = None

    def restore(self) -> None:
        import os
        import subprocess

        if self.prev_cwd is not None:
            os.chdir(self.prev_cwd)
        if self.worktree_path is None:
            return
        try:
            proc = subprocess.run(
                ["git", "worktree", "remove", str(self.worktree_path)],
                cwd=self.prev_cwd or str(self.worktree_path),
                capture_output=True,
                text=True,
                timeout=_BRANCH_GIT_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(
                f"Warning: could not remove review worktree {self.worktree_path} ({exc}); "
                f"remove it manually with: git worktree remove {self.worktree_path}",
                file=sys.stderr,
            )
            return
        if proc.returncode != 0:
            print(
                f"Warning: review worktree {self.worktree_path} still has uncommitted "
                "changes, so it was kept. Inspect it, then remove it with:\n"
                f"  git worktree remove {self.worktree_path}",
                file=sys.stderr,
            )
            return
        try:
            import shutil

            shutil.rmtree(self.worktree_path.parent, ignore_errors=True)
        except OSError:  # pragma: no cover - best-effort tempdir cleanup
            pass
        print(f"Removed isolated review worktree {self.worktree_path}.")


def _run_headless(kickoff: str, branch: str | None = None) -> None:
    """Run one canonical iterate prompt through the kernel print pipeline."""
    import asyncio

    from iterate_harness.iterate.onboard_cmd import (
        ensure_onboarding_fingerprints,
        warn_if_drifted,
    )
    from iterate_harness.iterate.config_loader import load_effective_config
    from iterate_harness.iterate.run_lock import (
        ROLE_CONSOLE,
        RunLeaseConflictError,
        claim_run_lease,
    )
    from iterate_harness.ui.app import run_print_mode

    effective_goal = load_effective_config(str(Path.cwd())).config.goal
    goal_preview = (effective_goal or "full codebase review")[:80]
    print(
        f"Starting iterate review — goal: {goal_preview}",
        file=sys.stderr,
    )

    if branch:
        kickoff = (
            f"{kickoff}\n\nTarget branch: `{branch}` — review the repository "
            "as checked out on this branch."
        )
    ensure_onboarding_fingerprints(Path.cwd())
    warn_if_drifted(Path.cwd())
    # Take the project's shared run lease. Without it the console and the
    # WebUI each only knew about their *own* runs, so the operator could start
    # an iterate loop in the TUI and then start a second one from the WebUI
    # (or a cron job) — two writers on ``.iterate/`` and on the same git tree.
    try:
        with claim_run_lease(Path.cwd(), role=ROLE_CONSOLE):
            # Publish the control state before the engine is constructed, so
            # the loop policy can pick up ``ih iterate control`` commands from
            # another terminal. A failure here must not stop the run.
            from iterate_harness.iterate.control import begin_run, end_run

            run_id: str | None = None
            try:
                run_id = begin_run(Path.cwd())
            except Exception as exc:  # noqa: BLE001 - control is additive
                print(
                    f"Warning: could not publish the control channel ({exc}); "
                    "`ih iterate control` will not reach this run.",
                    file=sys.stderr,
                )
            try:
                asyncio.run(run_print_mode(prompt=kickoff, permission_mode="full_auto"))
            finally:
                if run_id is not None:
                    end_run(Path.cwd(), run_id)
    except RunLeaseConflictError as exc:
        print(str(exc), file=sys.stderr)
        raise typer.Exit(1) from exc
    except typer.Exit:
        raise
    except SystemExit:
        raise
    except Exception as exc:
        # A failed print-mode turn must fail the run (non-zero exit) with a
        # concise message instead of a traceback the caller has to parse.
        print(f"iterate run failed: {exc}", file=sys.stderr)
        raise typer.Exit(1) from exc
    print(
        "\nRun finished. "
        "View the report with `ih iterate report --html` "
        "or browse the decision log with `ih iterate log --tail 40`.",
        file=sys.stderr,
    )


def _resolve_changed_files(
    changed: bool, ref: str, clean_ok: bool = False
) -> list[str] | None:
    """Collect the changed-file delta for ``--changed``; exit early when empty.

    ``clean_ok`` (scheduled runs) turns "no changes" into a graceful exit 0
    instead of a failure, keeping cron history free of noise.
    """
    from iterate_harness.iterate import git_scope

    if not changed:
        return None
    try:
        files = git_scope.collect_changed_files(str(Path.cwd()), ref)
    except ValueError as exc:
        print(f"Invalid --ref: {exc}", file=sys.stderr)
        raise typer.Exit(1) from exc
    if not files:
        print(f"No changed files vs {ref} (clean tree / not a git repo).")
        print("Hint: use --clean-ok to exit cleanly for scheduled runs, or remove --changed for a full review.", file=sys.stderr)
        raise typer.Exit(0 if clean_ok else 1)
    print(f"Changed-only quick review: {len(files)} file(s) vs {ref}")
    return files


@iterate_app.command("onboard")
def iterate_onboard(
    yes: bool = typer.Option(False, "--yes", "-y", help="Accept suggestions without prompting"),
    goal: str = typer.Option("", "--goal", help="Review goal (default: detection-based suggestion)"),
    no_ai: bool = typer.Option(
        False,
        "--no-ai",
        help="Skip the model scan; render a detection-only knowledge base (channel=cli)",
    ),
) -> None:
    """Full onboarding: model-driven project scan -> ITERATE.md + config + fingerprints."""
    from iterate_harness.iterate.onboard_cmd import run_onboard

    # Normalize typer defaults so direct Python calls behave like the CLI.
    yes = _typer_flag(yes)
    goal = _typer_str(goal)
    no_ai = _typer_flag(no_ai)
    raise typer.Exit(run_onboard(yes=yes, goal=goal, no_ai=no_ai))


@iterate_app.command("refresh")
def iterate_refresh() -> None:
    """Re-capture manifest fingerprints, report drift, refresh metadata (no model)."""
    from iterate_harness.iterate.onboard_cmd import run_refresh

    raise typer.Exit(run_refresh())


@iterate_app.command("reonboard")
def iterate_reonboard(
    yes: bool = typer.Option(False, "--yes", "-y", help="Accept suggestions without prompting"),
    goal: str = typer.Option("", "--goal", help="Review goal (default: detection-based suggestion)"),
    no_ai: bool = typer.Option(False, "--no-ai", help="Detection-only re-scan (no model call)"),
) -> None:
    """Backup artifacts, re-run the full onboarding, preserve the user region verbatim."""
    from iterate_harness.iterate.onboard_cmd import run_reonboard

    # Normalize typer defaults so direct Python calls behave like the CLI.
    yes = _typer_flag(yes)
    goal = _typer_str(goal)
    no_ai = _typer_flag(no_ai)
    raise typer.Exit(run_reonboard(yes=yes, goal=goal, no_ai=no_ai))


@iterate_app.command("personalize")
def iterate_personalize() -> None:
    """Interactive 9-category personalization wizard (config + ITERATE.md dual write)."""
    from iterate_harness.iterate.personalize_cmd import run_personalize

    raise typer.Exit(run_personalize())


@iterate_app.command("status")
def iterate_status() -> None:
    """Show the effective iterate config, onboarding state, and drift status."""
    from iterate_harness.iterate.config_loader import load_effective_config
    from iterate_harness.iterate.onboard_cmd import render_status_onboarding_lines

    effective = load_effective_config(str(Path.cwd()))
    config = effective.config
    print(f"Config source: {effective.source}")
    print(f"Goal: {config.goal}")
    print(f"Max rounds: {config.max_rounds}")
    print(f"Dimensions: {', '.join(config.dimensions)}")
    commands = config.validation.commands if config.validation else {}
    if commands:
        print("Validation commands:")
        for module, cmds in commands.items():
            print(f"  - {module}: {'; '.join(cmds)}")
    else:
        print("Validation commands: (none configured)")
    for line in render_status_onboarding_lines(Path.cwd()):
        print(line)


@iterate_app.command("doctor")
def iterate_doctor() -> None:
    """Check skill↔harness dimension-system consistency (exit 1 on drift)."""
    from iterate_harness.iterate.dimension_check import (
        render_doctor_report,
        run_dimension_doctor,
    )

    report = run_dimension_doctor(str(Path.cwd()))
    print(render_doctor_report(report))
    if not report.ok:
        raise typer.Exit(1)


@iterate_app.command("init")
def iterate_init(
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Accept all suggestions and write without prompting"
    ),
    force: bool = typer.Option(
        False, "--force", help="Overwrite an existing iterate.config.yaml"
    ),
    goal: str = typer.Option(
        "", "--goal", help="Review goal (default: detection-based suggestion)"
    ),
) -> None:
    """Detection-driven config wizard: probe the project, suggest, write."""
    from iterate_harness.iterate import init_wizard

    # Normalize typer defaults so direct Python calls behave like the CLI.
    yes = _typer_flag(yes)
    force = _typer_flag(force)
    goal = _typer_str(goal)

    cwd = Path.cwd()
    config_path = init_wizard.existing_config_path(cwd)
    if config_path.exists() and not force:
        print(f"{init_wizard.CONFIG_FILENAME} already exists ({config_path}); use --force to overwrite.")
        raise typer.Exit(1)

    profile = init_wizard.detect_project(cwd)
    print(f"Detected stack: {', '.join(profile.languages) if profile.languages else 'unknown'}")
    for line in profile.evidence:
        print(f"  - {line}")
    print(f"Suggested test command: {profile.test_command or '(none — configure manually)'}")

    offered = profile.suggested_dimensions
    print("Suggested dimensions:")
    for index, dim in enumerate(offered, 1):
        print(f"  {index}. {dim}")
    chosen: list[str] | None = offered
    final_goal = goal.strip() or (
        f"Iterative review for this {profile.languages[0] if profile.languages else 'software'} project"
    )
    rounds = 3
    if not yes:
        raw = typer.prompt(
            "Dimensions to keep (comma-separated numbers/names, empty = all)", default=""
        )
        chosen = init_wizard.parse_dimension_selection(raw, offered)
        while chosen is None:
            print("Invalid selection — use numbers or exact dimension names.")
            raw = typer.prompt("Dimensions to keep (empty = all)", default="")
            chosen = init_wizard.parse_dimension_selection(raw, offered)
        if not goal.strip():
            final_goal = typer.prompt("Review goal", default=final_goal)
        rounds = typer.prompt("Max review rounds", default=3, type=int)

    if chosen is None:  # pragma: no cover - loop above re-prompts indefinitely
        raise RuntimeError("impossible: dimension selection loop terminated without a valid selection")
    config = init_wizard.build_config_dict(
        goal=final_goal, dimensions=chosen, max_rounds=rounds, test_command=profile.test_command
    )
    print("\n--- iterate.config.yaml (preview) ---")
    print(init_wizard.render_config_text(config), end="")
    print("--- end preview ---\n")

    if yes or typer.confirm(f"Write {config_path}"):
        written = init_wizard.write_config(cwd, config)
        print(f"Wrote {written}")
        print("Next: `ih iterate review --changed` for a quick changed-only review.")
    else:
        print("Aborted — nothing written.")


@iterate_app.command("review")
def iterate_review(
    rounds: int = typer.Option(3, "--rounds", min=1, max=20, help="Review round cap"),
    changed: bool = typer.Option(
        False, "--changed", help="Quick review: only files changed vs --ref (default HEAD)"
    ),
    ref: str = typer.Option("HEAD", "--ref", help="Git ref used as the --changed baseline"),
    clean_ok: bool = typer.Option(
        False, "--clean-ok", help="Exit 0 when there are no changes (scheduled runs)"
    ),
    branch: str = typer.Option("", "--branch", help="Target branch for the review (creates worktree if different from current)"),
    template: str = typer.Option(
        "standard", "--template", help="Kickoff template: standard (balanced), strict (conservative), quick (fast)"
    ),
) -> None:
    """Dry-run pure review: multi-round convergence, read-only, audited report.

    Examples:
        ih iterate review
        ih iterate review --changed --ref main
        ih iterate review --template strict --rounds 5
        ih iterate review --branch feature/my-branch
    """
    from iterate_harness.iterate import prompts as iterate_prompts
    from iterate_harness.iterate.config_loader import load_effective_config

    # Normalize typer defaults so direct Python calls behave like the CLI.
    rounds = _typer_int(rounds)
    changed = _typer_flag(changed)
    ref = _typer_str(ref)
    clean_ok = _typer_flag(clean_ok)
    branch = _typer_str(branch)
    template = _typer_str(template)

    prev_cwd = _ensure_review_branch(branch) if branch else None
    try:
        effective_goal = load_effective_config(str(Path.cwd())).config.goal
        changed_files = _resolve_changed_files(changed, ref, clean_ok)
        _run_headless(
            iterate_prompts.dry_run_kickoff(effective_goal, rounds, changed_files, cwd=str(Path.cwd()), template=template),
            branch=branch or None,
        )
    finally:
        if prev_cwd is not None:
            prev_cwd.restore()


@iterate_app.command("run")
def iterate_run(
    rounds: int = typer.Option(3, "--rounds", min=1, max=20, help="Loop round cap"),
    changed: bool = typer.Option(
        False, "--changed", help="Quick loop: only files changed vs --ref (default HEAD)"
    ),
    ref: str = typer.Option("HEAD", "--ref", help="Git ref used as the --changed baseline"),
    clean_ok: bool = typer.Option(
        False, "--clean-ok", help="Exit 0 when there are no changes (scheduled runs)"
    ),
    branch: str = typer.Option("", "--branch", help="Target branch for the review (creates worktree if different from current)"),
    template: str = typer.Option(
        "standard", "--template", help="Kickoff template: standard (balanced), strict (conservative), quick (fast)"
    ),
) -> None:
    """Autonomous loop: review -> fix atomic findings -> validate -> repeat.

    Examples:
        ih iterate run
        ih iterate run --changed
        ih iterate run --template quick --rounds 2
    """
    from iterate_harness.iterate import prompts as iterate_prompts
    from iterate_harness.iterate.config_loader import load_effective_config

    # Normalize typer defaults so direct Python calls behave like the CLI.
    rounds = _typer_int(rounds)
    changed = _typer_flag(changed)
    ref = _typer_str(ref)
    clean_ok = _typer_flag(clean_ok)
    branch = _typer_str(branch)
    template = _typer_str(template)

    prev_cwd = _ensure_review_branch(branch) if branch else None
    try:
        effective_goal = load_effective_config(str(Path.cwd())).config.goal
        changed_files = _resolve_changed_files(changed, ref, clean_ok)
        _run_headless(
            iterate_prompts.normal_kickoff(effective_goal, rounds, changed_files, cwd=str(Path.cwd()), template=template),
            branch=branch or None,
        )
    finally:
        if prev_cwd is not None:
            prev_cwd.restore()


@iterate_app.command("batch")
def iterate_batch_review(
    repos: list[str] = typer.Argument(..., help="Repository paths (reviewed sequentially)"),
    ref: str = typer.Option("HEAD", "--ref", help="Git ref used as the --changed baseline"),
    rounds: int = typer.Option(3, "--rounds", min=1, max=20, help="Review round cap"),
    full: bool = typer.Option(False, "--full", help="Full-codebase review (skip changed-only)"),
    mode: str = typer.Option("dry-run", "--mode", help="dry-run|normal"),
    as_json: bool = typer.Option(False, "--json", help="Emit the ranking as JSON"),
) -> None:
    """Review multiple repos sequentially and rank them by findings (worst first)."""
    import asyncio

    from iterate_harness.iterate import batch as iterate_batch

    # Normalize typer defaults so direct Python calls behave like the CLI.
    ref = _typer_str(ref)
    rounds = _typer_int(rounds)
    full = _typer_flag(full)
    mode = _typer_str(mode)
    as_json = _typer_flag(as_json)

    if mode not in ("dry-run", "normal"):
        raise typer.BadParameter("mode must be dry-run|normal")
    records = asyncio.run(
        iterate_batch.run_batch(repos=repos, ref=ref, rounds=rounds, full=full, mode=mode)
    )
    if as_json:
        print(json.dumps(iterate_batch.rank_records(records), ensure_ascii=False, indent=2))
    else:
        print(iterate_batch.render_ranking(records))


@iterate_app.command("resume")
def iterate_resume(
    session_id: str = typer.Option("", "--session", help="Session id (default: most recent)"),
    run: bool = typer.Option(
        False,
        "--run",
        help="Headless: continue the last iterate run from its checkpoint (no REPL)",
    ),
    rounds: int = typer.Option(3, "--rounds", min=1, max=20, help="Loop round cap for --run"),
) -> None:
    """Resume a previous session in the REPL, or the last run headlessly.

    ``--run`` continues an interrupted/paused iterate run from the persisted
    convergence checkpoint — the exact counterpart of the checkpoint kept by
    ``ih iterate control pause|stop`` and by a crashed headless run. Without
    it, ``--session``/no flag restores an interactive REPL session.
    """
    import asyncio

    from iterate_harness.services.session_storage import (
        list_session_snapshots,
        load_session_by_id,
        load_session_snapshot,
    )
    from iterate_harness.ui.app import run_repl

    # Normalize typer defaults so direct Python calls behave like the CLI.
    session_id = _typer_str(session_id)
    run = _typer_flag(run)
    rounds = _typer_int(rounds)

    if run and session_id:
        raise typer.BadParameter("--run and --session are mutually exclusive")

    cwd = str(Path.cwd())
    if run:
        from iterate_harness.iterate import prompts as iterate_prompts
        from iterate_harness.iterate.config_loader import load_effective_config
        from iterate_harness.iterate.last_state import summarize_last_run

        summary = summarize_last_run(cwd)
        if summary is None:
            print(
                "No iterate run to resume "
                "(.iterate/decision-log.jsonl has no report entry and no checkpoint).",
                file=sys.stderr,
            )
            raise typer.Exit(1)
        effective_goal = load_effective_config(cwd).config.goal
        kickoff = iterate_prompts.resume_kickoff(effective_goal, rounds, summary)
        if summary.get("interrupted"):
            print(
                "Resuming interrupted iterate run "
                f"({summary.get('mode', 'dry-run')}, last converged checkpoint at round "
                f"{summary.get('rounds', 0)}, {summary.get('totalFindings', 0)} finding(s))…",
                file=sys.stderr,
            )
        else:
            print(
                "Resuming last iterate run "
                f"({summary.get('mode', 'dry-run')}, stopped at round "
                f"{summary.get('rounds', 0)}, {summary.get('totalFindings', 0)} finding(s))…",
                file=sys.stderr,
            )
        _run_headless(kickoff)
        return

    session_data = None
    if session_id:
        session_data = load_session_by_id(cwd, session_id)
        if session_data is None:
            print(f"Session not found: {session_id}", file=sys.stderr)
            print("Run `ih iterate sessions` to list available sessions.", file=sys.stderr)
            raise typer.Exit(1)
    else:
        session_data = load_session_snapshot(cwd)
        if session_data is None:
            # ``latest.json`` may be missing while named session files exist;
            # fall back to the newest one — but load its FULL payload, not the
            # summary row from the listing (resuming a summary fabricates a
            # session with no history).
            snapshots = list_session_snapshots(cwd, limit=1)
            if snapshots:
                session_data = load_session_by_id(cwd, str(snapshots[0].get("session_id") or ""))
        if session_data is None:
            print("No previous session found in this directory.", file=sys.stderr)
            raise typer.Exit(1)

    restore_messages = session_data.get("messages")
    restore_tool_metadata = session_data.get("tool_metadata")
    resumed_id = str(session_data.get("session_id") or "")
    if not resumed_id or not isinstance(restore_messages, list):
        # Fail closed: a snapshot without an id or message history cannot be
        # restored — error instead of pretending to resume.
        print(
            "Session snapshot is incomplete (missing session id or message history); cannot resume.",
            file=sys.stderr,
        )
        raise typer.Exit(1)
    print(f"Resuming session: {session_data.get('summary', '(untitled)')[:60]}")
    asyncio.run(
        run_repl(
            prompt=None,
            cwd=cwd,
            model=session_data.get("model"),
            restore_messages=restore_messages,
            restore_tool_metadata=restore_tool_metadata,
            restore_session_id=resumed_id,
        )
    )


def _control_fail(exc: Exception) -> None:
    """Print a control-channel refusal with its executable remedy."""
    print(f"control: {exc}", file=sys.stderr)
    remedy = getattr(exc, "remedy", "")
    if remedy:
        print(f"Hint: {remedy}", file=sys.stderr)
    raise typer.Exit(1)


def _format_control_time(epoch: object) -> str:
    from datetime import datetime, timezone

    if isinstance(epoch, str):
        text = epoch.strip()
        if not text:
            return "unknown"
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return text
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    try:
        value = float(epoch)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "unknown"
    return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def _coerce_count(value: object) -> int:
    """Best-effort integer for a checkpoint counter.

    Control state is written by another process, so a hand-edited or
    truncated file can carry a non-numeric token count. Status rendering is
    read-only diagnostics: it must degrade to ``0`` rather than raise.
    """
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value == value else 0  # drop NaN
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        try:
            return int(text)
        except ValueError:
            try:
                return int(float(text))
            except (TypeError, ValueError):
                return 0
    return 0


def _render_control_status(view: dict[str, object]) -> str:
    lines: list[str] = []
    run = view.get("run")
    run = run if isinstance(run, dict) else None
    active = bool(view.get("active"))
    if active and run is not None:
        lines.append(
            "Iterate run: running (controllable) — "
            f"{run.get('role', 'console')} pid={run.get('pid')} "
            f"since {_format_control_time(run.get('started_at'))}"
        )
        lines.append(f"  run id: {run.get('run_id', '?')}")
    elif view.get("leaseActive"):
        lines.append(
            "Iterate run: active (not controllable) — another front end holds "
            "the run lease"
        )
        lines.append(
            "  note: only headless `ih iterate run` / `ih iterate review` publish "
            "a control channel; control a TUI/WebUI run from its own UI"
        )
    else:
        lines.append("Iterate run: idle (no active run)")
        if view.get("stale"):
            lines.append(
                "  note: a previous run left a 'running' control state but its "
                "process is gone (stale, not active)"
            )
        lines.append("  hint: start one with `ih iterate run`, then send commands from another terminal")
    lease = view.get("lease")
    if isinstance(lease, dict):
        lines.append(
            f"  lease: {lease.get('role', '?')} pid={lease.get('pid')}@{lease.get('host', '?')}"
        )
    pending = view.get("pending")
    pending = pending if isinstance(pending, list) else []
    lines.append(f"  pending commands: {len(pending)}")
    for command in pending:
        if not isinstance(command, dict):
            continue
        content = str(command.get("content") or "").strip()
        suffix = f" — {content[:80]}" if content else ""
        lines.append(f"    - {command.get('kind', '?')}{suffix}")
    checkpoint = view.get("checkpoint")
    if isinstance(checkpoint, dict):
        tokens = _coerce_count(checkpoint.get("input_tokens")) + _coerce_count(
            checkpoint.get("output_tokens")
        )
        try:
            cost = float(checkpoint.get("cost_usd") or 0.0)
        except (TypeError, ValueError):
            cost = 0.0
        lines.append(
            "  last checkpoint: "
            f"round {checkpoint.get('round', '?')}, "
            f"{checkpoint.get('total_findings', '?')} finding(s), "
            f"{tokens:,} tokens, ${cost:.4f}"
        )
    else:
        lines.append("  last checkpoint: none")
    last = view.get("lastEntry")
    if isinstance(last, dict):
        lines.append(
            f"  last decision: {last.get('type', '?')} round {last.get('round', '?')} "
            f"at {_format_control_time(last.get('timestamp'))}"
        )
    else:
        lines.append("  last decision: none")
    return "\n".join(lines)


@control_app.command("status")
def control_status(
    as_json: bool = typer.Option(False, "--json", help="Emit the structured status as JSON"),
    require_run: bool = typer.Option(
        False,
        "--require-run",
        help="Exit 1 when no iterate run is active (for scripts / monitoring)",
    ),
) -> None:
    """Show the live headless run and any queued control commands.

    Read-only: it never mutates the run, the lease or the checkpoint. Works
    from any terminal pointed at the project root.

    Examples:
        ih iterate control status
        ih iterate control status --json
        ih iterate control status --require-run
    """
    from iterate_harness.iterate.control import run_status

    as_json = _typer_flag(as_json)
    require_run = _typer_flag(require_run)
    view = run_status(Path.cwd())
    if as_json:
        print(json.dumps(view, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(_render_control_status(view))
    if require_run and not view.get("active"):
        raise typer.Exit(1)


@control_app.command("nudge")
def control_nudge(
    text: list[str] = typer.Argument(..., help="Instruction to inject before the next round"),
    as_json: bool = typer.Option(False, "--json", help="Emit the queued command as JSON"),
) -> None:
    """Queue an instruction for the next round of the live run.

    The text is prepended to the canonical next-round instruction, so the
    model acts on it before continuing. This is the headless equivalent of the
    WebUI's nudge box.

    Examples:
        ih iterate control nudge "focus the next round on auth"
        ih iterate control nudge --json "skip the style dimension"
    """
    from iterate_harness.iterate.control import ControlChannelError, append_command

    as_json = _typer_flag(as_json)
    content = " ".join(part for part in text if part).strip()
    try:
        command = append_command(Path.cwd(), "nudge", content)
    except ControlChannelError as exc:
        _control_fail(exc)
        return
    if as_json:
        print(json.dumps(command.to_dict(), ensure_ascii=False, indent=2, sort_keys=True))
        return
    print(
        f"Queued nudge {command.id[:8]} — it will be injected before the next round."
    )


def _request_stop(kind: str, reason: str, as_json: bool) -> None:
    from iterate_harness.iterate.control import ControlChannelError, append_command

    try:
        command = append_command(Path.cwd(), kind, reason)
    except ControlChannelError as exc:
        _control_fail(exc)
        return
    if as_json:
        print(json.dumps(command.to_dict(), ensure_ascii=False, indent=2, sort_keys=True))
        return
    if kind == "pause":
        print(
            "Pause requested. Headless runs have no interactive pause menu: the "
            "loop stops gracefully at the next round boundary and keeps the "
            "checkpoint. Continue with `ih iterate resume --run`."
        )
    else:
        print(
            "Stop requested. The loop stops gracefully at the next round "
            "boundary; the checkpoint is kept, so `ih iterate resume --run` can "
            "continue later."
        )


@control_app.command("pause")
def control_pause(
    reason: str = typer.Option("", "--reason", help="Why you are pausing (shown in the run report)"),
    as_json: bool = typer.Option(False, "--json", help="Emit the queued command as JSON"),
) -> None:
    """Ask the live run to stop gracefully at the next round boundary.

    Headless runs have no pause menu, so "pause" means a clean stop with the
    checkpoint intact — resume later with ``ih iterate resume --run``. Use
    ``nudge`` if you want the loop to keep running with new instructions.
    """
    reason = _typer_str(reason)
    _request_stop("pause", reason, _typer_flag(as_json))


@control_app.command("stop")
def control_stop(
    reason: str = typer.Option("", "--reason", help="Why you are stopping (shown in the run report)"),
    as_json: bool = typer.Option(False, "--json", help="Emit the queued command as JSON"),
) -> None:
    """Stop the live run gracefully at the next round boundary.

    Unlike Ctrl-C, this lets the current round finish, keeps the checkpoint and
    records the intervention in the decision log.
    """
    reason = _typer_str(reason)
    _request_stop("stop", reason, _typer_flag(as_json))


@control_app.command("clear")
def control_clear(
    as_json: bool = typer.Option(False, "--json", help="Emit the result as JSON"),
) -> None:
    """Discard queued control commands that the run has not consumed yet."""
    from iterate_harness.iterate.control import clear_pending

    as_json = _typer_flag(as_json)
    dropped = clear_pending(Path.cwd())
    if as_json:
        print(json.dumps({"cleared": dropped}, ensure_ascii=False, indent=2))
        return
    if dropped:
        print(f"Cleared {dropped} pending control command(s).")
    else:
        print("No pending control commands.")


@iterate_app.command("validate")
def iterate_validate_cmd(
    command: Optional[str] = typer.Argument(
        None,
        help="Validation command (must exactly match iterate.config.yaml validation.commands)",
    ),
    list_commands: bool = typer.Option(
        False,
        "--list",
        "-l",
        help="List the trusted commands configured for this project and exit",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory or result as JSON"),
    timeout_ms: int = typer.Option(
        120_000,
        "--timeout-ms",
        min=100,
        max=3_600_000,
        help="Kill the command after this many milliseconds (default: 120000)",
    ),
) -> None:
    """List or run a preconfigured validation command (exact-match whitelist).

    Only commands written in ``validation.commands`` may run; the terminal and
    the WebUI console share the same inventory, so they cannot disagree about
    what is trusted.

    Examples:
        ih iterate validate --list
        ih iterate validate --list --json
        ih iterate validate lint
        ih iterate validate "pytest tests/ -q" --timeout-ms 300000
    """
    from iterate_harness.iterate.validate import (
        DEFAULT_TIMEOUT_MS,
        list_validation_commands,
        run_validation,
        validation_outcome,
    )

    command = _typer_optional_str(command)
    list_commands = _typer_flag(list_commands)
    as_json = _typer_flag(as_json)
    timeout_ms = _typer_int(timeout_ms)
    if timeout_ms <= 0:
        timeout_ms = DEFAULT_TIMEOUT_MS

    root = Path.cwd()
    if list_commands:
        if command:
            print(
                "Cannot combine a command with --list: list the inventory first, "
                "then run one of the listed commands.",
                file=sys.stderr,
            )
            raise typer.Exit(2)
        inventory = list_validation_commands(root)
        if as_json:
            print(
                json.dumps(
                    {
                        "projectRoot": str(root),
                        "source": inventory.source,
                        "configured": inventory.configured,
                        "reason": inventory.reason,
                        "commands": [
                            {"group": entry.group, "command": entry.command}
                            for entry in inventory.commands
                        ],
                        "problems": inventory.problems,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            raise typer.Exit(0)
        if not inventory.configured:
            print(inventory.reason, file=sys.stderr)
            for problem in inventory.problems:
                print(f"  problem: {problem}", file=sys.stderr)
            raise typer.Exit(0)
        print(f"Trusted validation commands ({len(inventory.commands)}):\n")
        for entry in inventory.commands:
            print(f"  [{entry.group}] {entry.command}")
        if inventory.problems:
            print("\nProblems:", file=sys.stderr)
            for problem in inventory.problems:
                print(f"  - {problem}", file=sys.stderr)
        raise typer.Exit(0)

    if not command:
        print(
            "Missing command. Run 'ih iterate validate --list' to see the trusted "
            "commands configured in iterate.config.yaml, then pass one exactly.",
            file=sys.stderr,
        )
        raise typer.Exit(2)

    result = run_validation(command, root, timeout_ms=timeout_ms)
    outcome = validation_outcome(
        allowed=result.allowed,
        timed_out=result.timed_out,
        exit_code=result.exit_code,
    )
    if as_json:
        print(
            json.dumps(
                {
                    "command": result.command,
                    "allowed": result.allowed,
                    "outcome": outcome,
                    "exitCode": result.exit_code,
                    "timedOut": result.timed_out,
                    "durationMs": result.duration_ms,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "rejectReason": result.reject_reason,
                    "truncated": result.truncated,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    if not result.allowed:
        if not as_json:
            print(result.reject_reason, file=sys.stderr)
        raise typer.Exit(1)
    output = (result.stdout or "").strip()
    if result.timed_out:
        if not as_json:
            print(
                f"Validation '{command}' timed out after {timeout_ms} ms "
                "and its process group was killed.",
                file=sys.stderr,
            )
        raise typer.Exit(1)
    if result.exit_code != 0:
        if not as_json:
            err = (result.stderr or "").strip()
            combined = f"{output}\n{err}".strip() if err else output
            print(
                combined or f"Validation '{command}' failed (exit code {result.exit_code}).",
                file=sys.stderr,
            )
        raise typer.Exit(result.exit_code)
    if not as_json:
        print(output or f"Validation '{command}' passed.")
    raise typer.Exit(0)


@iterate_app.command("sessions")
def iterate_sessions(
    limit: int = typer.Option(10, "--limit", min=1, max=50, help="Max sessions to show"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON"),
) -> None:
    """List saved iterate sessions for the current project.

    Examples:
        ih iterate sessions
        ih iterate sessions --limit 20
        ih iterate sessions --json
    """
    from iterate_harness.services.session_storage import list_session_snapshots

    # Normalize typer defaults so direct Python calls behave like the CLI.
    limit = _typer_int(limit)
    as_json = _typer_flag(as_json)

    cwd = str(Path.cwd())
    sessions = list_session_snapshots(cwd, limit=limit)
    if not sessions:
        print("No saved sessions found for this project.", file=sys.stderr)
        raise typer.Exit(0)

    if as_json:
        print(json.dumps(sessions, ensure_ascii=False, indent=2))
        return

    print(f"Saved sessions ({len(sessions)} found):\n")
    for i, session in enumerate(sessions, start=1):
        summary = session.get("summary", "(no summary)")[:60]
        model = session.get("model", "?")
        created = session.get("created_at", 0)
        msg_count = session.get("message_count", 0)
        sid = session.get("session_id", "?")
        try:
            from datetime import datetime, timezone
            ts = datetime.fromtimestamp(float(created), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except (OSError, ValueError, TypeError, OverflowError):
            ts = "unknown"
        print(f"  {i}. [{sid}] {summary}")
        print(f"     model={model}  messages={msg_count}  {ts}")
    print("\nResume with: ih iterate resume --session <id>")


@iterate_app.command("log")
def iterate_log(
    tail: int = typer.Option(20, "--tail", min=1, help="Show last N entries"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON instead of text"),
    trend: bool = typer.Option(
        False, "--trend", help="Show the cross-run finding trend summary instead of entries"
    ),
    replay: bool = typer.Option(
        False, "--replay", help="Replay the whole run chronologically (relative timestamps)"
    ),
) -> None:
    """View the append-only iterate decision log."""
    from iterate_harness.iterate import decision_log as iter_log
    from iterate_harness.iterate import replay as replay_mod
    from iterate_harness.iterate import trend_store

    # Normalize typer defaults so direct Python calls behave like the CLI.
    tail = _typer_int(tail)
    as_json = _typer_flag(as_json)
    trend = _typer_flag(trend)
    replay = _typer_flag(replay)

    if trend:
        summary = trend_store.summarize(str(Path.cwd()))
        if as_json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(trend_store.render_trend_summary(summary))
        return

    entries = iter_log.read_entries(str(Path.cwd()))
    if replay:
        print(replay_mod.render_replay(entries))
        return
    if as_json:
        print(json.dumps([e.__dict__ for e in entries], ensure_ascii=False, indent=2))
        return
    if not entries:
        print("Decision log is empty (.iterate/decision-log.jsonl).")
        return
    for entry in entries[-tail:]:
        data = json.dumps(entry.data, ensure_ascii=False) if entry.data else ""
        print(f"[{entry.timestamp}] r{entry.round} {entry.type} {data}".rstrip())
    print(f"({len(entries)} entries total)")


_TRIAGE_STATUS_LABELS = {
    "open": "open",
    "approve": "approved",
    "reject": "rejected",
    "ignore": "ignored",
}


def _normalize_triage_status(raw: str) -> str | None:
    """Map a CLI status word to the journal value (``""`` means no filter)."""
    token = (raw or "").strip().lower()
    if not token:
        return ""
    aliases = {
        "open": "open",
        "approve": "approve",
        "approved": "approve",
        "reject": "reject",
        "rejected": "reject",
        "ignore": "ignore",
        "ignored": "ignore",
    }
    return aliases.get(token)


def _triage_select(
    rows: Sequence[Any],
    selectors: Sequence[str],
    severity: str,
    dimension: str,
    file_pattern: str,
) -> list[Any] | None:
    """Resolve selectors/filters for a mutation; print a remedy and return None."""
    from iterate_harness.iterate import triage

    if not selectors and not (severity or dimension or file_pattern):
        print(
            "Nothing selected. Pass finding numbers (`ih iterate triage ignore 1,3`), "
            "`all`, or a filter (`--severity high`, `--dimension security`, `--file 'src/*.py'`).",
            file=sys.stderr,
        )
        return None
    try:
        chosen = triage.select_findings(
            rows,
            selectors=selectors,
            severity=severity,
            dimension=dimension,
            file_pattern=file_pattern,
        )
    except ValueError as exc:
        print(f"Invalid selection: {exc}", file=sys.stderr)
        return None
    if not chosen:
        print(
            "No findings matched the selectors/filters. "
            "Run `ih iterate triage list` to see the current numbers.",
            file=sys.stderr,
        )
        return None
    return chosen


def _render_triage_rows(rows: Sequence[Any]) -> str:
    """Render the triage table (one line per finding, stable numbers)."""
    if not rows:
        return "No findings recorded in .iterate/decision-log.jsonl."
    lines = [
        f"Findings ({len(rows)}):",
        "",
        f"{'#':>3}  {'SEVERITY':<8}  {'STATUS':<9}  {'DIMENSION':<18}  FINDING",
    ]
    missing_filter = False
    for row in rows:
        status = _TRIAGE_STATUS_LABELS.get(row.status, row.status)
        if row.status == "ignore" and not row.effective:
            status += "?"
            missing_filter = True
        location = f"{row.file}:{row.line}" if row.line else row.file
        summary = " ".join(str(row.summary or "").split())
        if len(summary) > 90:
            summary = summary[:87] + "..."
        lines.append(
            f"{row.index:>3}  {row.severity[:8]:<8}  {status:<9}  "
            f"{row.dimension[:18]:<18}  {location} — {summary}"
        )
    lines.append("")
    lines.append("Ignore: ih iterate triage ignore <numbers|all> [--reason TEXT]")
    lines.append("Undo:   ih iterate triage restore <numbers|all>")
    if missing_filter:
        lines.append(
            "Note: `ignored?` means a journal decision exists but the engine filter entry "
            "is missing — re-run `ignore` to make it effective."
        )
    return "\n".join(lines)


def _render_ignore_result(result: Any, *, dry_run: bool) -> str:
    if not dry_run and not result.applied:
        lines = [
            "Triage ignore failed — nothing was changed.",
            "The filter entries this call wrote were rolled back, so no finding is "
            "hidden without a record.",
        ]
        if result.journal_error:
            lines.append(f"Error: journal record failed ({result.journal_error})")
        return "\n".join(lines)
    lines = [
        ("Dry run — nothing written." if dry_run else "Triage ignore applied."),
        f"Requested {result.requested} finding(s): added {len(result.added)}, "
        f"already filtered {result.already}.",
    ]
    for finding in result.added:
        location = (
            f"{finding['file']}:{finding['line']}" if finding.get("line") else finding["file"]
        )
        lines.append(f"  + {location} [{finding['dimension']}]")
    if result.config:
        lines.append(f"Config bridge: updated {result.config}")
    elif result.config_reason:
        lines.append(f"Config bridge: {result.config_reason}")
    if result.journaled:
        lines.append(f"Journal: recorded {result.journaled} decision(s)")
    if result.journal_error:
        lines.append(f"Warning: journal record failed ({result.journal_error})")
    if result.decision_log_error:
        lines.append(f"Warning: audit entry not written ({result.decision_log_error})")
    if not dry_run:
        lines.append("")
        lines.append(
            "Next round: these findings are filtered. "
            "Undo with `ih iterate triage restore <numbers>`."
        )
    return "\n".join(lines)


def _render_restore_result(result: Any, rows: Sequence[Any], *, dry_run: bool) -> str:
    lines = [
        ("Dry run — nothing written." if dry_run else "Triage restore applied."),
        f"Requested {result.requested} finding(s); "
        f"{'would remove' if dry_run else 'removed'} {result.removed} personalization "
        f"entr(ies) and {result.config_removed} config bridge entr(ies).",
    ]
    for row in rows:
        location = f"{row.file}:{row.line}" if row.line else row.file
        lines.append(f"  - {location} [{row.dimension}]")
    if result.config:
        lines.append(f"Config bridge: updated {result.config}")
    if result.journal_error:
        lines.append(f"Warning: journal clear failed ({result.journal_error})")
    if result.decision_log_error:
        lines.append(f"Warning: audit entry not written ({result.decision_log_error})")
    if not result.removed and not result.config_removed:
        lines.append(
            "No machine-added filter entries matched (a hand-written known_intentional "
            "entry is left untouched on purpose)."
        )
    return "\n".join(lines)


@triage_app.command("list")
def iterate_triage_list(
    severity: str = typer.Option("", "--severity", help="Only findings at this severity (critical|high|medium|low)"),
    dimension: str = typer.Option("", "--dimension", help="Only findings in this dimension"),
    file_pattern: str = typer.Option(
        "", "--file", help="Only findings in this file (exact path, or a glob such as src/*.py)"
    ),
    status: str = typer.Option(
        "",
        "--status",
        help="Only findings in this triage state (open|approved|rejected|ignored)",
    ),
    limit: int = typer.Option(0, "--limit", min=0, help="Show at most N findings (0 = all)"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON for scripts and CI"),
) -> None:
    """List the latest run's findings with their triage state.

    The table is the console equivalent of the WebUI Runs page: each row has a
    stable number you can pass to ``ignore`` / ``restore``. ``ignored`` means
    the engine filter will drop that finding from the next round; ``ignore?``
    means a decision was recorded but its filter entry is missing (re-run
    ``ignore`` to make it effective).

    Examples:
        ih iterate triage list
        ih iterate triage list --severity high --status open
        ih iterate triage list --json
    """
    from iterate_harness.iterate import triage

    severity = _typer_str(severity)
    dimension = _typer_str(dimension)
    file_pattern = _typer_str(file_pattern)
    status = _typer_str(status)
    limit = _typer_int(limit)
    as_json = _typer_flag(as_json)

    normalized = _normalize_triage_status(status)
    if status and normalized is None:
        raise typer.BadParameter(
            f"unknown status {status!r}; expected open, approved, rejected, or ignored"
        )
    rows = triage.triage_report(
        Path.cwd(),
        severity=severity,
        dimension=dimension,
        file_pattern=file_pattern,
        status=normalized or "",
        limit=limit,
    )
    if as_json:
        payload = {
            "findings": [row.to_dict() for row in rows],
            "total": len(rows),
            "open": sum(1 for row in rows if row.status == triage.STATUS_OPEN),
            "ignored": sum(1 for row in rows if row.status == triage.STATUS_IGNORED),
            "approved": sum(1 for row in rows if row.status == triage.STATUS_APPROVED),
            "rejected": sum(1 for row in rows if row.status == triage.STATUS_REJECTED),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(_render_triage_rows(rows))
    if not rows:
        print(
            "No findings match. Run `ih iterate review` first, or drop the filters.",
            file=sys.stderr,
        )


@triage_app.command("ignore")
def iterate_triage_ignore(
    selectors: Optional[list[str]] = typer.Argument(
        None, help="Finding numbers from `triage list` (1, 3-5) or 'all'"
    ),
    reason: str = typer.Option("", "--reason", help="Why these findings are intentional (recorded)"),
    severity: str = typer.Option("", "--severity", help="Select every finding at this severity"),
    dimension: str = typer.Option("", "--dimension", help="Select every finding in this dimension"),
    file_pattern: str = typer.Option("", "--file", help="Select findings in this file (path or glob)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would change without writing"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON for scripts and CI"),
) -> None:
    """Mark findings as intentional so the engine stops reporting them.

    Writes the same stores the review filter reads (personalization +
    ``iterate.config.yaml``), records a WebUI-journal decision, and appends an
    audit entry to the decision log. The finding disappears from the next
    round; ``ih iterate triage restore`` reverses it. With no selector and no
    filter this refuses to act — "ignore everything" must be the explicit
    word ``all``.

    Examples:
        ih iterate triage ignore 1,4-6 --reason "generated code"
        ih iterate triage ignore all --severity low
        ih iterate triage ignore --dimension maintainability --dry-run
    """
    from iterate_harness.iterate import triage

    raw_selectors = _typer_default(selectors)
    selector_list: list[str] = (
        [str(item) for item in raw_selectors] if isinstance(raw_selectors, list) else []
    )
    reason = _typer_str(reason)
    severity = _typer_str(severity)
    dimension = _typer_str(dimension)
    file_pattern = _typer_str(file_pattern)
    dry_run = _typer_flag(dry_run)
    as_json = _typer_flag(as_json)

    rows = triage.triage_report(Path.cwd())
    chosen = _triage_select(rows, selector_list, severity, dimension, file_pattern)
    if as_json:
        if chosen is None:
            print(json.dumps({"error": "no findings matched the selectors/filters"}, ensure_ascii=False))
            raise typer.Exit(1)
        result = triage.ignore_findings(Path.cwd(), chosen, reason=reason, dry_run=dry_run)
        print(
            json.dumps(
                {
                    "findings": [row.to_dict() for row in chosen],
                    "result": result.to_dict(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        if not dry_run and not result.applied:
            raise typer.Exit(1)
        return
    if chosen is None:
        raise typer.Exit(1)
    result = triage.ignore_findings(Path.cwd(), chosen, reason=reason, dry_run=dry_run)
    print(_render_ignore_result(result, dry_run=dry_run))
    if not dry_run and not result.applied:
        raise typer.Exit(1)


@triage_app.command("restore")
def iterate_triage_restore(
    selectors: Optional[list[str]] = typer.Argument(
        None, help="Finding numbers from `triage list` (1, 3-5) or 'all'"
    ),
    severity: str = typer.Option("", "--severity", help="Select every finding at this severity"),
    dimension: str = typer.Option("", "--dimension", help="Select every finding in this dimension"),
    file_pattern: str = typer.Option("", "--file", help="Select findings in this file (path or glob)"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would change without writing"),
    as_json: bool = typer.Option(False, "--json", help="Emit JSON for scripts and CI"),
) -> None:
    """Undo a permanent ignore (and clear its recorded decision).

    Removes only entries triage itself added (the machine marker), so a
    hand-written ``known_intentional`` entry with the same key survives and
    the finding stays filtered. Also lifts the bridge entry in
    ``iterate.config.yaml`` and clears the WebUI journal record.

    Examples:
        ih iterate triage restore 2
        ih iterate triage restore all --severity low
    """
    from iterate_harness.iterate import triage

    raw_selectors = _typer_default(selectors)
    selector_list: list[str] = (
        [str(item) for item in raw_selectors] if isinstance(raw_selectors, list) else []
    )
    severity = _typer_str(severity)
    dimension = _typer_str(dimension)
    file_pattern = _typer_str(file_pattern)
    dry_run = _typer_flag(dry_run)
    as_json = _typer_flag(as_json)

    rows = triage.triage_report(Path.cwd())
    chosen = _triage_select(rows, selector_list, severity, dimension, file_pattern)
    if as_json:
        if chosen is None:
            print(json.dumps({"error": "no findings matched the selectors/filters"}, ensure_ascii=False))
            raise typer.Exit(1)
        result = triage.restore_findings(Path.cwd(), chosen, dry_run=dry_run)
        print(
            json.dumps(
                {
                    "findings": [row.to_dict() for row in chosen],
                    "result": result.to_dict(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if chosen is None:
        raise typer.Exit(1)
    result = triage.restore_findings(Path.cwd(), chosen, dry_run=dry_run)
    print(_render_restore_result(result, chosen, dry_run=dry_run))


@iterate_app.command("trend")
def iterate_trend(
    top: int = typer.Option(
        20, "--top", min=1, max=500, help="How many open/stubborn findings to list"
    ),
    history: int = typer.Option(
        20, "--history", min=1, max=500, help="How many finished runs to show (newest last)"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the structured report as JSON"),
    fail_on_regression: bool = typer.Option(
        False,
        "--fail-on-regression",
        help="Exit 1 when the latest run reintroduced a previously fixed finding",
    ),
    fail_on_new: str = typer.Option(
        "",
        "--fail-on-new",
        help="Exit 1 when the latest run added a finding at/above this severity "
        "(none|low|medium|high|critical)",
    ),
) -> None:
    """Show the cross-run trend: new/fixed/regressed findings per finished run.

    Reads the decision log (one ``report`` entry per finished run) and the
    trend library, so it works on historical runs too. Use ``--fail-on-*`` as
    a CI gate for "did this change make things worse".
    """
    from iterate_harness.iterate import trend_report

    top = _typer_int(top)
    history = _typer_int(history)
    as_json = _typer_flag(as_json)
    fail_on_regression = _typer_flag(fail_on_regression)
    level = (fail_on_new or "").strip().lower()
    if level and level not in trend_report.SEVERITY_ORDER:
        raise typer.BadParameter(
            f"unknown severity {fail_on_new!r}; expected one of "
            f"{', '.join(trend_report.SEVERITY_ORDER)}"
        )

    report = trend_report.build_trend_report(Path.cwd(), history=history, top=top)
    if as_json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(trend_report.render_trend_report(report))

    failed = False
    if fail_on_regression:
        regressions = trend_report.regression_count(report)
        if regressions:
            print(
                f"trend gate: {regressions} regression(s) in the latest run",
                file=sys.stderr,
            )
            failed = True
    if level:
        count = trend_report.new_findings_at_or_above(report, level)
        if count:
            print(
                f"trend gate: {count} new finding(s) at or above {level}",
                file=sys.stderr,
            )
            failed = True
    if failed:
        raise typer.Exit(1)


@iterate_app.command("diff")
def iterate_diff(
    from_index: int = typer.Option(
        0,
        "--from",
        min=0,
        help="Earlier run index (1-based, as shown by `ih iterate trend`; default: the run before last)",
    ),
    to_index: int = typer.Option(
        0,
        "--to",
        min=0,
        help="Later run index (1-based; default: the last run)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the structured comparison as JSON"),
) -> None:
    """Compare two finished runs: what appeared, disappeared or came back.

    Classifies each finding by fingerprint against the earlier run
    (new / fixed / regressed / unchanged). Regressions use the trend library's
    fixed records, so a finding that was fixed earlier and is present again is
    a regression, not "new".

    Examples:
        ih iterate diff
        ih iterate diff --from 2 --to 5
        ih iterate diff --json
    """
    from iterate_harness.iterate import trend_report

    from_index = _typer_int(from_index)
    to_index = _typer_int(to_index)
    as_json = _typer_flag(as_json)

    try:
        report = trend_report.build_run_diff(
            Path.cwd(),
            from_index=from_index or None,
            to_index=to_index or None,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if as_json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return
    print(trend_report.render_run_diff(report))


@iterate_app.command("gate")
def iterate_gate() -> None:
    """The last recipe-gate answer this project recorded (two-way scenario ④).

    Reads this project's decision log, not the engine: the question is "what did the loop publish",
    and it has to keep answering after a chain break somewhere else. The in-session `/iterate gate`
    calls the same function, so the two surfaces cannot answer differently — and a project that has
    never run such a round is told that is absence, not a pass.
    """
    from iterate_harness.iterate import glasspane_recipe

    print(glasspane_recipe.render_gate_state(Path.cwd()))


@iterate_app.command("glasspane-ledger")
def iterate_glasspane_ledger(
    ledger_path: str = typer.Argument(
        "",
        help="Absolute path of the decision log the GlassPane harness wrote, to link it as this "
        "project's fix evidence. Leave it empty to only show where fix evidence is read from today.",
    ),
) -> None:
    """Show — or record — which decision log this project's fix evidence is cited from (scenario ③).

    With a path it links that ledger, but only after the whole chain verifies: a hand-off that is
    stored first would turn every later round into a refusal, and the operator would hear about it
    mid-run. A refusal exits 1 here (a terminal needs the shell's own signal) while the in-session
    `/iterate glasspane-ledger` returns the same wording as an answer.
    """
    from iterate_harness.iterate import glasspane_recipe

    if not ledger_path.strip():
        print(glasspane_recipe.render_ledger_link(Path.cwd()))
        return
    try:
        answer = glasspane_recipe.render_link_success(Path.cwd(), Path(ledger_path).expanduser())
    except glasspane_recipe.RecipeError as error:
        print(glasspane_recipe.format_recipe_error(error), file=sys.stderr)
        raise typer.Exit(1) from error
    print(answer)


@iterate_app.command("agents")
def iterate_agents(
    as_json: bool = typer.Option(False, "--json", help="Emit the roster as JSON"),
    tail: int = typer.Option(
        2000, "--tail", min=0, max=20000, help="Bytes of output tail per worker (0 = omit tails)"
    ),
    status: str = typer.Option(
        "", "--status", help="Filter by status: running | completed | failed | killed"
    ),
    limit: int = typer.Option(200, "--limit", min=1, max=500, help="Max workers to list"),
    max_lines: int = typer.Option(
        200, "--max-lines", min=1, max=1000, help="Cap on printed roster lines"
    ),
    stop: str = typer.Option(
        "",
        "--stop",
        help="Stop one worker by task id or swarm identity (name@team) instead of listing",
    ),
    confirm: bool = typer.Option(
        False, "--confirm", help="Really stop the worker named by --stop"
    ),
) -> None:
    """List every worker the harness is tracking — or stop one of them.

    The roster is built from the task manager, the one store every backend
    writes to: subprocess teammates, in-process teammates and shell tasks
    all appear as rows with their own status, elapsed time, output size and
    the tail of what they last said. Sorted running first, longest-running
    first, so a hung worker is the first row instead of the last.

    ``--stop ID --confirm`` is the same stop path the engine's own tooling
    uses (process-group signal for subprocesses, graceful cancellation for
    in-process teammates). Without ``--confirm`` a stop is refused: a
    mistyped id must not be one keystroke from killing a worker.

    Exit codes: 0 on success, 1 when a stop was requested and could not be
    carried out, 2 for a missing ``--confirm``.
    """
    import asyncio

    from iterate_harness.swarm import roster

    as_json = _typer_flag(as_json)
    tail = _typer_int(tail)
    limit = _typer_int(limit)
    max_lines = _typer_int(max_lines)
    stop_key = (stop or "").strip()
    confirm = _typer_flag(confirm)

    if stop_key:
        if not confirm:
            print(
                f"refusing to stop {stop_key!r} without --confirm",
                file=sys.stderr,
            )
            raise typer.Exit(2)
        outcome = asyncio.run(roster.stop_agent(stop_key))
        state = str(outcome.get("status") or "error")
        message = str(outcome.get("message") or "")
        if as_json:
            print(json.dumps(outcome, ensure_ascii=False, indent=2))
        else:
            print(message or state)
        if state in ("stopped", "not_found", "already_terminal"):
            raise typer.Exit(0)
        raise typer.Exit(1)

    selected = (status or "").strip().lower() or None
    if selected is not None and selected not in roster.KNOWN_STATUSES:
        raise typer.BadParameter(
            f"unknown status {status!r}; expected one of "
            + "|".join(sorted(roster.KNOWN_STATUSES))
        )

    view = roster.build_roster(tail_bytes=tail, max_agents=limit, status=selected)
    if as_json:
        print(roster.roster_as_json(view))
    else:
        if not view["agents"]:
            print("没有正在运行或记录在册的子代理。")
        else:
            print(
                "在跑 %s / 失败 %s / 已停止 %s / 完成 %s（共 %s 条）"
                % (
                    view["running"],
                    view["failed"],
                    view["killed"],
                    view["completed"],
                    view["total"],
                )
            )
            print()
            print(roster.render_roster_text(view, max_lines=max_lines))
            for agent in view["agents"][:10]:
                if agent.get("tail"):
                    print(f"\n[{agent['id']}] {agent.get('description') or agent.get('agent_id')}")
                    for line in agent["tail"].splitlines()[:8]:
                        print(f"    {line}")
        if view["truncated"]:
            print(
                f"（还有 {view['total'] - len(view['agents'])} 条未显示，用 --limit 调大）",
                file=sys.stderr,
            )


@iterate_app.command("report")
def iterate_report(
    github: bool = typer.Option(
        False, "--github", help="Emit GitHub Actions workflow commands (PR annotations)"
    ),
    pr: bool = typer.Option(
        False, "--pr", help="Post/update the report as a PR comment via the gh CLI (degrades gracefully)"
    ),
    github_summary: bool | None = typer.Option(
        None,
        "--github-summary/--no-github-summary",
        help=(
            "Append the Markdown report to $GITHUB_STEP_SUMMARY "
            "(default: auto when GitHub set it)"
        ),
    ),
    html_out: str = typer.Option(
        "",
        "--html",
        help="Write a self-contained single-file HTML report (path or '-' for default .iterate/report.html)",
    ),
    serve: bool = typer.Option(
        False,
        "--serve",
        help="Serve the HTML report + replay page on a local HTTP server (opens the browser)",
    ),
    serve_port: int = typer.Option(
        0, "--serve-port", help="Port for --serve (default: OS-assigned ephemeral port)"
    ),
    persist: bool = typer.Option(
        False,
        "--serve-persist",
        help="Keep the --serve server running until Ctrl+C (default: stop after one request)",
    ),
    fail_on: str = typer.Option(
        "high",
        "--fail-on",
        help="Severity gate for the exit code: none|low|medium|high|critical",
    ),
    lang: str = typer.Option(
        "",
        "--lang",
        help="Report language: en|zh (default: config.language or 'en'; --lang overrides config)",
    ),
    csv_out: str = typer.Option(
        "",
        "--csv",
        help="Write findings as CSV (path or '-' for .iterate/report.csv)",
    ),
) -> None:
    """Render the final iterate report from the decision log (CI mode).

    Exit code is 1 when any finding is at or above --fail-on severity;
    a missing or malformed report degrades to an empty report (exit 0).
    Use --html --serve to view the report + round-replay in a browser.
    """
    # Normalize typer OptionInfo defaults so direct Python calls (tests /
    # embedding) behave like the CLI: OptionInfo is always truthy, which
    # would otherwise make every boolean flag evaluate True.
    github = _typer_flag(github)
    pr = _typer_flag(pr)
    github_summary = _typer_optional_flag(github_summary)
    serve = _typer_flag(serve)
    persist = _typer_flag(persist)
    serve_port = _typer_int(serve_port)
    html_out = _typer_str(html_out)
    fail_on = _typer_str(fail_on)
    lang = _typer_str(lang)
    csv_out = _typer_str(csv_out)

    from iterate_harness.iterate import ci_report, html_report, pr_comment, report_server
    from iterate_harness.iterate import decision_log as iter_log

    # Resolve the effective report language: explicit --lang wins over the
    # project config's `language` field; both fall back to English.
    language = lang
    if language == "":
        try:
            from iterate_harness.iterate.config_loader import load_effective_config

            effective = load_effective_config(str(Path.cwd()))
            language = effective.config.language
        except Exception:
            language = ""
    language = (language or "en").strip().lower()
    if language not in ci_report.SUPPORTED_LANGUAGES:
        allowed = "|".join(ci_report.SUPPORTED_LANGUAGES)
        raise typer.BadParameter(f"must be one of: {allowed} (got '{lang}')")

    threshold = fail_on.strip().lower()
    if threshold not in ci_report.SEVERITY_ORDER:
        allowed = "|".join(ci_report.SEVERITY_ORDER)
        raise typer.BadParameter(f"must be one of: {allowed} (got '{fail_on}')")

    entries = iter_log.read_entries(str(Path.cwd()))
    report_entry = ci_report.latest_report_entry(entries)
    if report_entry is None:
        print(
            "No report entry in the decision log yet "
            "(run `ih iterate review` or `ih iterate run` first).",
            file=sys.stderr,
        )
        # A missing report is "not measured", never "passed": CI with a gate
        # used to print this warning and exit 0, marking the check green even
        # though the review crashed before writing anything.
        if threshold != "none":
            raise typer.Exit(2)
    summary = ci_report.ReportSummary.from_entry(report_entry)
    gate = ci_report.threshold_gate(report_entry)

    if html_out or serve:
        # ``--serve`` implies the HTML + replay artifacts: previously the whole
        # serve block was nested inside ``if html_out``, so `--serve` alone
        # printed the text report, opened no server, and exited 0 silently.
        _write_html_report(html_report, entries, html_out or "-")
        if serve:
            _write_html_replay(html_report, entries)
            report_server.serve_report(
                Path.cwd() / ".iterate",
                port=serve_port,
                oneshot=not persist,
                open_browser=True,
            )

    if github:
        print(ci_report.render_github(summary))
    if pr:
        # ``--fail-on none`` reaches here with no report entry at all, and used to post
        # "No findings recorded." — an unmeasured run reading as a clean one. Handing the
        # renderer the log it rendered from lets the registered report-render provider
        # refuse that instead (it declares ``requires: ["decision-log"]``).
        body = pr_comment.render_markdown(summary, gate, decision_log=entries)
        result = pr_comment.post_pr_comment(body, str(Path.cwd()))
        print(f"PR comment: {result}", file=sys.stderr)
    if ci_report.step_summary_enabled(github_summary):
        # GitHub's job summary is the PR-comment report without needing a PR:
        # same renderer, same marker, same "unmeasured is not clean" refusal.
        # The write is additive — the exit code below is unaffected.
        step_body = pr_comment.render_markdown(summary, gate, decision_log=entries)
        step_target = ci_report.append_step_summary(step_body)
        if step_target is None:
            print(
                "GitHub step summary: skipped (GITHUB_STEP_SUMMARY is unset or unwritable).",
                file=sys.stderr,
            )
        else:
            print(f"GitHub step summary: {step_target}", file=sys.stderr)
    if not github and not pr:
        print(ci_report.render_text(summary, gate, language=language))
    if csv_out:
        csv_path = csv_out if csv_out != "-" else str(Path.cwd() / ".iterate" / "report.csv")
        csv_result = ci_report.render_csv(summary, csv_path)
        print(f"CSV report: {csv_result}", file=sys.stderr)
    exit_code = max(
        ci_report.severity_gate(summary, threshold),
        ci_report.threshold_exit_code(gate),
    )
    raise typer.Exit(exit_code)


# ---- unattended automation subcommands (schedule / hook / cron) ----

@iterate_app.command("schedule")
def iterate_schedule(
    action: str = typer.Argument(
        ..., help="Action: add|remove|status (add upserts the quick-review cron job)"
    ),
    cron: str = typer.Option(
        "", "--cron", help="5-field cron expression, e.g. '0 9 * * 1-5' (required for add)"
    ),
    ref: str = typer.Option("HEAD", "--ref", help="Git ref used as the --changed baseline"),
    rounds: int = typer.Option(
        3, "--rounds", min=1, max=20, help="Quick-review round cap for scheduled runs"
    ),
    mode: str = typer.Option(
        "dry-run", "--mode", help="Dry-run|normal (normal applies AI fixes automatically)"
    ),
    timeout: int = typer.Option(
        DEFAULT_SCHEDULE_TIMEOUT_SECONDS,
        "--timeout",
        min=60,
        max=7200,
        help="Max seconds a scheduled run may take before it is killed (60-7200)",
    ),
    timezone: str | None = typer.Option(
        None,
        "--timezone",
        help="IANA timezone for evaluating the cron expression (default: UTC)",
    ),
) -> None:
    """Manage the unattended scheduled quick-review cron job. [schedule]"""
    from iterate_harness.iterate import batch as iterate_batch_mod

    # Normalize typer defaults so direct Python calls behave like the CLI.
    action = _typer_str(action).strip().lower()
    cron = _typer_str(cron)
    ref = _typer_str(ref)
    rounds = _typer_int(rounds)
    mode = _typer_str(mode)
    timeout = _typer_int(timeout)
    timezone = _typer_optional_str(timezone)

    if action not in ("add", "remove", "status"):
        raise typer.BadParameter("action must be add|remove|status")

    if action == "add":
        if not cron.strip():
            raise typer.BadParameter("--cron is required for 'schedule add'")
        try:
            job = iterate_batch_mod.install_schedule(
                cwd=str(Path.cwd()),
                schedule=cron,
                ref=ref,
                rounds=rounds,
                mode=mode,
                timeout=timeout,
                timezone=timezone or None,
            )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        print(
            f"Scheduled job {job['name']}: {job['schedule']} -> {job['command']}"
            f" (cwd={job['cwd']}, timeout={job['timeout']}s)"
        )
    elif action == "remove":
        removed = iterate_batch_mod.remove_schedule()
        print("Scheduled quick-review job removed." if removed else "No scheduled quick-review job found.")
    else:  # status
        status = iterate_batch_mod.schedule_status()
        if status is None or status.get("job") is None:
            print("No scheduled quick-review job. Use `ih iterate schedule add --cron '...'`.")
        else:
            job = status["job"]
            last = status.get("lastRun")
            print(f"Job:        {job['name']}")
            print(f"Schedule:   {job['schedule']}" + (f" ({job['timezone']})" if job.get("timezone") else ""))
            print(f"Command:    {job['command']}")
            print(f"CWD:        {job['cwd']}")
            print(f"Timeout:    {job['timeout']}s")
            if last:
                print(
                    f"Last run:   {last.get('finished_at', last.get('started_at', '?'))} "
                    f"(status={last.get('status', '?')})"
                )
            else:
                print("Last run:   never")


@iterate_app.command("hook")
def iterate_hook(
    action: str = typer.Argument(
        ..., help="Action: install|uninstall|status (git pre-commit auto-review hook)"
    ),
    fail_on: str = typer.Option(
        "low", "--fail-on", help="Block commit at severity: none|low|medium|high|critical"
    ),
) -> None:
    """Manage the git pre-commit hook that gate-keeps commits on findings. [hook]"""
    from iterate_harness.iterate import git_hook

    # Normalize typer defaults so direct Python calls behave like the CLI.
    action = _typer_str(action).strip().lower()
    fail_on = _typer_str(fail_on)

    if action not in ("install", "uninstall", "status"):
        raise typer.BadParameter("action must be install|uninstall|status")

    try:
        if action == "install":
            target = git_hook.install_hook(Path.cwd(), fail_on=fail_on)
            print(f"Pre-commit hook installed: {target}")
        elif action == "uninstall":
            removed = git_hook.uninstall_hook(Path.cwd())
            print("Pre-commit hook removed." if removed else "No managed hook to remove.")
        else:  # status
            status = git_hook.hook_status(Path.cwd())
            if status.get("error"):
                print(f"Hook: not installed ({status['error']})")
            elif status.get("installed"):
                print(f"Hook: installed at {status['path']} (managed by iterate)")
                print(f"Skip: {status.get('skippable', '')}")
            else:
                print(f"Hook: not installed (path={status.get('path')})")
    except git_hook.HookError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)


@iterate_app.command("cron")
def iterate_cron(
    action: str = typer.Argument(
        ..., help="Action: start|stop|status|history (background cron scheduler daemon)"
    ),
    limit: int = typer.Option(
        20, "--limit", min=1, max=200, help="Number of history entries to show (history action)"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Manage the background cron scheduler daemon that executes scheduled jobs. [cron]"""
    from iterate_harness.services import cron_scheduler

    # Normalize typer defaults so direct Python calls behave like the CLI.
    action = _typer_str(action).strip().lower()
    limit = _typer_int(limit)
    as_json = _typer_flag(as_json)

    if action not in ("start", "stop", "status", "history"):
        raise typer.BadParameter("action must be start|stop|status|history")

    if action == "start":
        try:
            pid = cron_scheduler.start_daemon()
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            raise typer.Exit(1) from exc
        print(f"Scheduler started (pid={pid}).")
    elif action == "stop":
        stopped = cron_scheduler.stop_scheduler()
        print("Scheduler stopped." if stopped else "Scheduler was not running.")
    elif action == "status":
        status = cron_scheduler.scheduler_status()
        if as_json:
            print(json.dumps(status, ensure_ascii=False, indent=2))
        else:
            print(f"Running:       {status['running']}" + (f" (pid={status['pid']})" if status["pid"] else ""))
            print(f"Enabled jobs:  {status['enabled_jobs']}/{status['total_jobs']}")
            print(f"Log file:      {status['log_file']}")
            print(f"History file:  {status['history_file']}")
    else:  # history
        entries = cron_scheduler.load_history(limit=limit)
        if as_json:
            print(json.dumps(entries, ensure_ascii=False, indent=2))
        elif not entries:
            print("No cron job executions recorded yet.")
        else:
            for entry in entries:
                started = entry.get("started_at", "?")
                status_value = entry.get("status", "?")
                name = entry.get("name", entry.get("jobName", "?"))
                print(f"{started}  {status_value:<10} {name}")


def _typer_default(value: object) -> object:
    """Unwrap a typer ``OptionInfo``/``ArgumentInfo`` placeholder to its default.

    Calling a typer command function directly (tests / embedding) passes the
    declared ``typer.Option``/``typer.Argument`` placeholder object instead of
    a plain value whenever the caller omits that parameter. Placeholders are
    always truthy, so every command that can be invoked from Python must
    normalize them through these helpers.
    """
    from typer.models import ArgumentInfo, OptionInfo

    if isinstance(value, (OptionInfo, ArgumentInfo)):
        return value.default
    return value


def _typer_flag(value: object) -> bool:
    """Normalize a typer OptionInfo default to a plain bool."""
    return bool(_typer_default(value))


def _typer_optional_flag(value: object) -> bool | None:
    """Normalize a tri-state typer flag, preserving ``None`` (auto)."""
    raw = _typer_default(value)
    return None if raw is None else bool(raw)


def _typer_int(value: object) -> int:
    """Normalize a typer OptionInfo default to a plain int."""
    raw = _typer_default(value)
    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError:
            return 0
    return 0


def _typer_str(value: object) -> str:
    """Normalize a typer OptionInfo default to a plain str (None -> ``""``)."""
    raw = _typer_default(value)
    return str(raw) if raw is not None else ""


def _typer_optional_str(value: object) -> str | None:
    """Normalize a typer OptionInfo default to ``str | None`` (preserving None)."""
    raw = _typer_default(value)
    return str(raw) if raw is not None else None


def _write_html_report(html_report: ModuleType, entries: list[DecisionLogEntry], html_out: str) -> None:
    """Render and write the single-file HTML report for this project."""
    page = html_report.build_html_report(entries)
    if page is None:
        print("No report entry to render as HTML.", file=sys.stderr)
        return
    target = Path(html_out) if html_out != "-" else Path.cwd() / ".iterate" / "report.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page, encoding="utf-8")
    print(f"HTML report written: {target}")


def _write_html_replay(html_report: ModuleType, entries: list[DecisionLogEntry]) -> None:
    """Render and write the interactive round-replay page (--serve companion)."""
    page = html_report.build_replay_page(entries)
    if page is None:
        print("No decision-log entries to replay.", file=sys.stderr)
        return
    target = Path.cwd() / ".iterate" / "replay.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page, encoding="utf-8")
    print(f"Replay page written: {target}")


# ---- web subcommands ----

@web_app.command("serve")
def web_serve(
    project_root: str = typer.Option(
        "",
        "--project",
        help="Iterate project root (default: current working directory)",
    ),
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        help="Bind host (default: loopback only — do not expose publicly)",
    ),
    port: int = typer.Option(
        0,
        "--port",
        help="Port (default: OS-assigned ephemeral port)",
    ),
    no_browser: bool = typer.Option(
        False,
        "--no-browser",
        help="Do not open the browser automatically",
    ),
) -> None:
    """Start the WebUI management console (FastAPI + React frontend).

    Serves the dashboard, runs timeline, trend, run comparison, the recipe gate,
    scheduled reviews, the capability inventory, the environment self-check,
    the audit trail, the project memory bank, the lifecycle-hook inventory and
    hook-execution trail, the permission policy and decision simulator, the
    defensive-kernel guard and rollback journal, checkpoints, budget, config,
    and reports on a local
    loopback address and opens the browser. The backend
    binds to 127.0.0.1 by default and never exposes itself externally.
    """
    from iterate_harness.web.api import serve as web_serve_backend

    # Normalize typer defaults so direct Python calls behave like the CLI.
    project_root = _typer_str(project_root)
    host = _typer_str(host) or "127.0.0.1"
    port = _typer_int(port)

    root = project_root or str(Path.cwd())
    root_path = Path(root).resolve()
    if not root_path.is_dir():
        print(f"Project root not found: {root_path}", file=sys.stderr)
        raise typer.Exit(code=1)

    web_serve_backend(
        project_root=root_path,
        host=host,
        port=port,
        open_browser=not _typer_flag(no_browser),
    )


# ---- auth subcommands ----

# Mapping from provider name to human-readable label for interactive prompts.
# Aligned with the canonical provider names in api/registry.py — the iterate
# review/fix loop only needs direct API-key providers (no subscription/OAuth flows).
_PROVIDER_LABELS: dict[str, str] = {
    "anthropic": "Anthropic (Claude API)",
    "openai": "OpenAI / compatible",
    "deepseek": "DeepSeek",
    "dashscope": "Alibaba DashScope (Qwen)",
    "moonshot": "Moonshot (Kimi)",
    "gemini": "Google Gemini",
    "minimax": "MiniMax",
    "zhipu": "Zhipu AI (GLM)",
    "siliconflow": "SiliconFlow",
    "nvidia": "NVIDIA NIM",
    "orcarouter": "OrcaRouter",
    "ollama": "Ollama (local)",
}

_AUTH_SOURCE_LABELS: dict[str, str] = {
    "anthropic_api_key": "Anthropic API key",
    "openai_api_key": "OpenAI API key",
    "deepseek_api_key": "DeepSeek API key",
    "dashscope_api_key": "DashScope API key",
    "moonshot_api_key": "Moonshot API key",
    "gemini_api_key": "Gemini API key",
    "minimax_api_key": "MiniMax API key",
    "zhipu_api_key": "Zhipu AI API key",
    "siliconflow_api_key": "SiliconFlow API key",
    "nvidia_api_key": "NVIDIA API key",
    "orcarouter_api_key": "OrcaRouter API key",
    "local": "Local endpoint (no API key)",
}


def _can_use_questionary() -> bool:
    """Return True when a real interactive terminal is available."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False
    if sys.stdin is not sys.__stdin__ or sys.stdout is not sys.__stdout__:
        return False
    try:
        import questionary  # noqa: F401
    except ImportError:
        return False
    return True


def _select_with_questionary(
    title: str,
    options: list[tuple[str, str]],
    *,
    default_value: str | None = None,
) -> str:
    import questionary

    choices = [
        questionary.Choice(
            title=label,
            value=value,
            checked=(value == default_value),
        )
        for value, label in options
    ]
    result = questionary.select(title, choices=choices, default=default_value).ask()
    if result is None:
        raise typer.Abort()
    return str(result)


def _text_prompt(message: str, *, default: str = "") -> str:
    """Prompt for text input, preferring questionary in a real TTY."""
    if _can_use_questionary():
        import questionary

        result = questionary.text(message, default=default).ask()
        if result is None:
            raise typer.Abort()
        return str(result)
    return str(typer.prompt(message, default=default))


def _secret_prompt(message: str) -> str:
    """Prompt for secret text, preferring questionary in a real TTY."""
    if _can_use_questionary():
        import questionary

        result = questionary.password(message).ask()
        if result is None:
            raise typer.Abort()
        return str(result)
    return str(typer.prompt(message, hide_input=True))


def _confirm_prompt(message: str, *, default: bool = False) -> bool:
    """Prompt for a yes/no confirmation, preferring questionary in a real TTY."""
    if _can_use_questionary():
        import questionary

        result = questionary.confirm(message, default=default).ask()
        if result is None:
            raise typer.Abort()
        return bool(result)
    return bool(typer.confirm(message, default=default))


def _select_from_menu(
    title: str,
    options: list[tuple[str, str]],
    *,
    default_value: str | None = None,
) -> str:
    """Render a simple numbered picker and return the selected value."""
    if _can_use_questionary():
        return _select_with_questionary(title, options, default_value=default_value)
    print(title, flush=True)
    default_index = 1
    for index, (value, label) in enumerate(options, 1):
        marker = " (default)" if value == default_value else ""
        if value == default_value:
            default_index = index
        print(f"  {index}. {label}{marker}", flush=True)
    raw = typer.prompt("Choose", default=str(default_index))
    try:
        index = int(raw)
    except ValueError:
        raise typer.BadParameter(f"Invalid selection: {raw}") from None
    # Reject 0/negative input explicitly: Python's negative indexing would
    # silently wrap "0" to the last option instead of reporting a bad choice.
    if not 1 <= index <= len(options):
        raise typer.BadParameter(f"Invalid selection: {raw}")
    return options[index - 1][0]


def _prompt_model_for_profile(profile: ProviderProfile) -> str:
    from iterate_harness.config.settings import (
        CLAUDE_MODEL_ALIAS_OPTIONS,
        display_model_setting,
        is_claude_family_provider,
    )

    current = display_model_setting(profile)
    if profile.allowed_models:
        if len(profile.allowed_models) == 1:
            return profile.allowed_models[0]
        options = [(value, value) for value in profile.allowed_models]
        return _select_from_menu("Choose a model setting:", options, default_value=current if current in profile.allowed_models else profile.allowed_models[0])
    if is_claude_family_provider(profile.provider):
        options = [(value, f"{label} - {description}") for value, label, description in CLAUDE_MODEL_ALIAS_OPTIONS]
        options.append(("__custom__", "Custom model ID"))
        selection = _select_from_menu(
            "Choose a model setting:",
            options,
            default_value=current if any(value == current for value, _, _ in CLAUDE_MODEL_ALIAS_OPTIONS) else "__custom__",
        )
        if selection != "__custom__":
            return selection
    return _text_prompt("Model", default=current).strip() or current


def _format_profile_choice_label(info: dict[str, object]) -> str:
    """Render a user-facing workflow label without leaking internal provider ids."""
    label = str(info["label"])
    state = "" if bool(info["configured"]) else f" ({info['auth_state']})"
    return f"{label}{state}"


def _styled_missing_suffix(info: dict[str, object]) -> tuple[str, str] | None:
    """Return a soft red missing-auth suffix for questionary titles."""
    if bool(info["configured"]):
        return None
    return (f" ({info['auth_state']})", "fg:#d3869b")


def _select_setup_workflow(
    statuses: dict[str, dict[str, object]],
    *,
    default_value: str | None = None,
) -> str:
    """Render the top-level `ih setup` workflow picker with richer hints."""
    hints = {
        "claude-api": ("Claude / Kimi / GLM", "fg:#7aa2f7"),
        "openai": ("OpenAI (official)", "fg:#9ece6a"),
        "openai-compatible": ("OpenAI / compatible", "fg:#9ece6a"),
        "deepseek": ("DeepSeek", "fg:#4fd6be"),
        "zhipu": ("Zhipu GLM", "fg:#7aa2f7"),
        "siliconflow": ("SiliconFlow", "fg:#9ece6a"),
        "qwen": ("Qwen / DashScope", "fg:#bb9af7"),
        "ollama": ("Ollama / local", "fg:#4fd6be"),
    }

    if _can_use_questionary():
        import questionary

        choices = []
        for name, info in statuses.items():
            label = str(info["label"])
            hint = hints.get(name)
            missing = _styled_missing_suffix(info)
            prompt_title: str | list[tuple[str, str]]
            if hint is None:
                if missing is None:
                    prompt_title = label
                else:
                    suffix, suffix_style = missing
                    prompt_title = [("", label), (suffix_style, suffix)]
            else:
                hint_text, hint_style = hint
                if missing is None:
                    prompt_title = [
                        ("", f"{label}  "),
                        (hint_style, hint_text),
                    ]
                else:
                    suffix, suffix_style = missing
                    prompt_title = [
                        ("", f"{label}  "),
                        (hint_style, hint_text),
                        ("", "  "),
                        (suffix_style, suffix.strip()),
                    ]
            choices.append(questionary.Choice(title=prompt_title, value=name, checked=(name == default_value)))

        result = questionary.select("Choose a provider workflow:", choices=choices, default=default_value).ask()
        if result is None:
            raise typer.Abort()
        return str(result)

    options: list[tuple[str, str]] = []
    for name, info in statuses.items():
        label = _format_profile_choice_label(info)
        hint = hints.get(name)
        if hint is not None:
            label = f"{label} ({hint[0]})"
        options.append((name, label))
    return _select_from_menu("Choose a provider workflow:", options, default_value=default_value)


def _default_credential_slot_for_profile(name: str, auth_source: str) -> str | None:
    from iterate_harness.config.settings import (
        auth_source_uses_api_key,
        builtin_provider_profile_names,
    )

    if name in builtin_provider_profile_names():
        return None
    if not auth_source_uses_api_key(auth_source):
        return None
    return name


def _prompt_api_key_for_profile(label: str) -> str:
    key = _secret_prompt(f"Enter API key for {label}").strip()
    if not key:
        raise typer.BadParameter("API key cannot be empty.")
    return key


def _configure_custom_profile_via_setup(manager: AuthManager) -> str:
    from iterate_harness.config.settings import ProviderProfile, default_auth_source_for_provider

    family = _select_from_menu(
        "Choose a compatible API family:",
        [
            ("anthropic", "Anthropic-compatible"),
            ("openai", "OpenAI-compatible"),
        ],
        default_value="anthropic",
    )
    default_name = f"custom-{family}"
    name = _text_prompt("Profile name", default=default_name).strip()
    if not name:
        raise typer.BadParameter("Profile name cannot be empty.")
    label = _text_prompt("Display label", default=name).strip() or name
    base_url = _text_prompt("Base URL", default="").strip()
    if not base_url:
        raise typer.BadParameter("Base URL cannot be empty.")

    auth_source = default_auth_source_for_provider(family, family)
    model = _text_prompt("Default model", default="").strip()
    if not model:
        raise typer.BadParameter("Default model cannot be empty.")

    profile = ProviderProfile(
        label=label,
        provider=family,
        api_format=family,
        auth_source=auth_source,
        default_model=model,
        last_model=model,
        base_url=base_url,
        credential_slot=_default_credential_slot_for_profile(name, auth_source),
        allowed_models=[model],
    )
    manager.upsert_profile(name, profile)
    manager.store_profile_credential(name, "api_key", _prompt_api_key_for_profile(label))
    return name


def _ensure_preset_profile(
    manager: AuthManager,
    *,
    name: str,
    label: str,
    provider: str,
    api_format: str,
    auth_source: str,
    base_url: str | None,
    model: str,
    lock_model: bool,
) -> str:
    from iterate_harness.config.settings import ProviderProfile

    existing = manager.list_profiles().get(name)
    profile = ProviderProfile(
        label=label,
        provider=provider,
        api_format=api_format,
        auth_source=auth_source,
        default_model=model,
        last_model=model,
        base_url=base_url,
        credential_slot=_default_credential_slot_for_profile(name, auth_source),
        allowed_models=[model] if lock_model else (existing.allowed_models if existing else []),
    )
    manager.upsert_profile(name, profile)
    return name


def _specialize_setup_target(manager: AuthManager, target: str) -> str:
    """Expand a top-level family choice into a concrete workflow profile."""
    from iterate_harness.config.settings import default_auth_source_for_provider

    if target == "claude-api":
        choice = _select_from_menu(
            "Choose an Anthropic-compatible provider:",
            [
                ("claude-api", "Claude official"),
                ("kimi-anthropic", "Moonshot Kimi"),
                ("glm-anthropic", "Zhipu GLM"),
                ("minimax-anthropic", "MiniMax"),
            ],
            default_value="claude-api",
        )
        if choice == "claude-api":
            return choice
        defaults = {
            "kimi-anthropic": ("Kimi (Anthropic-compatible)", "https://api.moonshot.cn/anthropic", "kimi-k2.5"),
            "glm-anthropic": ("GLM (Anthropic-compatible)", "", "glm-4.5"),
            "minimax-anthropic": ("MiniMax (Anthropic-compatible)", "", "MiniMax-M2.7"),
        }
        label, suggested_base_url, suggested_model = defaults[choice]
        base_url = _text_prompt("Base URL", default=suggested_base_url).strip()
        if not base_url:
            raise typer.BadParameter("Base URL cannot be empty.")
        model = _text_prompt("Model", default=suggested_model).strip()
        if not model:
            raise typer.BadParameter("Model cannot be empty.")
        return _ensure_preset_profile(
            manager,
            name=choice,
            label=label,
            provider="anthropic",
            api_format="anthropic",
            auth_source=default_auth_source_for_provider("anthropic", "anthropic"),
            base_url=base_url,
            model=model,
            lock_model=True,
        )

    if target == "openai-compatible":
        choice = _select_from_menu(
            "Choose an OpenAI-compatible provider:",
            [
                ("openai-compatible", "OpenAI official"),
                ("openrouter", "OpenRouter"),
                ("orcarouter", "OrcaRouter"),
            ],
            default_value="openai-compatible",
        )
        if choice == "openai-compatible":
            return choice
        presets = {
            "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", "", "openai_api_key"),
            "orcarouter": (
                "OrcaRouter",
                "https://api.orcarouter.ai/v1",
                "orcarouter/auto",
                "orcarouter_api_key",
            ),
        }
        label, suggested_base_url, suggested_model, auth_source = presets[choice]
        base_url = _text_prompt("Base URL", default=suggested_base_url).strip()
        if not base_url:
            raise typer.BadParameter("Base URL cannot be empty.")
        model = _text_prompt("Default model", default=suggested_model).strip()
        if not model:
            raise typer.BadParameter("Default model cannot be empty.")
        return _ensure_preset_profile(
            manager,
            name=choice,
            label=label,
            provider="openai",
            api_format="openai",
            auth_source=auth_source,
            base_url=base_url,
            model=model,
            lock_model=False,
        )

    return target


def _ensure_profile_auth(manager: AuthManager, profile_name: str) -> None:
    from iterate_harness.auth.flows import ApiKeyFlow
    from iterate_harness.config.settings import auth_source_provider_name, auth_source_uses_api_key

    profile = manager.list_profiles()[profile_name]
    if profile.auth_source == "local":
        print(f"{profile.label} uses a local endpoint; no API key required.", flush=True)
        return
    if not auth_source_uses_api_key(profile.auth_source):
        _login_provider(auth_source_provider_name(profile.auth_source))
        return

    flow = ApiKeyFlow(
        provider=profile.provider,
        prompt_text=f"Enter API key for {profile.label}",
        signup_url=profile.signup_url,
    )
    try:
        key = flow.run()
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    manager.store_profile_credential(profile_name, "api_key", key)
    print(f"{profile.label} API key saved.", flush=True)


def _maybe_update_profile_auth(manager: AuthManager, profile_name: str) -> bool:
    """Ask whether to replace an already configured profile API key."""
    from iterate_harness.config.settings import auth_source_uses_api_key

    profile = manager.list_profiles()[profile_name]
    if not auth_source_uses_api_key(profile.auth_source):
        return False
    if not _confirm_prompt(f"Update API key for {profile.label}?", default=False):
        return False
    _ensure_profile_auth(manager, profile_name)
    return True


def _login_provider(provider: str) -> None:
    """Authenticate the given provider with its API key."""
    from iterate_harness.auth.flows import ApiKeyFlow
    from iterate_harness.auth.manager import AuthManager
    from iterate_harness.auth.storage import store_credential

    manager = AuthManager()

    if provider in ("local", "ollama"):
        # Local endpoints (Ollama) need no API key — activate the profile and
        # point the user at `ih setup` instead of leaving a dead-end.
        if "ollama" in manager.list_profiles():
            manager.use_profile("ollama")
            print(
                f"{provider} runs on a local endpoint (no API key required). "
                "Activated profile 'ollama'. Run `ih setup ollama` to pick a model.",
                flush=True,
            )
        else:
            print(
                f"{provider} runs on a local endpoint (no API key required). "
                "Run `ih setup` to configure a local profile.",
                flush=True,
            )
        return

    if provider not in _PROVIDER_LABELS:
        print(f"Unknown provider: {provider!r}. Known: {', '.join(_PROVIDER_LABELS)}", file=sys.stderr)
        raise typer.Exit(1)

    label = _PROVIDER_LABELS[provider]
    signup_url = None
    if provider == "orcarouter":
        from iterate_harness.config.settings import ORCAROUTER_SIGNUP_URL

        signup_url = ORCAROUTER_SIGNUP_URL
    flow = ApiKeyFlow(provider=provider, prompt_text=f"Enter your {label} API key", signup_url=signup_url)
    try:
        key = flow.run()
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    store_credential(provider, "api_key", key)
    stored = False
    try:
        manager.store_credential(provider, "api_key", key)
        stored = True
    except Exception as exc:
        log.error("AuthManager store failed for %s: %s", provider, exc)
    if not stored:
        print(f"Failed to save {label} API key.", file=sys.stderr)
        raise typer.Exit(1)
    print(f"{label} API key saved.", flush=True)


# ---- personalization (local environment rules) subcommands ----


def _personalization_inventory() -> dict[str, Any]:
    from iterate_harness.personalization.inventory import build_personalization_inventory

    return build_personalization_inventory()


def _personalization_keys(inventory: dict[str, Any]) -> list[str]:
    facts = inventory.get("facts")
    if not isinstance(facts, list):
        return []
    keys: list[str] = []
    for fact in facts:
        if isinstance(fact, dict):
            key = fact.get("key")
            if isinstance(key, str) and key:
                keys.append(key)
    return keys


def _personalization_suggestions(inventory: dict[str, Any], key: str) -> str:
    import difflib

    matches = difflib.get_close_matches(key, _personalization_keys(inventory), n=3)
    if not matches:
        return ""
    return "相近的 key：" + "、".join(matches)


@personalization_app.command("list")
def personalization_list(
    show_rules: bool = typer.Option(
        False, "--rules", help="Also print the exact text injected into every prompt"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
) -> None:
    """Show the environment facts learned from past sessions and their status."""
    from iterate_harness.personalization.inventory import render_personalization_summary

    inventory = _personalization_inventory()
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
        return
    print(render_personalization_summary(inventory, show_rules=show_rules))


@personalization_app.command("show")
def personalization_show(
    key: str = typer.Argument(..., help="Fact key, e.g. ip_address:10.0.0.1"),
) -> None:
    """Show one learned fact by its stable key."""
    inventory = _personalization_inventory()
    facts = inventory.get("facts")
    for fact in facts if isinstance(facts, list) else []:
        if isinstance(fact, dict) and fact.get("key") == key:
            print(f"type:       {fact.get('type', '')}")
            print(f"label:      {fact.get('label', '')}")
            print(f"value:      {fact.get('value', '')}")
            print(f"confidence: {fact.get('confidence', 0)}")
            print(f"key:        {key}")
            return
    print(f"未找到该事实：{key}", file=sys.stderr)
    suggestion = _personalization_suggestions(inventory, key)
    if suggestion:
        print(suggestion, file=sys.stderr)
    raise typer.Exit(1)


@personalization_app.command("remove")
def personalization_remove(
    key: str = typer.Argument(..., help="Fact key to remove (see `ih personalization list`)"),
    yes: bool = typer.Option(False, "--yes", help="Confirm the removal (non-interactive)"),
) -> None:
    """Remove one learned fact and regenerate the injected rules text."""
    from iterate_harness.personalization.rules import RulesStoreError, remove_fact

    if not yes:
        print(
            "拒绝删除：这是不可撤销的操作，请加 --yes 确认（例如 "
            f"`ih personalization remove {key} --yes`）。",
            file=sys.stderr,
        )
        raise typer.Exit(2)
    try:
        removed = remove_fact(key)
    except RulesStoreError as exc:
        print(f"无法删除事实：{exc}", file=sys.stderr)
        raise typer.Exit(1) from exc
    if removed:
        print(f"已删除事实 {key}，rules.md 已按剩余事实重建。")
        return
    inventory = _personalization_inventory()
    print(f"未找到该事实：{key}", file=sys.stderr)
    suggestion = _personalization_suggestions(inventory, key)
    if suggestion:
        print(suggestion, file=sys.stderr)
    raise typer.Exit(1)


@personalization_app.command("clear")
def personalization_clear(
    yes: bool = typer.Option(False, "--yes", help="Confirm deleting every fact and the rules file"),
) -> None:
    """Delete every learned fact and the rendered rules text."""
    from iterate_harness.personalization.rules import RulesStoreError, clear_facts

    if not yes:
        print(
            "拒绝清空：这会删除所有已学习的环境事实，请加 --yes 确认。",
            file=sys.stderr,
        )
        raise typer.Exit(2)
    try:
        removed = clear_facts()
    except RulesStoreError as exc:
        print(f"无法清空事实：{exc}", file=sys.stderr)
        raise typer.Exit(1) from exc
    print(f"已清空 {removed} 条事实，并删除 rules.md（下次会话会重新积累）。")


@personalization_app.command("export")
def personalization_export(
    format: str = typer.Option(
        "json", "--format", help="Export format: json|markdown (alias: md)"
    ),
    output: str = typer.Option(
        "", "--output", "-o", help="Write to a file instead of stdout"
    ),
) -> None:
    """Export the inventory as JSON or Markdown (portable, copyable)."""
    from iterate_harness.personalization.inventory import personalization_to_markdown

    normalized = format.strip().lower()
    inventory = _personalization_inventory()
    if normalized == "json":
        text = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    elif normalized in {"markdown", "md"}:
        text = personalization_to_markdown(inventory)
    else:
        raise typer.BadParameter("format must be json|markdown (alias: md)")

    if output:
        from iterate_harness.utils.fs import atomic_write_text

        target = Path(output).expanduser()
        atomic_write_text(target, text)
        print(f"已写入 {target}")
        return
    print(text, end="" if text.endswith("\n") else "\n")


# ---- appearance (themes / output styles / keybindings / voice) ----


def _appearance_inventory() -> dict[str, Any]:
    from iterate_harness.appearance.inventory import build_appearance_inventory

    return build_appearance_inventory()


@appearance_app.command("list")
def appearance_list(
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
) -> None:
    """Show themes, output styles, keybindings, voice status and problems."""
    from iterate_harness.appearance.inventory import render_appearance_summary

    inventory = _appearance_inventory()
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
        return
    print(render_appearance_summary(inventory))


@appearance_app.command("show")
def appearance_show(
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
) -> None:
    """Alias for `ih appearance list`."""
    appearance_list(as_json=as_json)


@appearance_app.command("set")
def appearance_set(
    section: str = typer.Argument(
        ..., help="theme | output-style | voice (aliases: style, output_style)"
    ),
    value: str = typer.Argument(..., help="Name, or on/off for voice"),
) -> None:
    """Persist a theme, output style or voice toggle."""
    from iterate_harness.appearance.store import (
        AppearanceStoreError,
        set_output_style,
        set_theme,
        set_voice_enabled,
    )

    normalized = section.strip().lower().replace("_", "-")
    try:
        if normalized == "theme":
            chosen = set_theme(value)
            print(f"已切换主题：{chosen}（新会话或 /theme 生效）")
        elif normalized in {"output-style", "style"}:
            chosen = set_output_style(value)
            print(f"已切换输出样式：{chosen}（下一轮提示词生效）")
        elif normalized == "voice":
            raw = value.strip().lower()
            if raw in {"on", "true", "1", "enable", "enabled", "yes"}:
                enabled = True
            elif raw in {"off", "false", "0", "disable", "disabled", "no"}:
                enabled = False
            else:
                raise typer.BadParameter("voice 的值必须是 on 或 off")
            state = set_voice_enabled(enabled)
            print(f"语音模式：{'开启' if state else '关闭'}")
        else:
            raise typer.BadParameter(
                f"未知分类 {section!r}；可设置 theme、output-style、voice"
            )
    except AppearanceStoreError as exc:
        print(f"无法更新外观设置：{exc}", file=sys.stderr)
        raise typer.Exit(1) from exc


@appearance_app.command("bind")
def appearance_bind(
    key: str = typer.Argument(..., help="Keystroke, e.g. ctrl+shift+p"),
    action: str = typer.Argument(..., help="Action id, see `ih appearance list`"),
) -> None:
    """Bind one keystroke to an action in keybindings.json."""
    from iterate_harness.keybindings.store import (
        KeybindingsStoreError,
        set_binding,
    )

    try:
        canonical, chosen = set_binding(key, action)
    except KeybindingsStoreError as exc:
        print(f"无法绑定按键：{exc}", file=sys.stderr)
        raise typer.Exit(1) from exc
    print(f"已绑定 {canonical} → {chosen}（重启会话或重开 TUI 生效）")


@appearance_app.command("unbind")
def appearance_unbind(
    key: str = typer.Argument(..., help="Keystroke to remove from keybindings.json"),
) -> None:
    """Remove a user keybinding override."""
    from iterate_harness.keybindings.store import (
        KeybindingsStoreError,
        remove_binding,
    )

    try:
        removed = remove_binding(key)
    except (KeybindingsStoreError, ValueError) as exc:
        print(f"无法移除按键绑定：{exc}", file=sys.stderr)
        raise typer.Exit(1) from exc
    if not removed:
        print(f"没有找到该自定义绑定：{key}", file=sys.stderr)
        raise typer.Exit(1)
    print(f"已移除按键绑定：{key}（恢复默认或未绑定）")


@appearance_app.command("validate")
def appearance_validate(
    as_json: bool = typer.Option(False, "--json", help="Emit problems as JSON"),
) -> None:
    """Validate themes, output styles and keybindings without changing them."""
    inventory = _appearance_inventory()
    problems = inventory.get("problems") or []
    if as_json:
        print(json.dumps(problems, ensure_ascii=False, indent=2))
    elif not problems:
        print("外观与输入配置有效：没有发现问题。")
    else:
        for problem in problems:
            print(
                f"[{problem.get('section')}/{problem.get('kind')}] "
                f"{problem.get('detail')}",
                file=sys.stderr,
            )
            if problem.get("remedy"):
                print(f"  修复: {problem['remedy']}", file=sys.stderr)
    if problems:
        raise typer.Exit(1)


@appearance_app.command("export")
def appearance_export(
    format: str = typer.Option(
        "json", "--format", help="Export format: json|markdown (alias: md)"
    ),
    output: str = typer.Option(
        "", "--output", "-o", help="Write to a file instead of stdout"
    ),
) -> None:
    """Export the inventory as JSON or Markdown."""
    from iterate_harness.appearance.inventory import appearance_to_markdown

    normalized = format.strip().lower()
    inventory = _appearance_inventory()
    if normalized == "json":
        text = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    elif normalized in {"markdown", "md"}:
        text = appearance_to_markdown(inventory)
    else:
        raise typer.BadParameter("format must be json|markdown (alias: md)")

    if output:
        from iterate_harness.utils.fs import atomic_write_text

        target = Path(output).expanduser()
        atomic_write_text(target, text)
        print(f"已写入 {target}")
        return
    print(text, end="" if text.endswith("\n") else "\n")


# ---- sandbox (workbench) subcommands ----


def _sandbox_project_root(project_root: str | None) -> Path:
    """Resolve the project root used by the sandbox workbench commands."""
    return Path(project_root).expanduser() if project_root else Path.cwd()


def _sandbox_inventory(
    project_root: str | None, *, probe: bool
) -> dict[str, Any]:
    from iterate_harness.sandbox.inventory import build_sandbox_inventory

    return build_sandbox_inventory(
        project_root=_sandbox_project_root(project_root), probe=probe
    )


@sandbox_app.callback(invoke_without_command=True)
def sandbox_root_cmd(
    ctx: typer.Context,
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project root used for policy context and path checks (default: current directory)",
    ),
) -> None:
    """Inspect the sandbox backend, policy and configuration problems.

    Bare ``ih sandbox`` prints the active backend (``srt`` or ``docker``),
    per-backend availability with copyable remedies, network/filesystem rules,
    sanitized Docker configuration and every configuration problem. Read-only:
    it never creates the config directory or starts a sandbox.

    Examples:
        ih sandbox
        ih sandbox status --json
        ih sandbox check src/main.py --mode write
        ih sandbox validate --strict
        ih sandbox export --format markdown
    """
    if ctx.invoked_subcommand is not None:
        return
    from iterate_harness.sandbox.inventory import render_sandbox_inventory

    inventory = _sandbox_inventory(project_root, probe=True)
    print(render_sandbox_inventory(inventory))
    raise typer.Exit(0)


@sandbox_app.command("status")
def sandbox_status_cmd(
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root (default: current directory)"
    ),
    no_probe: bool = typer.Option(
        False,
        "--no-probe",
        help="Skip `docker info`; the Docker row is reported as unknown",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
) -> None:
    """Show sandbox backends, policy, Docker config and problems."""
    from iterate_harness.sandbox.inventory import render_sandbox_inventory

    inventory = _sandbox_inventory(project_root, probe=not no_probe)
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
        return
    print(render_sandbox_inventory(inventory))


@sandbox_app.command("check")
def sandbox_check_cmd(
    path: str = typer.Argument(..., help="Path to test (relative to the project root)"),
    mode: str = typer.Option(
        "read", "--mode", help="Boundary to test: read | write"
    ),
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root used as cwd/boundary"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the decision as JSON"),
) -> None:
    """Check whether a path is inside the sandbox boundary for read or write.

    Exit codes: 0 allowed, 1 denied. Deny rules override allows; relative
    paths and relative rules resolve against ``--project-root``.
    """
    from iterate_harness.sandbox.inventory import evaluate_sandbox_path

    normalized = mode.strip().lower()
    if normalized not in {"read", "write"}:
        raise typer.BadParameter("mode 必须是 read 或 write")
    if not path.strip():
        raise typer.BadParameter("path 不能为空")
    cwd = _sandbox_project_root(project_root)
    try:
        result = evaluate_sandbox_path(
            path, cwd, mode="read" if normalized == "read" else "write"
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        verdict = "允许" if result["allowed"] else "拒绝"
        print(f"{verdict}: {result['resolved_path']}")
        print(f"  模式: {result['mode']} · 项目根目录: {result['project_root']}")
        print(f"  原因: {result['reason']}")
        if result.get("rule_source"):
            pattern = result.get("rule_pattern")
            suffix = f" ({pattern})" if pattern else ""
            print(f"  规则: {result['rule_source']}{suffix}")
        if result.get("enforcement_note"):
            print(f"  注意: {result['enforcement_note']}")
    raise typer.Exit(0 if result["allowed"] else 1)


@sandbox_app.command("validate")
def sandbox_validate_cmd(
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root (default: current directory)"
    ),
    no_probe: bool = typer.Option(
        False,
        "--no-probe",
        help="Skip `docker info` (Docker daemon availability is reported as unknown)",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Treat warnings (including Docker ignoring domain rules) as failures too",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the findings as JSON"),
) -> None:
    """Validate sandbox configuration and backend availability (CI-friendly).

    Exit codes: 0 healthy (warnings ignored unless ``--strict``), 1 problems
    (or warnings with ``--strict``).
    """
    inventory = _sandbox_inventory(project_root, probe=not no_probe)
    problems = inventory.get("problems") or []
    summary = inventory.get("summary") or {}
    error_count = int(summary.get("error_count") or 0)
    warning_count = int(summary.get("warning_count") or 0)
    failed = error_count > 0 or (strict and warning_count > 0)
    if as_json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "summary": summary,
                    "problems": problems,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for problem in problems:
            severity = problem.get("severity", "warning")
            print(
                f"[{severity}] {problem.get('section')}/{problem.get('kind')} "
                f"{problem.get('target')}: {problem.get('detail')}"
            )
            if problem.get("remedy"):
                print(f"  remedy: {problem.get('remedy')}")
        if failed:
            print(
                f"FAILED: {error_count} error(s), {warning_count} warning(s)",
                file=sys.stderr,
            )
        else:
            ignored = (
                f", {warning_count} warning(s) ignored (use --strict to fail)"
                if warning_count
                else ""
            )
            print(
                f"OK: state={summary.get('state')} backend={summary.get('backend')}"
                f", no errors{ignored}"
            )
    raise typer.Exit(1 if failed else 0)


@sandbox_app.command("export")
def sandbox_export_cmd(
    format: str = typer.Option(
        "json", "--format", help="Export format: json|markdown (alias: md)"
    ),
    output: str = typer.Option(
        "", "--output", "-o", help="Write to a file instead of stdout"
    ),
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root (default: current directory)"
    ),
    no_probe: bool = typer.Option(
        False,
        "--no-probe",
        help="Skip `docker info`; the Docker row is reported as unknown",
    ),
) -> None:
    """Export the sandbox inventory as JSON or Markdown."""
    from iterate_harness.sandbox.inventory import sandbox_to_markdown

    normalized = format.strip().lower()
    inventory = _sandbox_inventory(project_root, probe=not no_probe)
    if normalized == "json":
        text = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    elif normalized in {"markdown", "md"}:
        text = sandbox_to_markdown(inventory)
    else:
        raise typer.BadParameter("format must be json|markdown (alias: md)")

    if output:
        from iterate_harness.utils.fs import atomic_write_text

        target = Path(output).expanduser()
        atomic_write_text(target, text)
        print(f"已写入 {target}")
        return
    print(text, end="" if text.endswith("\n") else "\n")


# ---- mcp (server workbench) subcommands ----


def _mcp_project_root(project_root: str | None) -> str:
    """Resolve the project root used by the MCP workbench commands."""
    return str(Path(project_root).expanduser()) if project_root else str(Path.cwd())


def _mcp_timeout_seconds(timeout_ms: int) -> float:
    """Convert the CLI's millisecond budget to seconds (reject non-positive)."""
    value = _typer_int(timeout_ms)
    if value <= 0:
        raise typer.BadParameter("--timeout-ms must be a positive integer")
    return value / 1000.0


def _mcp_server_filter(server: object) -> list[str]:
    """Normalize the repeatable ``--server`` option for direct Python calls."""
    if isinstance(server, list):
        return [str(item).strip() for item in server if str(item).strip()]
    return []


def _mcp_inventory(
    project_root: str | None,
    *,
    probe: bool,
    servers: object,
    timeout_ms: int,
) -> dict[str, Any]:
    from iterate_harness.mcp.inventory import build_mcp_inventory

    return build_mcp_inventory(
        _mcp_project_root(project_root),
        probe=probe,
        only=_mcp_server_filter(servers),
        timeout_seconds=_mcp_timeout_seconds(timeout_ms),
    )


def _mcp_has_failures(inventory: dict[str, Any]) -> bool:
    summary = inventory.get("summary") or {}
    return bool(
        inventory.get("has_problems")
        or summary.get("failed")
        or summary.get("invalid")
    )


@mcp_app.command("status")
def mcp_status(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        "--project",
        help="Project whose settings/plugins define the MCP servers (default: current directory)",
    ),
    server: list[str] = typer.Option(
        [],
        "--server",
        "-s",
        help="Only inspect this server (repeatable; unknown names exit 2)",
    ),
    offline: bool = typer.Option(
        False,
        "--offline",
        help="Do not start any server; show the static configuration only",
    ),
    timeout_ms: int = typer.Option(
        30000,
        "--timeout-ms",
        help="Per-server probe budget in milliseconds (default 30000, capped at 300000)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the inventory as JSON (for scripts / CI)",
    ),
) -> None:
    """Start each configured MCP server once and report its live state.

    Answers "is my MCP server connected, what tools does it expose, and why did
    it fail?" — something the static ``ih capabilities`` inventory cannot do
    because it never starts a process. Every probe is bounded by
    ``--timeout-ms``; a failure prints a copyable remedy instead of a stack
    trace. Exit code: 0 when every inspected server connected, 1 when one
    failed or the configuration is invalid, 2 for an unknown ``--server``.

    Examples:
        ih mcp status
        ih mcp status --server filesystem --json
        ih mcp status --offline --project-root /path/to/repo
    """
    from iterate_harness.mcp.inventory import (
        UnknownMcpServerError,
        render_mcp_inventory,
    )

    try:
        inventory = _mcp_inventory(
            project_root,
            probe=not _typer_flag(offline),
            servers=server,
            timeout_ms=timeout_ms,
        )
    except UnknownMcpServerError as exc:
        print(str(exc), file=sys.stderr)
        raise typer.Exit(2) from exc

    if _typer_flag(as_json):
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_mcp_inventory(inventory))
    if _mcp_has_failures(inventory):
        raise typer.Exit(1)
    raise typer.Exit(0)


@mcp_app.command("list")
def mcp_list(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        "--project",
        help="Project whose settings/plugins define the MCP servers (default: current directory)",
    ),
    server: list[str] = typer.Option(
        [], "--server", "-s", help="Only list this server (repeatable)"
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Emit the inventory as JSON (for scripts / CI)"
    ),
) -> None:
    """List configured MCP servers without starting them (offline alias).

    This is ``ih mcp status --offline``: it validates commands/URLs/cwd but
    never launches a process, so it is safe in CI or on a machine where the
    server binary is not installed yet.
    """
    from iterate_harness.mcp.inventory import (
        UnknownMcpServerError,
        render_mcp_inventory,
    )

    try:
        inventory = _mcp_inventory(
            project_root, probe=False, servers=server, timeout_ms=30000
        )
    except UnknownMcpServerError as exc:
        print(str(exc), file=sys.stderr)
        raise typer.Exit(2) from exc

    if _typer_flag(as_json):
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_mcp_inventory(inventory))
    if _mcp_has_failures(inventory):
        raise typer.Exit(1)
    raise typer.Exit(0)


@mcp_app.command("tools")
def mcp_tools_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        "--project",
        help="Project whose settings/plugins define the MCP servers (default: current directory)",
    ),
    server: list[str] = typer.Option(
        [], "--server", "-s", help="Only probe this server (repeatable)"
    ),
    timeout_ms: int = typer.Option(
        30000,
        "--timeout-ms",
        help="Per-server probe budget in milliseconds (default 30000, capped at 300000)",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Emit the inventory as JSON (for scripts / CI)"
    ),
) -> None:
    """Probe the servers and list only the tools they expose.

    Use it to discover the exact tool name and required arguments before
    ``ih mcp call``. Exit code: 0 when at least one tool was discovered and no
    server failed, 1 otherwise, 2 for an unknown ``--server``.
    """
    from iterate_harness.mcp.inventory import (
        UnknownMcpServerError,
        render_mcp_tools,
    )

    try:
        inventory = _mcp_inventory(
            project_root, probe=True, servers=server, timeout_ms=timeout_ms
        )
    except UnknownMcpServerError as exc:
        print(str(exc), file=sys.stderr)
        raise typer.Exit(2) from exc

    if _typer_flag(as_json):
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_mcp_tools(inventory))
    no_tools = not (inventory.get("summary") or {}).get("tools")
    if no_tools or _mcp_has_failures(inventory):
        raise typer.Exit(1)
    raise typer.Exit(0)


@mcp_app.command("call")
def mcp_call_cmd(
    server: str = typer.Argument(..., help="Configured MCP server name"),
    tool: str = typer.Argument(..., help="Tool name (see `ih mcp tools`)"),
    args: str = typer.Option(
        "{}", "--args", help="Tool arguments as a JSON object (default: {})"
    ),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        "--project",
        help="Project whose settings/plugins define the MCP servers (default: current directory)",
    ),
    timeout_ms: int = typer.Option(
        30000,
        "--timeout-ms",
        help="Connection/call budget in milliseconds (default 30000, capped at 300000)",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Emit {server, tool, result} as JSON"
    ),
) -> None:
    """Call one MCP tool once and print its output.

    Starts the server, runs the tool, then shuts the server down again — the
    operator can test a tool without spending a model turn. The server name is
    validated against the configured set (a typo suggests close matches), and
    the exit code distinguishes a usage error (2) from a call failure (1).

    Examples:
        ih mcp call fixture hello --args '{"name": "world"}'
    """
    from iterate_harness.mcp.inventory import (
        McpCallError,
        UnknownMcpServerError,
        call_mcp_tool,
        load_mcp_runtime_configs,
    )

    try:
        arguments = json.loads(args)
    except json.JSONDecodeError as exc:
        raise typer.BadParameter(f"--args is not valid JSON: {exc}") from exc
    if not isinstance(arguments, dict):
        raise typer.BadParameter("--args must be a JSON object, e.g. '{\"name\": \"x\"}'")

    try:
        configs = load_mcp_runtime_configs(_mcp_project_root(project_root))
        result = call_mcp_tool(
            configs,
            server,
            tool,
            arguments,
            timeout_seconds=_mcp_timeout_seconds(timeout_ms),
        )
    except UnknownMcpServerError as exc:
        print(str(exc), file=sys.stderr)
        raise typer.Exit(2) from exc
    except McpCallError as exc:
        print(str(exc), file=sys.stderr)
        raise typer.Exit(1) from exc

    if _typer_flag(as_json):
        print(
            json.dumps(
                {"server": server, "tool": tool, "result": result},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(result)
    raise typer.Exit(0)


@mcp_app.command("read")
def mcp_read_cmd(
    server: str = typer.Argument(..., help="Configured MCP server name"),
    uri: str = typer.Argument(..., help="Resource URI (see `ih mcp status`)"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        "--project",
        help="Project whose settings/plugins define the MCP servers (default: current directory)",
    ),
    timeout_ms: int = typer.Option(
        30000,
        "--timeout-ms",
        help="Connection/read budget in milliseconds (default 30000, capped at 300000)",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Emit {server, uri, content} as JSON"
    ),
) -> None:
    """Read one MCP resource once and print its text.

    Complements ``ih mcp tools`` (tools) and ``ih mcp status`` (inventory) for
    servers that expose resources. Exit code: 2 for an unknown server, 1 for a
    connection/read failure.
    """
    from iterate_harness.mcp.inventory import (
        McpCallError,
        UnknownMcpServerError,
        load_mcp_runtime_configs,
        read_mcp_resource,
    )

    try:
        configs = load_mcp_runtime_configs(_mcp_project_root(project_root))
        content = read_mcp_resource(
            configs, server, uri, timeout_seconds=_mcp_timeout_seconds(timeout_ms)
        )
    except UnknownMcpServerError as exc:
        print(str(exc), file=sys.stderr)
        raise typer.Exit(2) from exc
    except McpCallError as exc:
        print(str(exc), file=sys.stderr)
        raise typer.Exit(1) from exc

    if _typer_flag(as_json):
        print(
            json.dumps(
                {"server": server, "uri": uri, "content": content},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(content)
    raise typer.Exit(0)


@app.command("setup")
def setup_cmd(
    profile: str | None = typer.Argument(None, help="Provider profile name to configure"),
) -> None:
    """Unified setup flow: choose workflow, authenticate if needed, then set the model."""
    from iterate_harness.auth.manager import AuthManager
    from iterate_harness.config.settings import display_model_setting

    # Normalize typer defaults so direct Python calls behave like the CLI.
    profile = _typer_optional_str(profile)

    manager = AuthManager()
    statuses = manager.get_profile_statuses()
    if not statuses:
        print("No provider profiles available.", file=sys.stderr)
        raise typer.Exit(1)

    target = profile
    if target is None:
        target = _select_setup_workflow(
            statuses,
            default_value=manager.get_active_profile(),
        )

    target = _specialize_setup_target(manager, target)
    manager = AuthManager()
    statuses = manager.get_profile_statuses()

    if target not in statuses:
        print(f"Unknown provider profile: {target!r}", file=sys.stderr)
        raise typer.Exit(1)

    info = statuses[target]
    if not info["configured"]:
        source_label = _AUTH_SOURCE_LABELS.get(info["auth_source"], info["auth_source"])
        print(f"{info['label']} requires {source_label}.", flush=True)
        _ensure_profile_auth(manager, target)
        manager = AuthManager()
    else:
        if _maybe_update_profile_auth(manager, target):
            manager = AuthManager()

    profile_obj = manager.list_profiles()[target]
    model_setting = _prompt_model_for_profile(profile_obj)
    if model_setting.lower() == "default":
        manager.update_profile(target, last_model="")
    else:
        manager.update_profile(target, last_model=model_setting)
    manager.use_profile(target)

    updated = manager.list_profiles()[target]
    print(
        "Setup complete:\n"
        f"- profile: {target}\n"
        f"- provider: {updated.provider}\n"
        f"- auth_source: {updated.auth_source}\n"
        f"- model: {display_model_setting(updated)}",
        flush=True,
    )


@app.command("update")
def update_cmd(
    check: bool = typer.Option(
        False,
        "--check",
        help="Check for a newer release without applying it",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Apply the update without asking for confirmation",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Reinstall even when the installed version is already the latest",
    ),
) -> None:
    """Check for a newer iterate-harness release and apply it."""
    from iterate_harness import update as update_module

    # Normalize typer defaults so direct Python calls behave like the CLI.
    check = _typer_flag(check)
    yes = _typer_flag(yes)
    force = _typer_flag(force)

    home = Path.home()
    method = update_module.current_install_method()
    method_label = update_module.INSTALL_METHOD_LABELS.get(method, method)

    print(f"iterate-harness {__version__} (install: {method_label})", flush=True)

    latest = update_module.fetch_latest_version()
    if latest is None:
        print(
            "Could not reach the release feed. Check your network connection and retry.",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    if update_module.compare_versions(__version__, latest) <= 0 and not force:
        print(f"Already up to date (latest release: {latest}).", flush=True)
        return

    print(f"New version available: {__version__} -> {latest}", flush=True)
    if check:
        return

    if not yes:
        proceed = _confirm_prompt(f"Apply the update to iterate-harness {latest}?", default=False)
        if not proceed:
            print("Update cancelled.", flush=True)
            raise typer.Exit(1)

    result = update_module.perform_update(
        current=__version__,
        home=home,
        method=method,
        latest=latest,
    )
    if result.success:
        print(f"Updated: {result.message}", flush=True)
    else:
        print(f"Update failed: {result.message}", file=sys.stderr)
        raise typer.Exit(1)


@auth_app.command("login")
def auth_login(
    provider: Optional[str] = typer.Argument(None, help="Provider name (anthropic, openai, deepseek, …)"),
) -> None:
    """Interactively authenticate with a provider.

    Run without arguments to choose a provider from a menu.
    Supported providers: anthropic, openai, deepseek, dashscope, moonshot, gemini, minimax, zhipu, siliconflow, nvidia.
    """
    # Normalize typer defaults so direct Python calls behave like the CLI.
    provider = _typer_optional_str(provider)

    if provider is None:
        print("Select a provider to authenticate:", flush=True)
        labels = list(_PROVIDER_LABELS.items())
        for i, (name, label) in enumerate(labels, 1):
            print(f"  {i}. {label} [{name}]", flush=True)
        raw = typer.prompt("Enter number or provider name", default="1")
        try:
            idx = int(raw.strip()) - 1
            if 0 <= idx < len(labels):
                provider = labels[idx][0]
            else:
                print("Invalid selection.", file=sys.stderr)
                raise typer.Exit(1)
        except ValueError:
            provider = raw.strip()

    provider = provider.lower()
    _login_provider(provider)


@auth_app.command("status")
def auth_status_cmd() -> None:
    """Show authentication source and provider profile status."""
    from iterate_harness.auth.manager import AuthManager

    manager = AuthManager()
    auth_sources = manager.get_auth_source_statuses()
    profiles = manager.get_profile_statuses()

    print("Auth sources:")
    print(f"{'Source':<24} {'State':<14} {'Origin':<10} Active")
    print("-" * 60)
    for name, info in auth_sources.items():
        label = _AUTH_SOURCE_LABELS.get(name, name)
        active_str = "<-- active" if info["active"] else ""
        print(f"{label:<24} {info['state']:<14} {info['source']:<10} {active_str}")
        if info.get("detail"):
            print(f"  detail: {info['detail']}")

    print()
    print("Provider profiles:")
    print(f"{'Profile':<20} {'Provider':<18} {'Auth source':<22} {'State':<12} Active")
    print("-" * 92)
    for name, info in profiles.items():
        status_str = "ready" if info["configured"] else info.get("auth_state", "missing auth")
        active_str = "<-- active" if info["active"] else ""
        print(f"{name:<20} {info['provider']:<18} {info['auth_source']:<22} {status_str:<12} {active_str}")


@auth_app.command("logout")
def auth_logout(
    provider: Optional[str] = typer.Argument(None, help="Provider to log out (default: active provider)"),
) -> None:
    """Clear stored authentication for a provider."""
    from iterate_harness.auth.manager import AuthManager

    # Normalize typer defaults so direct Python calls behave like the CLI.
    provider = _typer_optional_str(provider)

    manager = AuthManager()
    if provider is None:
        target = manager.get_active_profile()
        manager.clear_profile_credential(target)
        print(f"Authentication cleared for profile: {target}", flush=True)
        return
    manager.clear_credential(provider)
    print(f"Authentication cleared for provider: {provider}", flush=True)


@auth_app.command("switch")
def auth_switch(
    provider: str = typer.Argument(..., help="Auth source or profile to activate"),
) -> None:
    """Switch the auth source for the active profile, or use a profile by name."""
    from iterate_harness.auth.manager import AuthManager

    manager = AuthManager()
    try:
        manager.switch_provider(provider)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    print(f"Switched auth/profile to: {provider}", flush=True)


# ---- provider subcommands ----


@provider_app.command("list")
def provider_list() -> None:
    """List configured provider profiles."""
    from iterate_harness.auth.manager import AuthManager

    statuses = AuthManager().get_profile_statuses()
    for name, info in statuses.items():
        marker = "*" if info["active"] else " "
        configured = "ready" if info["configured"] else "missing auth"
        base = info["base_url"] or "(default)"
        print(f"{marker} {name}: {info['label']} [{configured}]")
        print(f"    auth={info['auth_source']} model={info['model']} base_url={base}")


@provider_app.command("use")
def provider_use(
    name: str = typer.Argument(..., help="Provider profile name"),
) -> None:
    """Activate a provider profile."""
    from iterate_harness.auth.manager import AuthManager

    manager = AuthManager()
    try:
        manager.use_profile(name)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    print(f"Activated provider profile: {name}", flush=True)


@provider_app.command("add")
def provider_add(
    name: str = typer.Argument(..., help="Provider profile name"),
    label: str = typer.Option(..., "--label", help="Display label"),
    provider: str = typer.Option(..., "--provider", help="Runtime provider id"),
    api_format: str = typer.Option(..., "--api-format", help="API format"),
    auth_source: str = typer.Option(..., "--auth-source", help="Auth source name"),
    model: str = typer.Option(..., "--model", help="Default model"),
    base_url: str | None = typer.Option(None, "--base-url", help="Optional base URL"),
    credential_slot: str | None = typer.Option(None, "--credential-slot", help="Optional profile-specific credential slot"),
    api_key: str | None = typer.Option(None, "--api-key", help="Set the profile API key"),
    allowed_models: list[str] | None = typer.Option(None, "--allowed-model", help="Allowed model values for this profile"),
    context_window_tokens: int | None = typer.Option(None, "--context-window-tokens", help="Optional context window override for auto-compact"),
    auto_compact_threshold_tokens: int | None = typer.Option(None, "--auto-compact-threshold-tokens", help="Optional explicit auto-compact threshold override"),
) -> None:
    """Create a provider profile."""
    from iterate_harness.auth.manager import AuthManager
    from iterate_harness.config.settings import ProviderProfile

    manager = AuthManager()
    manager.upsert_profile(
        name,
        ProviderProfile(
            label=label,
            provider=provider,
            api_format=api_format,
            auth_source=auth_source,
            default_model=model,
            last_model=model,
            base_url=base_url,
            credential_slot=credential_slot or _default_credential_slot_for_profile(name, auth_source),
            allowed_models=allowed_models or ([model] if credential_slot or _default_credential_slot_for_profile(name, auth_source) else []),
            context_window_tokens=context_window_tokens,
            auto_compact_threshold_tokens=auto_compact_threshold_tokens,
        ),
    )
    if api_key is not None:
        manager = AuthManager()
        manager.store_profile_credential(name, "api_key", api_key)
        print(f"Saved provider profile: {name} (API key set)", flush=True)
    else:
        print(f"Saved provider profile: {name}", flush=True)


@provider_app.command("edit")
def provider_edit(
    name: str = typer.Argument(..., help="Provider profile name"),
    label: str | None = typer.Option(None, "--label", help="Display label"),
    provider: str | None = typer.Option(None, "--provider", help="Runtime provider id"),
    api_format: str | None = typer.Option(None, "--api-format", help="API format"),
    auth_source: str | None = typer.Option(None, "--auth-source", help="Auth source name"),
    model: str | None = typer.Option(None, "--model", help="Default model"),
    base_url: str | None = typer.Option(None, "--base-url", help="Optional base URL"),
    credential_slot: str | None = typer.Option(None, "--credential-slot", help="Optional profile-specific credential slot"),
    api_key: str | None = typer.Option(None, "--api-key", help="Replace the profile API key"),
    allowed_models: list[str] | None = typer.Option(None, "--allowed-model", help="Allowed model values for this profile"),
    context_window_tokens: int | None = typer.Option(None, "--context-window-tokens", help="Optional context window override for auto-compact"),
    auto_compact_threshold_tokens: int | None = typer.Option(None, "--auto-compact-threshold-tokens", help="Optional explicit auto-compact threshold override"),
) -> None:
    """Edit a provider profile."""
    from iterate_harness.auth.manager import AuthManager

    manager = AuthManager()
    try:
        manager.update_profile(
            name,
            label=label,
            provider=provider,
            api_format=api_format,
            auth_source=auth_source,
            default_model=model,
            last_model=model,
            base_url=base_url,
            credential_slot=credential_slot,
            allowed_models=allowed_models,
            context_window_tokens=context_window_tokens,
            auto_compact_threshold_tokens=auto_compact_threshold_tokens,
        )
        if api_key is not None:
            manager = AuthManager()
            manager.store_profile_credential(name, "api_key", api_key)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    if api_key is not None:
        print(f"Updated provider profile: {name} (API key replaced)", flush=True)
    else:
        print(f"Updated provider profile: {name}", flush=True)


@provider_app.command("remove")
def provider_remove(
    name: str = typer.Argument(..., help="Provider profile name"),
) -> None:
    """Remove a provider profile."""
    from iterate_harness.auth.manager import AuthManager

    manager = AuthManager()
    try:
        manager.remove_profile(name)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    print(f"Removed provider profile: {name}", flush=True)


@provider_app.command("status")
def provider_status(
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
) -> None:
    """Show provider profiles, credential sources and validation problems.

    Read-only: never creates the config directory or writes settings/credentials,
    and never prints secret values (only environment variable names, storage
    namespaces and credential sources such as env/file/keyring/local/missing).
    """
    from iterate_harness.auth.inventory import (
        build_provider_inventory,
        render_provider_inventory,
    )

    inventory = build_provider_inventory()
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
        return
    print(render_provider_inventory(inventory))


@provider_app.command("validate")
def provider_validate(
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Treat warnings (missing active credential, loose credential permissions, collisions) as failures too",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the findings as JSON"),
) -> None:
    """Validate provider profiles, credential storage and auth readiness.

    Exit codes: 0 healthy (warnings ignored unless ``--strict``), 1 problems
    (or warnings with ``--strict``).
    """
    from iterate_harness.auth.inventory import build_provider_inventory

    inventory = build_provider_inventory()
    problems = inventory.get("problems") or []
    summary = inventory.get("summary") or {}
    error_count = int(summary.get("error_count") or 0)
    warning_count = int(summary.get("warning_count") or 0)
    failed = error_count > 0 or (strict and warning_count > 0)
    if as_json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "summary": summary,
                    "problems": problems,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for problem in problems:
            severity = problem.get("severity", "warning")
            print(
                f"[{severity}] {problem.get('section')}/{problem.get('kind')} "
                f"{problem.get('target')}: {problem.get('detail')}"
            )
            if problem.get("remedy"):
                print(f"  remedy: {problem.get('remedy')}")
        if failed:
            print(
                f"FAILED: {error_count} error(s), {warning_count} warning(s)",
                file=sys.stderr,
            )
        else:
            ignored = (
                f", {warning_count} warning(s) ignored (use --strict to fail)"
                if warning_count
                else ""
            )
            print(
                f"OK: active={summary.get('active_profile')} "
                f"state={summary.get('active_state')} profiles={summary.get('profile_count')}"
                f", no errors{ignored}"
            )
    raise typer.Exit(1 if failed else 0)


@provider_app.command("export")
def provider_export(
    format: str = typer.Option(
        "json", "--format", help="Export format: json|markdown (alias: md)"
    ),
    output: str = typer.Option(
        "", "--output", "-o", help="Write to a file instead of stdout"
    ),
) -> None:
    """Export the provider & auth inventory as JSON or Markdown (secrets omitted)."""
    from iterate_harness.auth.inventory import (
        build_provider_inventory,
        provider_to_markdown,
    )

    normalized = format.strip().lower()
    inventory = build_provider_inventory()
    if normalized == "json":
        text = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    elif normalized in {"markdown", "md"}:
        text = provider_to_markdown(inventory)
    else:
        raise typer.BadParameter("format must be json|markdown (alias: md)")

    if output:
        from iterate_harness.utils.fs import atomic_write_text

        target = Path(output).expanduser()
        atomic_write_text(target, text)
        print(f"已写入 {target}")
        return
    print(text, end="" if text.endswith("\n") else "\n")


# ---- sessions & recovery workbench (design §17.3 P26) ----


def _sessions_root(project_root: str | None) -> Path:
    """Resolve the project root for ``ih sessions`` commands."""
    raw = _typer_str(project_root).strip()
    return Path(raw).expanduser().resolve() if raw else Path.cwd()


def _render_sessions_list(
    project_root: str | None, *, limit: int = 20, as_json: bool = False
) -> None:
    from iterate_harness.sessions.inventory import (
        build_sessions_inventory,
        render_sessions_inventory,
    )

    root = _sessions_root(project_root)
    inventory = build_sessions_inventory(root)
    if as_json:
        payload = dict(inventory)
        payload["sessions"] = inventory["sessions"][:limit]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(render_sessions_inventory(inventory, limit=limit))


@sessions_app.callback(invoke_without_command=True)
def sessions_root_cmd(
    ctx: typer.Context,
    limit: int = typer.Option(20, "--limit", min=1, max=100, help="Max sessions to show"),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project root to inspect (defaults to the current directory)",
    ),
) -> None:
    """Inspect saved sessions, checkpoints and resume entry points.

    Bare ``ih sessions`` lists session snapshots, checkpoint validity, the
    available resume commands and every integrity problem with a copyable
    remedy. Read-only: never creates the sessions directory or ``.iterate``.

    Examples:
        ih sessions
        ih sessions list --limit 10 --json
        ih sessions show <session-id>
        ih sessions validate --strict
        ih sessions export --format markdown
        ih sessions remove <session-id> --yes
    """
    if ctx.invoked_subcommand is not None:
        return
    _render_sessions_list(project_root, limit=limit, as_json=as_json)


@sessions_app.command("list")
def sessions_list_cmd(
    limit: int = typer.Option(20, "--limit", min=1, max=100, help="Max sessions to show"),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root to inspect (default: current directory)"
    ),
) -> None:
    """List saved session snapshots for the project (read-only)."""
    _render_sessions_list(project_root, limit=limit, as_json=as_json)


@sessions_app.command("show")
def sessions_show_cmd(
    session_id: str = typer.Argument(..., help="Session id (or `latest`)"),
    as_json: bool = typer.Option(False, "--json", help="Emit the detail as JSON"),
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root to inspect (default: current directory)"
    ),
) -> None:
    """Show one saved session in detail (roles, tools, preview, resume command)."""
    from iterate_harness.services.session_storage import load_session_by_id
    from iterate_harness.sessions.inventory import (
        build_session_detail,
        build_sessions_inventory,
        render_session_detail,
    )

    root = _sessions_root(project_root)
    sid = _typer_str(session_id).strip()
    snapshot = load_session_by_id(str(root), sid) if sid else None
    if snapshot is None:
        inventory = build_sessions_inventory(root)
        ids = [
            str(row.get("session_id") or "")
            for row in inventory.get("sessions") or []
            if row.get("session_id")
        ]
        print(f"Session not found: {sid}", file=sys.stderr)
        if ids:
            print("Available sessions: " + ", ".join(ids[:8]) + (" …" if len(ids) > 8 else ""), file=sys.stderr)
        else:
            print("No saved sessions found for this project (`ih sessions list`).", file=sys.stderr)
        raise typer.Exit(1)
    detail = build_session_detail(snapshot, session_id=sid)
    if as_json:
        print(
            json.dumps(
                {"project_root": str(root), **detail}, ensure_ascii=False, indent=2
            )
        )
        return
    print(render_session_detail(detail))


@sessions_app.command("validate")
def sessions_validate_cmd(
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Treat warnings (id/filename mismatch, stale latest pointer, invalid checkpoint fields) as failures too",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the findings as JSON"),
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root to inspect (default: current directory)"
    ),
) -> None:
    """Validate session snapshots and the iterate checkpoint.

    Exit codes: 0 healthy (warnings ignored unless ``--strict``), 1 problems
    (or warnings with ``--strict``).
    """
    from iterate_harness.sessions.inventory import build_sessions_inventory

    root = _sessions_root(project_root)
    inventory = build_sessions_inventory(root)
    problems = inventory.get("problems") or []
    summary = inventory.get("summary") or {}
    error_count = int(summary.get("error_count") or 0)
    warning_count = int(summary.get("warning_count") or 0)
    failed = error_count > 0 or (strict and warning_count > 0)
    if as_json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "project_root": str(root),
                    "summary": summary,
                    "problems": problems,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for problem in problems:
            severity = problem.get("severity", "warning")
            print(
                f"[{severity}] {problem.get('section')}/{problem.get('kind')} "
                f"{problem.get('target')}: {problem.get('detail')}"
            )
            if problem.get("remedy"):
                print(f"  remedy: {problem.get('remedy')}")
        if failed:
            print(
                f"FAILED: {error_count} error(s), {warning_count} warning(s)",
                file=sys.stderr,
            )
        else:
            ignored = (
                f", {warning_count} warning(s) ignored (use --strict to fail)"
                if warning_count
                else ""
            )
            print(
                f"OK: sessions={summary.get('session_count')} "
                f"resumable={summary.get('resumable_count')} "
                f"corrupt={summary.get('corrupt_count')} "
                f"checkpoint_valid={summary.get('checkpoint_valid')}, no errors{ignored}"
            )
    raise typer.Exit(1 if failed else 0)


@sessions_app.command("export")
def sessions_export_cmd(
    format: str = typer.Option(
        "json", "--format", help="Export format: json|markdown (alias: md)"
    ),
    output: str = typer.Option(
        "", "--output", "-o", help="Write to a file instead of stdout"
    ),
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root to inspect (default: current directory)"
    ),
) -> None:
    """Export the sessions & recovery inventory as JSON or Markdown."""
    from iterate_harness.sessions.inventory import (
        build_sessions_inventory,
        sessions_to_markdown,
    )

    normalized = _typer_str(format).strip().lower()
    root = _sessions_root(project_root)
    inventory = build_sessions_inventory(root)
    if normalized == "json":
        text = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    elif normalized in {"markdown", "md"}:
        text = sessions_to_markdown(inventory)
    else:
        raise typer.BadParameter("format must be json|markdown (alias: md)")

    output_path = _typer_str(output).strip()
    if output_path:
        from iterate_harness.utils.fs import atomic_write_text

        target = Path(output_path).expanduser()
        atomic_write_text(target, text)
        print(f"已写入 {target}")
        return
    print(text, end="" if text.endswith("\n") else "\n")


@sessions_app.command("remove")
def sessions_remove_cmd(
    session_id: str = typer.Argument(..., help="Session id to remove"),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Confirm permanent removal of this snapshot"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the result as JSON"),
    project_root: str | None = typer.Option(
        None, "--project-root", help="Project root to inspect (default: current directory)"
    ),
) -> None:
    """Remove one saved session snapshot (and matching latest.json)."""
    from iterate_harness.sessions.store import (
        SessionsStoreError,
        remove_session,
    )

    root = _sessions_root(project_root)
    sid = _typer_str(session_id).strip()
    if not _typer_flag(yes):
        print(
            f"Refusing to remove session {sid!r} without --yes "
            f"(re-run: ih sessions remove {sid} --yes)",
            file=sys.stderr,
        )
        raise typer.Exit(1)
    try:
        result = remove_session(root, sid)
    except SessionsStoreError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(result["message"])


# ---- teams & swarm collaboration workbench (design §17.3 P27) ----


def _render_teams_list(*, limit: int = 20, as_json: bool = False) -> None:
    from iterate_harness.swarm.teams_inventory import (
        build_teams_inventory,
        render_teams_inventory,
    )

    inventory = build_teams_inventory()
    if as_json:
        payload = dict(inventory)
        payload["teams"] = inventory["teams"][:limit]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(render_teams_inventory(inventory, limit=limit))


@teams_app.callback(invoke_without_command=True)
def teams_root_cmd(
    ctx: typer.Context,
    limit: int = typer.Option(20, "--limit", min=1, max=100, help="Max teams to show"),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Accepted for CLI compatibility/audit context; team inventory is global",
    ),
) -> None:
    """Inspect persisted swarm teams, members, permissions and inboxes.

    Bare ``ih teams`` lists team directories under ``~/.iterate-harness/teams``
    with member status counts, pending approvals, unread mail and every
    integrity problem with a copyable remedy. Read-only: never creates the
    teams root, team directories, permission directories or inboxes.

    Examples:
        ih teams
        ih teams list --limit 10 --json
        ih teams show <name>
        ih teams validate --strict
        ih teams export --format markdown
        ih teams remove <name> --yes
    """
    if ctx.invoked_subcommand is not None:
        return
    _render_teams_list(limit=limit, as_json=as_json)


@teams_app.command("list")
def teams_list_cmd(
    limit: int = typer.Option(20, "--limit", min=1, max=100, help="Max teams to show"),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Accepted for CLI compatibility/audit context; team inventory is global",
    ),
) -> None:
    """List persisted teams with member/permission/inbox counts (read-only)."""
    _render_teams_list(limit=limit, as_json=as_json)


@teams_app.command("show")
def teams_show_cmd(
    team_name: str = typer.Argument(..., help="Persisted team name"),
    as_json: bool = typer.Option(False, "--json", help="Emit the detail as JSON"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Accepted for CLI compatibility/audit context; team inventory is global",
    ),
) -> None:
    """Show one persisted team in detail (members, permissions, inboxes)."""
    from iterate_harness.swarm.teams_inventory import (
        build_team_detail,
        build_teams_inventory,
        render_team_detail,
    )

    name = _typer_str(team_name).strip()
    detail = build_team_detail(name)
    if detail is None:
        inventory = build_teams_inventory()
        names = [
            str(row.get("name") or "")
            for row in inventory.get("teams") or []
            if row.get("name")
        ]
        print(f"Team not found: {name}", file=sys.stderr)
        if names:
            print(
                "Available teams: " + ", ".join(names[:8]) + (" …" if len(names) > 8 else ""),
                file=sys.stderr,
            )
        else:
            print("No persisted teams found (`ih teams list`).", file=sys.stderr)
        raise typer.Exit(1)
    if as_json:
        print(json.dumps(detail, ensure_ascii=False, indent=2))
        return
    print(render_team_detail(detail))


@teams_app.command("validate")
def teams_validate_cmd(
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Treat warnings (mismatches, stale worktrees, orphan inboxes, invalid optional fields) as failures too",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the findings as JSON"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Accepted for CLI compatibility/audit context; team inventory is global",
    ),
) -> None:
    """Validate team.json files, permission requests and inbox messages.

    Exit codes: 0 healthy (warnings ignored unless ``--strict``), 1 problems
    (or warnings with ``--strict``).
    """
    from iterate_harness.swarm.teams_inventory import build_teams_inventory

    inventory = build_teams_inventory()
    problems = inventory.get("problems") or []
    summary = inventory.get("summary") or {}
    error_count = int(summary.get("error_count") or 0)
    warning_count = int(summary.get("warning_count") or 0)
    failed = error_count > 0 or (strict and warning_count > 0)
    if as_json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "teams_root": inventory.get("teams_root", ""),
                    "summary": summary,
                    "problems": problems,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for problem in problems:
            severity = problem.get("severity", "warning")
            print(
                f"[{severity}] teams/{problem.get('kind')} "
                f"{problem.get('target')}: {problem.get('detail')}"
            )
            if problem.get("remedy"):
                print(f"  remedy: {problem.get('remedy')}")
        if failed:
            print(
                f"FAILED: {error_count} error(s), {warning_count} warning(s)",
                file=sys.stderr,
            )
        else:
            ignored = (
                f", {warning_count} warning(s) ignored (use --strict to fail)"
                if warning_count
                else ""
            )
            print(
                f"OK: teams={summary.get('team_count')} "
                f"members={summary.get('member_count')} "
                f"pending={summary.get('pending_permission_count')} "
                f"unread={summary.get('unread_message_count')}, no errors{ignored}"
            )
    raise typer.Exit(1 if failed else 0)


@teams_app.command("export")
def teams_export_cmd(
    format: str = typer.Option(
        "json", "--format", help="Export format: json|markdown (alias: md)"
    ),
    output: str = typer.Option(
        "", "--output", "-o", help="Write to a file instead of stdout"
    ),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Accepted for CLI compatibility/audit context; team inventory is global",
    ),
) -> None:
    """Export the Teams & Swarm inventory as JSON or Markdown."""
    from iterate_harness.swarm.teams_inventory import (
        build_teams_inventory,
        teams_to_markdown,
    )

    normalized = _typer_str(format).strip().lower()
    inventory = build_teams_inventory()
    if normalized == "json":
        text = json.dumps(inventory, ensure_ascii=False, indent=2) + "\n"
    elif normalized in {"markdown", "md"}:
        text = teams_to_markdown(inventory)
    else:
        raise typer.BadParameter("format must be json|markdown (alias: md)")

    output_path = _typer_str(output).strip()
    if output_path:
        from iterate_harness.utils.fs import atomic_write_text

        target = Path(output_path).expanduser()
        atomic_write_text(target, text)
        print(f"已写入 {target}")
        return
    print(text, end="" if text.endswith("\n") else "\n")


@teams_app.command("remove")
def teams_remove_cmd(
    team_name: str = typer.Argument(..., help="Persisted team name to remove"),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Confirm permanent removal of this team directory"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the result as JSON"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Accepted for CLI compatibility/audit context; removal targets the global team store",
    ),
) -> None:
    """Remove one persisted team directory (team.json, permissions, inboxes)."""
    from iterate_harness.swarm.teams_store import TeamsStoreError, remove_team

    name = _typer_str(team_name).strip()
    if not _typer_flag(yes):
        print(
            f"Refusing to remove team {name!r} without --yes "
            f"(re-run: ih teams remove {name} --yes)",
            file=sys.stderr,
        )
        raise typer.Exit(1)
    try:
        result = remove_team(name)
    except TeamsStoreError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(result["message"])


@app.command("doctor")
def doctor_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project root to diagnose (defaults to the current directory)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the report as JSON (for scripts / CI)",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Treat warnings as failures (exit 1 on any warn or fail)",
    ),
) -> None:
    """Diagnose the local environment: deps, credentials, config, project.

    Runs a network-free set of checks and prints an actionable remedy for
    each failure, so a fresh machine (or a CI job) can be brought to ready
    without trial and error. Exit code: 0 when everything passes, 1 when a
    check fails (or, with ``--strict``, when any check warns).

    Examples:
        ih doctor
        ih doctor --project-root /path/to/repo
        ih doctor --json --strict
    """
    from iterate_harness.doctor import render_doctor, run_doctor

    root = str(Path(project_root).expanduser()) if project_root else None
    report = run_doctor(root)
    if as_json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(render_doctor(report))
    problems = [
        check
        for check in report.checks
        if check.status == "fail" or (strict and check.status == "warn")
    ]
    if problems:
        raise typer.Exit(1)
    raise typer.Exit(0)


@app.command("capabilities")
def capabilities_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project root whose plugins/skills/MCP config to inventory (default: current directory)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the inventory as JSON (for scripts / CI)",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Exit 1 when any loader or MCP configuration problem is found",
    ),
) -> None:
    """Inventory the tools, slash commands, skills, plugins and MCP servers.

    Answers "what can this project's agent actually use, and why is a capability
    missing?" without starting a model, a tool or an MCP server. Static MCP
    validation catches a missing executable / bad URL / missing cwd before a
    live run does. Exit code: 0 normally, 1 with ``--strict`` when any problem
    was reported.

    Examples:
        ih capabilities
        ih capabilities --project-root /path/to/repo
        ih capabilities --json --strict
    """
    from iterate_harness.capabilities import (
        build_capability_inventory,
        render_capability_inventory,
    )

    root = str(Path(project_root).expanduser()) if project_root else str(Path.cwd())
    inventory = build_capability_inventory(root)
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_capability_inventory(inventory))
    if strict and inventory.get("has_problems"):
        raise typer.Exit(1)
    raise typer.Exit(0)


@app.command("audit")
def audit_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose audit journal to read (default: current directory)",
    ),
    action: str = typer.Option(
        "",
        "--action",
        help="Filter by action prefix (e.g. 'config' matches 'config.save')",
    ),
    target: str = typer.Option(
        "",
        "--target",
        help="Filter by target substring",
    ),
    since: str = typer.Option(
        "",
        "--since",
        help="Only entries at/after this ISO 8601 timestamp (e.g. 2026-11-01T00:00:00)",
    ),
    offset: int = typer.Option(
        0,
        "--offset",
        min=0,
        help="Page offset from the newest entry",
    ),
    limit: int = typer.Option(
        50,
        "--limit",
        min=1,
        max=500,
        help="Max entries to show",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the page as JSON (same shape as GET /api/v1/audit)",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        help="Render format: table | json | markdown | csv",
    ),
    out: str | None = typer.Option(
        None,
        "--out",
        help="Write the output to this path instead of stdout (for scripts)",
    ),
) -> None:
    """Read the WebUI audit journal: every mutating operation, filtered.

    The WebUI records config saves, checkpoint restores/clears, schedule
    upserts/toggles/deletes, findings-triage decisions, agent shutdowns and
    workspace removals into ``.iterate/web-audit.jsonl``. Until now only the
    ten newest lines surfaced (on the dashboard); this command is the full
    read side, so an operator (or a compliance script) can answer "who changed
    what, when, with which parameters" without opening the console.

    Entries are returned newest first. ``--action`` is a prefix match
    (``config`` matches ``config.save``), ``--target`` a substring match, and
    ``--since`` a lower bound. Exit code: 0 (the trail is evidence, not a
    gate); a journal that cannot be read prints a warning to stderr.

    Examples:
        ih audit
        ih audit --action schedule --limit 20
        ih audit --since 2026-11-01T00:00:00 --format csv --out audit.csv
        ih audit --json
    """
    from datetime import datetime, timezone

    from iterate_harness.audit import (
        audit_csv,
        distinct_actions,
        list_audit_entries,
        render_audit_markdown,
        render_audit_table,
    )

    root = str(Path(project_root).expanduser()) if project_root else str(Path.cwd())
    since_dt: datetime | None = None
    if since:
        try:
            since_dt = datetime.fromisoformat(since)
        except ValueError:
            print(f"Error: invalid --since value: {since!r} (expected ISO 8601)", file=sys.stderr)
            raise typer.Exit(1)
        if since_dt.tzinfo is None:
            since_dt = since_dt.replace(tzinfo=timezone.utc)

    entries, total = list_audit_entries(
        root,
        action=action,
        target=target,
        since=since_dt,
        limit=limit,
        offset=offset,
    )

    def _view() -> dict[str, object]:
        return {
            "project_root": str(Path(root).resolve()),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "total": total,
            "returned": len(entries),
            "offset": offset,
            "limit": limit,
            "truncated": offset + len(entries) < total,
            "actions": distinct_actions(root),
            "entries": entries,
        }

    requested_fmt = fmt.lower().strip()
    if as_json:
        requested_fmt = "json"
    if requested_fmt not in {"table", "json", "markdown", "csv"}:
        print(
            f"Error: unknown --format {fmt!r} (allowed: table, json, markdown, csv)",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    if requested_fmt == "json":
        body = json.dumps(_view(), ensure_ascii=False, indent=2) + "\n"
    elif requested_fmt == "markdown":
        body = render_audit_markdown(entries, root)
    elif requested_fmt == "csv":
        body = audit_csv(entries)
    else:
        body = render_audit_table(entries, total=total) + "\n"

    if out:
        try:
            Path(out).write_text(body, encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot write {out}: {exc}", file=sys.stderr)
            raise typer.Exit(1)
        print(f"Wrote {len(entries)} audit entries to {out}", flush=True)
    else:
        print(body, end="" if body.endswith("\n") else "\n", flush=True)
    raise typer.Exit(0)


# ---------------------------------------------------------------------------
# Hooks subcommands
# ---------------------------------------------------------------------------

def _hooks_project_root(project_root: str | None) -> str:
    return str(Path(project_root).expanduser()) if project_root else str(Path.cwd())


@hooks_app.command("list")
def hooks_list_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose hooks to inventory (default: current directory)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the inventory as JSON (same shape as GET /api/v1/hooks)",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Exit 1 when any hook event name is unknown or a loader failed",
    ),
) -> None:
    """List the lifecycle hooks this project has registered.

    The engine loads hooks from ``settings.hooks`` and from every enabled
    plugin, then runs them inline in front of tool calls and turn boundaries.
    This is the read-only inventory: what is registered, for which event, what
    it matches, and whether a failure blocks the run. A hook registered under a
    misspelled event name (which the loader silently drops) is reported as a
    problem with a copyable remedy. Exit code: 0 normally, 1 with ``--strict``
    when any problem was reported.

    Examples:
        ih hooks list
        ih hooks list --project-root /path/to/repo
        ih hooks list --json --strict
    """
    from iterate_harness.hooks.inventory import (
        build_hook_inventory,
        render_hook_inventory,
    )

    root = _hooks_project_root(project_root)
    inventory = build_hook_inventory(root)
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_hook_inventory(inventory))
    if strict and inventory.get("has_problems"):
        raise typer.Exit(1)
    raise typer.Exit(0)


@hooks_app.command("log")
def hooks_log_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose hook journal to read (default: current directory)",
    ),
    event: str = typer.Option(
        "",
        "--event",
        help="Filter by lifecycle event (e.g. pre_tool_use)",
    ),
    hook_type: str = typer.Option(
        "",
        "--type",
        help="Filter by hook type (command / prompt / http / agent)",
    ),
    success: str = typer.Option(
        "",
        "--success",
        help="Filter by outcome: true | false (empty means all)",
    ),
    offset: int = typer.Option(
        0,
        "--offset",
        min=0,
        help="Page offset from the newest entry",
    ),
    limit: int = typer.Option(
        50,
        "--limit",
        min=1,
        max=500,
        help="Max entries to show",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the page as JSON (same shape as GET /api/v1/hooks/log)",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        help="Render format: table | json | markdown | csv",
    ),
    out: str | None = typer.Option(
        None,
        "--out",
        help="Write the output to this path instead of stdout (for scripts)",
    ),
) -> None:
    """Read the hook-execution journal: did my hook fire, and did it pass?

    The engine runs lifecycle hooks inline; until now the result of each
    execution was discarded — a hook that rejected a tool call surfaced only as
    a mystery refusal inside a run, and a hook that silently failed (missing
    command, timeout, a model call that never answered) was visible only as a
    log line. This command is the read side of ``.iterate/hook-journal.jsonl``,
    so an operator can answer "what ran, when, and why not" without opening the
    console.

    Entries are returned newest first. ``--event`` / ``--type`` are exact
    matches, ``--success`` filters by outcome. Exit code: 0 (the trail is
    evidence, not a gate); a journal that cannot be read prints a warning to
    stderr.

    Examples:
        ih hooks log
        ih hooks log --event pre_tool_use --success false --limit 20
        ih hooks log --format csv --out hooks.csv
        ih hooks log --json
    """
    from datetime import datetime, timezone

    from iterate_harness.hooks.journal import (
        distinct_events,
        distinct_hook_types,
        hook_log_csv,
        list_hook_executions,
        render_hook_log_markdown,
        render_hook_log_table,
    )

    root = _hooks_project_root(project_root)
    success_filter: bool | None = None
    if success.strip().lower() == "true":
        success_filter = True
    elif success.strip().lower() == "false":
        success_filter = False
    elif success.strip():
        print(
            f"Error: invalid --success value {success!r} (allowed: true, false, or empty for all)",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    entries, total = list_hook_executions(
        root,
        event=event,
        hook_type=hook_type,
        success=success_filter,
        limit=limit,
        offset=offset,
    )

    def _view() -> dict[str, object]:
        return {
            "project_root": str(Path(root).resolve()),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "total": total,
            "returned": len(entries),
            "offset": offset,
            "limit": limit,
            "truncated": offset + len(entries) < total,
            "events": distinct_events(root),
            "types": distinct_hook_types(root),
            "entries": entries,
        }

    requested_fmt = fmt.lower().strip()
    if as_json:
        requested_fmt = "json"
    if requested_fmt not in {"table", "json", "markdown", "csv"}:
        print(
            f"Error: unknown --format {fmt!r} (allowed: table, json, markdown, csv)",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    if requested_fmt == "json":
        body = json.dumps(_view(), ensure_ascii=False, indent=2) + "\n"
    elif requested_fmt == "markdown":
        body = render_hook_log_markdown(entries, total, limit, offset)
    elif requested_fmt == "csv":
        body = hook_log_csv(entries, total, limit, offset)
    else:
        body = render_hook_log_table(entries, total, limit, offset) + "\n"

    if out:
        try:
            Path(out).write_text(body, encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot write {out}: {exc}", file=sys.stderr)
            raise typer.Exit(1)
        print(f"Wrote {len(entries)} hook executions to {out}", flush=True)
    else:
        print(body, end="" if body.endswith("\n") else "\n", flush=True)
    raise typer.Exit(0)


@hooks_app.command("test")
def hooks_test_cmd(
    event: str = typer.Argument(
        ...,
        help="Lifecycle event to test (e.g. pre_tool_use, session_start, stop)",
    ),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose hooks to test (default: current directory)",
    ),
    tool_name: str = typer.Option(
        "",
        "--tool-name",
        help="Synthetic tool name for pre_tool_use / post_tool_use matchers",
    ),
    prompt_text: str = typer.Option(
        "",
        "--prompt",
        help="Synthetic prompt text for user_prompt_submit / stop matchers",
    ),
    notification_type: str = typer.Option(
        "",
        "--notification-type",
        help="Synthetic notification type for notification matchers",
    ),
    message: str = typer.Option(
        "",
        "--message",
        help="Synthetic message delivered in the hook payload",
    ),
    payload: str = typer.Option(
        "",
        "--payload",
        help="Extra JSON object merged into the synthetic event payload",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Only report which hooks would run; never execute a hook or call a model",
    ),
    with_model: bool = typer.Option(
        False,
        "--with-model",
        help="Also run prompt/agent hooks through the configured model provider",
    ),
    require_match: bool = typer.Option(
        False,
        "--require-match",
        help="Exit 1 when no registered hook matches the synthetic payload (CI gate)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the test result as JSON",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        help="Render format: table | json | markdown",
    ),
    out: str | None = typer.Option(
        None,
        "--out",
        help="Write the output to this path instead of stdout (for scripts)",
    ),
) -> None:
    """Run the hooks registered for one lifecycle event, without starting a run.

    A hook normally fires only when the real event happens — a ``pre_tool_use``
    hook waits for the model to call a tool, possibly minutes into an expensive
    run. This command builds the same registry the engine builds (settings +
    enabled plugins), applies the event's matchers to a synthetic payload and
    executes the matching hooks through the same executor. Command and HTTP
    hooks really run; prompt/agent hooks are reported as ``skipped`` unless
    ``--with-model`` is passed. Every execution lands in the regular hook
    journal, so it is visible in ``ih hooks log`` and the console.

    Exit code: 0 when every executed hook passed (or ``--dry-run``), 1 when any
    hook failed or blocked, or when ``--require-match`` found nothing to run.

    Examples:
        ih hooks test session_start
        ih hooks test pre_tool_use --tool-name bash --dry-run
        ih hooks test stop --prompt "fix the failing tests" --require-match
        ih hooks test notification --notification-type permission_prompt --json
    """
    import asyncio
    import difflib

    from iterate_harness.hooks.events import HookEvent
    from iterate_harness.hooks.testing import (
        build_test_payload,
        render_hook_test_markdown,
        render_hook_test_table,
        run_hook_test,
    )

    root = _hooks_project_root(project_root)
    try:
        hook_event = HookEvent(event)
    except ValueError:
        valid = [candidate.value for candidate in HookEvent]
        suggestions = difflib.get_close_matches(event, valid, n=3, cutoff=0.5)
        hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        print(
            f"Error: unknown hook event {event!r} (valid: {', '.join(valid)}).{hint}",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    extra: dict[str, object] = {}
    if payload.strip():
        try:
            parsed_payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            print(f"Error: --payload is not valid JSON: {exc}", file=sys.stderr)
            raise typer.Exit(1)
        if not isinstance(parsed_payload, dict):
            print("Error: --payload must be a JSON object", file=sys.stderr)
            raise typer.Exit(1)
        extra = parsed_payload

    requested_fmt = fmt.lower().strip()
    if as_json:
        requested_fmt = "json"
    if requested_fmt not in {"table", "json", "markdown"}:
        print(
            f"Error: unknown --format {fmt!r} (allowed: table, json, markdown)",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    event_payload = build_test_payload(
        hook_event,
        tool_name=tool_name,
        prompt=prompt_text,
        notification_type=notification_type,
        message=message,
        extra=extra,
    )
    try:
        view = asyncio.run(
            run_hook_test(
                root,
                hook_event,
                payload=event_payload,
                dry_run=dry_run,
                with_model=with_model,
            )
        )
    except Exception as exc:  # noqa: BLE001 - a broken config is a one-line error here
        print(
            f"Error: cannot test hooks: {type(exc).__name__}: {exc}\n"
            f"  Run `ih hooks list` to inspect the registry, or `ih doctor` for the environment.",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    if requested_fmt == "json":
        body = json.dumps(view, ensure_ascii=False, indent=2) + "\n"
    elif requested_fmt == "markdown":
        body = render_hook_test_markdown(view)
    else:
        body = render_hook_test_table(view)

    if out:
        try:
            Path(out).write_text(body, encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot write {out}: {exc}", file=sys.stderr)
            raise typer.Exit(1)
        print(f"Wrote hook test to {out}", flush=True)
    else:
        print(body, end="" if body.endswith("\n") else "\n", flush=True)

    summary = view.get("summary") or {}
    matched = int(summary.get("matched") or 0)
    if require_match and matched == 0:
        print(
            f"Error: no hook matched event {hook_event.value!r} (--require-match)",
            file=sys.stderr,
        )
        raise typer.Exit(1)
    if not dry_run and bool(summary.get("has_failures")):
        raise typer.Exit(1)
    raise typer.Exit(0)


# ---------------------------------------------------------------------------
# Permission policy subcommands
# ---------------------------------------------------------------------------

def _permissions_project_root(project_root: str | None) -> str:
    return str(Path(project_root).expanduser()) if project_root else str(Path.cwd())


def _print_permission_policy(project_root: str | None, *, as_json: bool, strict: bool) -> None:
    from iterate_harness.permissions.inventory import (
        build_permission_policy,
        render_permission_policy,
    )

    root = _permissions_project_root(project_root)
    policy = build_permission_policy(root)
    if as_json:
        print(json.dumps(policy, ensure_ascii=False, indent=2))
    else:
        print(render_permission_policy(policy))
    if strict and policy.get("has_problems"):
        raise typer.Exit(1)
    raise typer.Exit(0)


@permissions_app.command("show")
def permissions_show_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose iterate.config.yaml boundaries to include (default: current directory)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the policy as JSON (same shape as GET /api/v1/permissions)",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Exit 1 when the configuration contains a rule that can never take effect",
    ),
) -> None:
    """Show the effective permission policy (mode, rules and hard boundaries).

    The output is the *merged* policy the engine actually enforces: settings
    allow/deny lists, path and command rules, the built-in sensitive-path
    boundary, iterate ``protected_paths`` / ``risk_areas`` and
    ``forbidden_fix_patterns``. A rule that is silently skipped at run time
    (empty pattern, invalid regex, allow/deny collision) is reported as a
    problem with a copyable remedy. Exit code: 0 normally, 1 with ``--strict``
    when any problem was found.

    Examples:
        ih permissions
        ih permissions show --project-root /path/to/repo
        ih permissions show --json --strict
    """
    _print_permission_policy(project_root, as_json=as_json, strict=strict)


@permissions_app.command("check")
def permissions_check_cmd(
    tool_name: str = typer.Argument(
        ...,
        help="Tool name to test (e.g. bash, write_file, file_read)",
    ),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose boundaries to evaluate (default: current directory)",
    ),
    path: str = typer.Option(
        "",
        "--path",
        help="File path the call would touch (relative paths resolve against the project root)",
    ),
    command: str = typer.Option(
        "",
        "--command",
        help="Shell command the call would run (for bash-like tools)",
    ),
    content: str = typer.Option(
        "",
        "--content",
        help="Write payload to test against iterate.forbidden_fix_patterns",
    ),
    read_only: bool = typer.Option(
        False,
        "--read-only",
        help="Force the call to be classified as read-only",
    ),
    mutating: bool = typer.Option(
        False,
        "--mutating",
        help="Force the call to be classified as mutating",
    ),
    mode: str = typer.Option(
        "",
        "--mode",
        help="Simulate a different configured mode: plan | default | full_auto (default: current)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the decision as JSON (same shape as GET /api/v1/permissions/check)",
    ),
) -> None:
    """Simulate one tool call against the real permission checker.

    Answers "would this run, ask me first, or be refused — and why?" without
    starting a model or touching a file. Path/command/content normalization is
    the engine's own, so the verdict matches a live call. An unknown tool or an
    uninferable schema is treated as mutating (fail-closed); override with
    ``--read-only`` / ``--mutating``.

    Exit codes (script/CI friendly): 0 allowed, 2 requires confirmation,
    1 denied or invalid input.

    Examples:
        ih permissions check read_file --path .env
        ih permissions check bash --command 'rm -rf build' --mode full_auto
        ih permissions check write_file --path db/migrations/001.sql --content 'DROP TABLE x'
        ih permissions check bash --command 'pytest -q' --json
    """
    from iterate_harness.permissions.inventory import (
        render_permission_decision,
        simulate_permission_decision,
    )

    if read_only and mutating:
        print("Error: --read-only and --mutating are mutually exclusive", file=sys.stderr)
        raise typer.Exit(1)
    forced_read_only: bool | None = True if read_only else (False if mutating else None)

    root = _permissions_project_root(project_root)
    try:
        decision = simulate_permission_decision(
            tool_name,
            project_root=root,
            file_path=path,
            command=command,
            content=content,
            read_only=forced_read_only,
            mode=mode.strip().lower(),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)

    if as_json:
        print(json.dumps(decision, ensure_ascii=False, indent=2))
    else:
        print(render_permission_decision(decision))

    verdict = decision.get("verdict")
    if verdict == "allowed":
        raise typer.Exit(0)
    if verdict == "confirm":
        raise typer.Exit(2)
    raise typer.Exit(1)


# ---------------------------------------------------------------------------
# Defensive-kernel subcommands
# ---------------------------------------------------------------------------

def _defense_project_root(project_root: str | None) -> str:
    return str(Path(project_root).expanduser()) if project_root else str(Path.cwd())


def _render_defense_check_table(view: dict[str, Any]) -> str:
    """Aligned terminal rendering of one ``ih defense check`` result."""
    lines = [
        f"iterate defensive check — {view.get('project_root', '')}",
        f"guard: {view.get('source_label', 'unknown')} ({view.get('checks_configured', 0)} checks)",
        "",
    ]
    violations: dict[str, str] = {}
    for violation in view.get("violations") or []:
        if isinstance(violation, dict):
            violations[str(violation.get("label") or "")] = str(
                violation.get("detail") or ""
            )
    for entry in view.get("ensure") or []:
        detail = violations.get(f"ensure:{entry}")
        status = "FAIL" if detail else "ok  "
        lines.append(f"[{status}] ensure:{entry}" + (f" -> {detail}" if detail else ""))
    for module, commands in (view.get("commands") or {}).items():
        for command in commands:
            label = f"{module}:{command}"
            detail = violations.get(label)
            status = "FAIL" if detail else "ok  "
            lines.append(f"[{status}] {label}" + (f" -> {detail}" if detail else ""))
    if not (view.get("ensure") or view.get("commands")):
        lines.append("(no runnable checks configured)")
    lines.append("")
    lines.append(
        f"outcome: {view.get('outcome', '?')} · "
        f"{view.get('checks_run', 0)}/{view.get('checks_configured', 0)} checks run · "
        f"{view.get('duration_ms', 0)}ms"
        + (" · dry run (not recorded)" if view.get("dry_run") else " · recorded")
    )
    return "\n".join(lines)


def _render_defense_check_markdown(view: dict[str, Any]) -> str:
    """Markdown rendering of one ``ih defense check`` result."""
    lines = [
        "# iterate-harness defensive check",
        "",
        f"- project: `{view.get('project_root', '')}`",
        f"- guard: {view.get('source_label', 'unknown')}",
        f"- outcome: **{view.get('outcome', '?')}**",
        f"- checks: {view.get('checks_run', 0)}/{view.get('checks_configured', 0)}",
        f"- duration: {view.get('duration_ms', 0)}ms",
        f"- dry run: {'yes' if view.get('dry_run') else 'no'}",
        "",
    ]
    violations = view.get("violations") or []
    if violations:
        lines.append("| kind | check | detail |")
        lines.append("|---|---|---|")
        for violation in violations:
            detail = str(violation.get("detail") or "").replace("|", "\\|")
            lines.append(
                f"| {violation.get('kind', '')} | `{violation.get('label', '')}` | {detail} |"
            )
    else:
        lines.append("_Every configured check passed._")
    return "\n".join(lines)


@defense_app.command("show")
def defense_show_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose guard to resolve (default: current directory)",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the inventory as JSON (same shape as GET /api/v1/defense)",
    ),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Exit 1 when a configured check can never run (or the config cannot be read)",
    ),
) -> None:
    """Show what the code-mode defensive guard will actually check.

    The engine snapshots every mutating edit, re-runs the project invariants
    and rolls the edit back when a check fails; before this command the only
    evidence was a tool error inside a live run. This read-only inventory
    resolves the effective guard with the kernel's own rules
    (``invariants`` / ``validation.commands`` fallback / explicit disable),
    reports entries that can never execute, reconstructs declared assumptions
    from the decision log and summarises the rollback journal.

    Nothing is executed and no model is called. Exit code: 0 normally, 1 with
    ``--strict`` when any problem was found.

    Examples:
        ih defense show
        ih defense show --project-root /path/to/repo
        ih defense show --json --strict
    """
    from iterate_harness.defensive.inventory import (
        build_defense_inventory,
        render_defense_inventory,
    )

    inventory = build_defense_inventory(_defense_project_root(project_root))
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_defense_inventory(inventory))
    if strict and inventory.get("has_problems"):
        raise typer.Exit(1)
    raise typer.Exit(0)


@defense_app.command("journal")
def defense_journal_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose defense journal to read (default: current directory)",
    ),
    kind: str = typer.Option(
        "",
        "--kind",
        help="Filter by kind: rollback | invariant | manual-check",
    ),
    outcome: str = typer.Option(
        "",
        "--outcome",
        help="Filter by outcome: pass | fail | error | unmeasured | failed_tool",
    ),
    tool: str = typer.Option(
        "",
        "--tool",
        help="Filter by the tool that triggered the guard",
    ),
    offset: int = typer.Option(
        0,
        "--offset",
        min=0,
        help="Page offset from the newest event",
    ),
    limit: int = typer.Option(
        50,
        "--limit",
        min=1,
        max=500,
        help="Max events to show",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the page as JSON (same shape as GET /api/v1/defense/journal)",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        help="Render format: table | json | markdown | csv",
    ),
    out: str | None = typer.Option(
        None,
        "--out",
        help="Write the output to this path instead of stdout (for scripts)",
    ),
) -> None:
    """Read the defensive-kernel trail: what was checked, and what was reverted.

    The kernel writes one line per verdict to
    ``.iterate/defense-journal.jsonl``: a passed invariant run that let an edit
    commit, a rollback caused by a failed check (or by the tool itself), and an
    ``unmeasured`` guard that ran zero checks. Entries are returned newest
    first; ``--kind`` / ``--outcome`` / ``--tool`` are exact matches. Exit code
    0 (the trail is evidence, not a gate); an unknown filter is exit 1.

    Examples:
        ih defense journal
        ih defense journal --kind rollback --limit 20
        ih defense journal --outcome unmeasured
        ih defense journal --format csv --out defense.csv
    """
    from datetime import datetime, timezone

    from iterate_harness.defensive.journal import (
        KINDS,
        OUTCOMES,
        defense_log_csv,
        distinct_kinds,
        distinct_outcomes,
        distinct_tools,
        list_defense_events,
        render_defense_log_markdown,
        render_defense_log_table,
    )

    kind_filter = kind.strip()
    outcome_filter = outcome.strip()
    if kind_filter and kind_filter not in KINDS:
        print(
            f"Error: invalid --kind {kind!r} (allowed: {', '.join(sorted(KINDS))})",
            file=sys.stderr,
        )
        raise typer.Exit(1)
    if outcome_filter and outcome_filter not in OUTCOMES:
        print(
            f"Error: invalid --outcome {outcome!r} (allowed: {', '.join(sorted(OUTCOMES))})",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    root = _defense_project_root(project_root)
    entries, total = list_defense_events(
        root,
        kind=kind_filter,
        outcome=outcome_filter,
        tool=tool.strip(),
        limit=limit,
        offset=offset,
    )

    requested_fmt = fmt.lower().strip()
    if as_json:
        requested_fmt = "json"
    if requested_fmt not in {"table", "json", "markdown", "csv"}:
        print(
            f"Error: unknown --format {fmt!r} (allowed: table, json, markdown, csv)",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    if requested_fmt == "json":
        view = {
            "project_root": str(Path(root).resolve()),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "total": total,
            "returned": len(entries),
            "offset": offset,
            "limit": limit,
            "truncated": offset + len(entries) < total,
            "kinds": distinct_kinds(root),
            "outcomes": distinct_outcomes(root),
            "tools": distinct_tools(root),
            "entries": entries,
        }
        body = json.dumps(view, ensure_ascii=False, indent=2) + "\n"
    elif requested_fmt == "markdown":
        body = render_defense_log_markdown(entries, total, limit, offset)
    elif requested_fmt == "csv":
        body = defense_log_csv(entries, total, limit, offset)
    else:
        body = render_defense_log_table(entries, total, limit, offset) + "\n"

    if out:
        try:
            Path(out).write_text(body, encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot write {out}: {exc}", file=sys.stderr)
            raise typer.Exit(1)
        print(f"Wrote {len(entries)} defense events to {out}", flush=True)
    else:
        print(body, end="" if body.endswith("\n") else "\n", flush=True)
    raise typer.Exit(0)


@defense_app.command("check")
def defense_check_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose invariants to run (default: current directory)",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Resolve the guard and count checks without executing commands or recording",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit the result as JSON",
    ),
    fmt: str = typer.Option(
        "table",
        "--format",
        help="Render format: table | markdown | json",
    ),
    out: str | None = typer.Option(
        None,
        "--out",
        help="Write the output to this path instead of stdout (for scripts)",
    ),
) -> None:
    """Run the configured invariant guard now, without starting an agent run.

    This executes the same checks the kernel runs after every code-mode edit
    (``invariants.ensure`` assertions plus exact-match command lists, or the
    ``validation.commands`` fallback). A real run appends a ``manual-check``
    event to ``.iterate/defense-journal.jsonl`` -- including the ``unmeasured``
    case, because "the guard ran zero checks" is exactly the configuration
    problem the operator needs to see. ``--dry-run`` never records and never
    executes a command.

    Exit code: 0 when every check passed, 1 when any check failed / was
    refused / the config cannot be read, 2 when nothing is configured to run.

    Examples:
        ih defense check
        ih defense check --dry-run --json
        ih defense check --project-root /path/to/repo --format markdown
    """
    import time
    from datetime import datetime, timezone

    from iterate_harness.defensive.invariants import (
        check_invariants,
        report_outcome,
        resolve_invariants,
    )
    from iterate_harness.defensive.journal import (
        KIND_MANUAL_CHECK,
        record_defense_event,
    )
    from iterate_harness.iterate.config_loader import load_effective_config

    requested_fmt = fmt.lower().strip()
    if as_json:
        requested_fmt = "json"
    if requested_fmt not in {"table", "markdown", "json"}:
        print(
            f"Error: unknown --format {fmt!r} (allowed: table, markdown, json)",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    root = _defense_project_root(project_root)
    try:
        effective = load_effective_config(root)
    except Exception as exc:  # noqa: BLE001 - explain the config, do not traceback
        print(
            f"Error: cannot load the project config for {Path(root).resolve()}: "
            f"{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        print(
            "Fix iterate.config.yaml (or run `ih iterate init`) and retry.",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    resolved = resolve_invariants(effective)
    started = time.monotonic()
    report = check_invariants(
        root,
        ensure=resolved.ensure,
        commands=resolved.commands,
        dry_run=dry_run,
    )
    duration_ms = int((time.monotonic() - started) * 1000)
    outcome = report_outcome(report)
    source_labels = {
        "invariants": "invariants",
        "validation-fallback": "validation.commands (fallback)",
        "disabled": "explicitly disabled",
        "none": "not configured",
    }
    view = {
        "project_root": str(Path(root).resolve()),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": resolved.source,
        "source_label": source_labels.get(resolved.source, resolved.source),
        "configured": resolved.configured,
        "checks_configured": resolved.checks,
        "checks_run": report.checks_run,
        "passed": report.passed and resolved.checks > 0,
        "outcome": outcome,
        "duration_ms": duration_ms,
        "dry_run": dry_run,
        "ensure": list(resolved.ensure),
        "commands": {
            module: list(commands) for module, commands in resolved.commands.items()
        },
        "violations": [
            {"kind": v.kind, "label": v.label, "detail": v.detail}
            for v in report.violations
        ],
    }
    if not dry_run:
        if report.violations:
            reason = "; ".join(
                f"{v.kind}:{v.label} ({v.detail})" for v in report.violations[:4]
            )
        elif resolved.checks == 0:
            reason = (
                "manual check found no runnable checks: the configured guard measures "
                "nothing"
            )
        else:
            reason = f"manual check: all {report.checks_run} checks passed"
        record_defense_event(
            root,
            kind=KIND_MANUAL_CHECK,
            outcome=outcome,
            tool="ih defense check",
            path="",
            trigger="manual-check",
            reason=reason,
            checks_run=report.checks_run,
            duration_ms=duration_ms,
            rolled_back=False,
            violations=report.violations,
        )

    if requested_fmt == "json":
        body = json.dumps(view, ensure_ascii=False, indent=2) + "\n"
    elif requested_fmt == "markdown":
        body = _render_defense_check_markdown(view) + "\n"
    else:
        body = _render_defense_check_table(view) + "\n"

    if out:
        try:
            Path(out).write_text(body, encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot write {out}: {exc}", file=sys.stderr)
            raise typer.Exit(1)
        print(
            f"Wrote defensive check result to {out}"
            + (" (dry run, not recorded)" if dry_run else ""),
            flush=True,
        )
    else:
        print(body, end="" if body.endswith("\n") else "\n", flush=True)

    if resolved.checks == 0:
        raise typer.Exit(2)
    if report.passed:
        raise typer.Exit(0)
    raise typer.Exit(1)


# ---------------------------------------------------------------------------
# Memory subcommands
# ---------------------------------------------------------------------------

def _memory_project_root(project_root: str | None) -> str:
    return str(Path(project_root).expanduser()) if project_root else str(Path.cwd())


@memory_app.command("list")
def memory_list_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose memory bank to read (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
    limit: int = typer.Option(
        50,
        "--limit",
        min=1,
        max=1000,
        help="Max entries to list (default 50)",
    ),
) -> None:
    """List the project's persistent memory files.

    Shows the same bank the engine injects into the runtime prompt: the
    MEMORY.md index plus each topic file, with per-file size and modification
    time. Read-only; never creates the memory directory.

    Examples:
        ih memory list
        ih memory list --project-root /path/to/repo --json
    """
    from iterate_harness.memory.inventory import (
        build_memory_inventory,
        render_memory_inventory,
    )

    inventory = build_memory_inventory(_memory_project_root(project_root), max_entries=max(limit * 2, 500))
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_memory_inventory(inventory, limit=limit))
    raise typer.Exit(0)


@memory_app.command("search")
def memory_search_cmd(
    query: str = typer.Argument(..., help="Search text (the engine's relevance scoring)"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose memory bank to read (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
    limit: int = typer.Option(
        20,
        "--limit",
        min=1,
        max=200,
        help="Max matches to show (default 20)",
    ),
) -> None:
    """Rank memories by relevance to a query, using the engine's scorer.

    Answers "which of my memories would surface for this topic, and in what
    order" — the exact search the runtime prompt runs against the latest user
    prompt.

    Examples:
        ih memory search "fix pytest fixtures"
        ih memory search "docker compose" --json
    """
    from iterate_harness.memory.inventory import (
        build_memory_inventory,
        render_memory_inventory,
    )

    inventory = build_memory_inventory(
        _memory_project_root(project_root),
        query=query,
        max_entries=500,
    )
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_memory_inventory(inventory, limit=limit))
    raise typer.Exit(0)


@memory_app.command("show")
def memory_show_cmd(
    name: str = typer.Argument(..., help="Memory file name (e.g. pytest_tips or pytest_tips.md)"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose memory bank to read (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the entry as JSON"),
    raw: bool = typer.Option(
        False,
        "--raw",
        help="Print only the file content (no metadata, for scripting)",
    ),
) -> None:
    """Print one memory file's full content.

    Rejects names that escape the memory directory; ``MEMORY.md`` is readable
    (it is the index), but traversal and non-markdown names are refused.

    Examples:
        ih memory show pytest_tips
        ih memory show MEMORY.md --raw
    """
    from iterate_harness.memory.inventory import read_memory_entry

    root = _memory_project_root(project_root)
    entry = read_memory_entry(root, name)
    if entry is None:
        print(f"Error: memory not found: {name}", file=sys.stderr)
        raise typer.Exit(1)
    if raw:
        print(entry["content"], end="")
        raise typer.Exit(0)
    if as_json:
        print(json.dumps(entry, ensure_ascii=False, indent=2))
    else:
        print(
            f"{entry['name']} — {entry['bytes']} bytes, modified "
            f"{str(entry['modified_at'])[:19]}"
        )
        if entry.get("truncated"):
            print(f"(content truncated at {entry['bytes']} bytes)")
        print("---")
        print(entry["content"], end="")
    raise typer.Exit(0)


@memory_app.command("preview")
def memory_preview_cmd(
    prompt: str = typer.Argument(..., help="The task text to preview memory injection for"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose memory bank to read (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the preview as JSON"),
) -> None:
    """Show exactly what memory would be injected into the prompt for a task.

    Uses the runtime prompt's own builder (and the project's configured
    budgets), so the preview cannot disagree with what the model is told.
    Clipped files are called out with their included/total character counts.

    Examples:
        ih memory preview "why is the test suite flaky on CI"
    """
    from iterate_harness.memory.inventory import (
        build_memory_injection_preview,
        build_memory_inventory,
        render_memory_inventory,
    )

    root = _memory_project_root(project_root)
    preview = build_memory_injection_preview(root, prompt)
    if as_json:
        print(json.dumps(preview, ensure_ascii=False, indent=2))
    else:
        if not preview.get("enabled"):
            print(f"Memory injection is disabled — {preview.get('reason')}")
            raise typer.Exit(0)
        print(render_memory_inventory(build_memory_inventory(root, prompt=prompt)))
        print("---")
        print(str(preview.get("rendered") or ""))
    raise typer.Exit(0)


@memory_app.command("add")
def memory_add_cmd(
    title: str = typer.Argument(..., help="Title / slug for the memory file"),
    content: str | None = typer.Option(
        None,
        "--content",
        help="Memory content (inline). Use --content-file or a here-doc for longer text.",
    ),
    content_file: Path | None = typer.Option(
        None,
        "--content-file",
        help="Read memory content from this file (UTF-8)",
    ),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose memory bank to write (default: current directory)",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Overwrite an existing memory file with the same title (default: refuse)",
    ),
    prune_index: bool = typer.Option(
        False,
        "--prune-index",
        help="Also remove a dead MEMORY.md link for the same name (with --force)",
    ),
) -> None:
    """Add a memory file and link it in MEMORY.md.

    The engine injects this bank into every future runtime prompt, so a memory
    added here is durable project context, not a session note. Refuses to
    overwrite an existing file unless ``--force``.

    Examples:
        ih memory add "pytest quirks" --content "fixtures are slow; use -x for fast feedback"
        ih memory add "deploy" --content-file ./deploy-notes.md
    """
    from iterate_harness.memory.manager import add_memory_entry, list_memory_files

    root = _memory_project_root(project_root)
    if content is None and content_file is None:
        print("Error: provide --content or --content-file", file=sys.stderr)
        raise typer.Exit(1)
    if content is not None and content_file is not None:
        print("Error: --content and --content-file are mutually exclusive", file=sys.stderr)
        raise typer.Exit(1)
    if content_file is not None:
        try:
            content = content_file.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"Error: cannot read {content_file}: {exc}", file=sys.stderr)
            raise typer.Exit(1)
    if content is None or not content.strip():
        print("Error: memory content is empty", file=sys.stderr)
        raise typer.Exit(1)

    slug = re.sub(r"[^a-zA-Z0-9]+", "_", title.strip().lower()).strip("_") or "memory"
    existing = [p for p in list_memory_files(root) if p.stem == slug]
    if existing and not force:
        print(
            f"Error: memory '{slug}.md' already exists (use --force to overwrite it)",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    path = add_memory_entry(root, title, content)
    print(f"Wrote {path}")
    if existing:
        print("(overwrote existing file)")
    raise typer.Exit(0)


@memory_app.command("remove")
def memory_remove_cmd(
    name: str = typer.Argument(..., help="Memory file name to remove (e.g. pytest_tips)"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose memory bank to write (default: current directory)",
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
    prune_index: bool = typer.Option(
        False,
        "--prune-index",
        help="Remove the dead MEMORY.md link even when the file is already gone",
    ),
) -> None:
    """Delete a memory file and unlink it from MEMORY.md.

    Without ``--yes`` the command asks for confirmation (interactive only).
    ``--prune-index`` removes an index entry whose file no longer exists
    without requiring the file to be present.

    Examples:
        ih memory remove pytest_tips --yes
        ih memory remove stale_notes --prune-index
    """
    from iterate_harness.memory.manager import prune_memory_index, remove_memory_entry

    root = _memory_project_root(project_root)
    target = Path(name).name
    if target.endswith(".md"):
        target = target[: -len(".md")]
    if not yes:
        try:
            confirmed = typer.confirm(f"Remove memory '{target}' and its MEMORY.md link?")
        except typer.Abort:
            raise typer.Exit(1)
        if not confirmed:
            print("Aborted.")
            raise typer.Exit(1)
    removed = remove_memory_entry(root, target)
    if removed:
        print(f"Removed {target}")
        raise typer.Exit(0)
    if prune_index:
        pruned = prune_memory_index(root, target)
        if pruned:
            print(f"Removed dead MEMORY.md link for {target}")
            raise typer.Exit(0)
    print(f"Error: memory not found: {target}", file=sys.stderr)
    raise typer.Exit(1)


# ---------------------------------------------------------------------------
# Skills subcommands (read-only workbench)
# ---------------------------------------------------------------------------

def _skills_project_root(project_root: str | None) -> str:
    return str(Path(project_root).expanduser()) if project_root else str(Path.cwd())


@skills_app.callback(invoke_without_command=True)
def skills_root_cmd(
    ctx: typer.Context,
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose plugin layers to load (default: current directory)",
    ),
) -> None:
    """Inspect the skills the engine will actually load for this project.

    Bare ``ih skills`` prints the effective inventory plus every shadowed
    definition, conflict, malformed SKILL.md and unreachable skill. Nothing is
    executed and no directory is created.

    Examples:
        ih skills
        ih skills list --query review
        ih skills show review
        ih skills validate
    """
    if ctx.invoked_subcommand is not None:
        return
    from iterate_harness.skills.inventory import (
        build_skill_inventory,
        render_skill_inventory,
    )

    inventory = build_skill_inventory(_skills_project_root(project_root))
    print(render_skill_inventory(inventory))
    raise typer.Exit(0)


@skills_app.command("list")
def skills_list_cmd(
    query: str = typer.Option(
        "",
        "--query",
        "-q",
        help="Match name, command, alias, description and body (case-insensitive)",
    ),
    source: str = typer.Option(
        "",
        "--source",
        help="Filter by source: bundled, user, plugin or extra",
    ),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose plugin layers to load (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
    limit: int = typer.Option(
        100,
        "--limit",
        min=1,
        max=1000,
        help="Max skills to print (default 100)",
    ),
    all_rows: bool = typer.Option(
        False,
        "--all",
        help="Include fully shadowed definitions in the listing",
    ),
) -> None:
    """List every loaded skill with its effective source and invocation.

    The summary counts are always for the whole project; ``--query`` and
    ``--source`` only narrow the printed slice, so a filtered view never hides
    a problem elsewhere.

    Examples:
        ih skills list
        ih skills list --source user --json
        ih skills list --query pytest --all
    """
    from iterate_harness.skills.inventory import (
        build_skill_inventory,
        render_skill_inventory,
    )

    inventory = build_skill_inventory(
        _skills_project_root(project_root),
        query=query,
        source=source,
    )
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_skill_inventory(inventory, limit=limit, show_shadowed=all_rows))
    raise typer.Exit(0)


@skills_app.command("show")
def skills_show_cmd(
    name: str = typer.Argument(..., help="Skill command, name, display name or alias"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose plugin layers to load (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the skill record as JSON"),
    raw: bool = typer.Option(
        False,
        "--raw",
        help="Print only the SKILL.md content (no metadata, for scripting)",
    ),
    effective_only: bool = typer.Option(
        False,
        "--effective-only",
        help="Refuse to fall back to a fully shadowed definition",
    ),
) -> None:
    """Print one skill's resolved metadata and full content.

    Resolution prefers the effective definition (the one the runtime actually
    loads), then falls back to a shadowed one so an override can be compared
    with what it replaced. Unknown names get close-match suggestions and exit 1.

    Examples:
        ih skills show review
        ih skills show /review --raw
        ih skills show review --json --effective-only
    """
    from iterate_harness.skills.inventory import read_skill, suggest_skill_names

    root = _skills_project_root(project_root)
    detail = read_skill(root, name, include_shadowed=not effective_only)
    if detail is None:
        print(f"Error: skill not found: {name}", file=sys.stderr)
        if not effective_only:
            suggestions = suggest_skill_names(root, name)
            if suggestions:
                print("Did you mean: " + ", ".join(suggestions), file=sys.stderr)
        raise typer.Exit(1)
    if raw:
        print(detail["content"], end="")
        raise typer.Exit(0)
    if as_json:
        print(json.dumps(detail, ensure_ascii=False, indent=2))
        raise typer.Exit(0)
    status = "effective" if detail.get("effective") else "SHADOWED (not loaded)"
    print(f"{detail.get('command_name') or detail.get('name')} [{detail.get('source_label')}] — {status}")
    print(f"name: {detail.get('name')}")
    print(f"invocation: {detail.get('invocation') or '(none)'}")
    print(f"model_available: {detail.get('model_available')}")
    print(f"path: {detail.get('path') or '(unknown)'}")
    print(f"description: {detail.get('description')}")
    problems = detail.get("problems") or []
    if problems:
        print("problems:")
        for problem in problems:
            print(f"  [{problem.get('kind')}] {problem.get('detail')}")
    if detail.get("content_truncated"):
        print(f"(content truncated at {detail.get('content_chars')} chars)")
    print("---")
    print(detail.get("content", ""), end="")
    raise typer.Exit(0)


@skills_app.command("validate")
def skills_validate_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose plugin layers to load (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the findings as JSON"),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Treat warnings (shadowing, dead skills) as failures too",
    ),
) -> None:
    """Check every SKILL.md for encoding/frontmatter errors and unreachable skills.

    Exit codes: 0 healthy, 1 problems (or warnings with ``--strict``), 2 usage
    error. Suitable as a CI gate before shipping a custom skill set.

    Examples:
        ih skills validate
        ih skills validate --strict --json
    """
    from iterate_harness.skills.inventory import build_skill_inventory

    inventory = build_skill_inventory(_skills_project_root(project_root))
    problems = inventory["problems"]
    warnings = inventory["warnings"]
    failed = bool(problems) or (strict and bool(warnings))
    if as_json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "summary": inventory["summary"],
                    "problems": problems,
                    "warnings": warnings,
                    "conflicts": inventory["conflicts"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for problem in problems:
            print(
                f"[problem] {problem.get('name')}: {problem.get('detail')}\n"
                f"  path: {problem.get('path') or '(unknown)'}\n"
                f"  remedy: {problem.get('remedy')}"
            )
        if strict:
            for warning in warnings:
                print(
                    f"[warning] {warning.get('name')}: {warning.get('detail')}\n"
                    f"  remedy: {warning.get('remedy')}"
                )
        if failed:
            print(
                f"FAILED: {len(problems)} problem(s), {len(warnings)} warning(s)",
                file=sys.stderr,
            )
        else:
            print(
                f"OK: {inventory['summary']['effective']} effective skill(s), "
                f"no problems"
                + (f", {len(warnings)} warning(s) ignored" if warnings else "")
            )
    raise typer.Exit(1 if failed else 0)


# ---------------------------------------------------------------------------
# Plugins subcommands (workbench + install/remove)
# ---------------------------------------------------------------------------

def _plugins_project_root(project_root: str | None) -> str:
    return str(Path(project_root).expanduser()) if project_root else str(Path.cwd())


@plugins_app.callback(invoke_without_command=True)
def plugins_root_cmd(
    ctx: typer.Context,
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose project-level plugins to scan (default: current directory)",
    ),
) -> None:
    """Inspect the plugins the runtime will actually load for this project.

    Bare ``ih plugins`` prints every discovered plugin, its enabled/disabled
    reason, the skills/commands/agents/tools/hooks/MCP servers it contributes,
    shadowed bundled skills, and every problem with a copyable remedy. It also
    shows project plugins the runtime is ignoring because
    ``allow_project_plugins`` is false — a plugin that used to be invisible.

    Examples:
        ih plugins
        ih plugins list --source user
        ih plugins show demo
        ih plugins validate --strict
        ih plugins install ./my-plugin
        ih plugins remove demo --yes
    """
    if ctx.invoked_subcommand is not None:
        return
    from iterate_harness.plugins.inventory import (
        build_plugin_inventory,
        render_plugin_inventory,
    )

    inventory = build_plugin_inventory(project_root=_plugins_project_root(project_root))
    print(render_plugin_inventory(inventory))
    raise typer.Exit(0)


@plugins_app.command("list")
def plugins_list_cmd(
    query: str = typer.Option(
        "",
        "--query",
        "-q",
        help="Match name, directory, description, path and contribution names",
    ),
    source: str = typer.Option(
        "",
        "--source",
        help="Filter by source: user, project, extra or invalid",
    ),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose project-level plugins to scan (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the inventory as JSON"),
    limit: int = typer.Option(
        100,
        "--limit",
        min=1,
        max=1000,
        help="Max plugins to print (default 100)",
    ),
) -> None:
    """List plugins with source, enabled state and contribution counts.

    Summary counts always describe every plugin; ``--query`` and ``--source``
    only narrow the printed slice, so a filtered view never hides a problem
    elsewhere.

    Examples:
        ih plugins list
        ih plugins list --source project --json
        ih plugins list --query fixture
    """
    from iterate_harness.plugins.inventory import (
        build_plugin_inventory,
        render_plugin_inventory,
    )

    inventory = build_plugin_inventory(
        project_root=_plugins_project_root(project_root),
        query=query,
        source=source,
    )
    if as_json:
        print(json.dumps(inventory, ensure_ascii=False, indent=2))
    else:
        print(render_plugin_inventory(inventory, limit=limit))
    raise typer.Exit(0)


@plugins_app.command("show")
def plugins_show_cmd(
    name: str = typer.Argument(..., help="Plugin manifest name or install directory name"),
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose project-level plugins to scan (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the plugin record as JSON"),
) -> None:
    """Print one plugin's state, contributions, shadowed skills and problems.

    Unknown names get close-match suggestions and exit 1.

    Examples:
        ih plugins show demo
        ih plugins show demo --json
    """
    from iterate_harness.plugins.inventory import get_plugin, suggest_plugin_names

    root = _plugins_project_root(project_root)
    detail = get_plugin(project_root=root, name=name)
    if detail is None:
        print(f"Error: plugin not found: {name}", file=sys.stderr)
        suggestions = suggest_plugin_names(project_root=root, name=name)
        if suggestions:
            print("Did you mean: " + ", ".join(suggestions), file=sys.stderr)
        raise typer.Exit(1)
    if as_json:
        print(json.dumps(detail, ensure_ascii=False, indent=2))
        raise typer.Exit(0)
    print(
        f"{detail['name']} {detail['version'] or '(no version)'} "
        f"[{detail['source_label']}/{'enabled' if detail['enabled'] else 'disabled'}]"
    )
    print(f"directory: {detail['directory']}")
    print(f"path: {detail['path']}")
    print(f"manifest: {detail['manifest_path']}")
    print(f"enabled: {detail['enabled']} — {detail['enabled_reason']}")
    if detail["description"]:
        print(f"description: {detail['description']}")
    if detail["load_error"]:
        print(f"load_error: {detail['load_error']}")
    for kind, label in (
        ("skills", "skills"),
        ("commands", "commands"),
        ("agents", "agents"),
        ("tools", "tools"),
        ("hooks", "hooks"),
        ("mcp_servers", "MCP servers"),
    ):
        items = detail["contributions"].get(kind) or []
        print(f"{label} ({len(items)}):")
        for item in items:
            suffix = f" — {item['description']}" if item.get("description") else ""
            print(f"  {item['name']}{suffix}")
    if detail["shadowed_skills"]:
        print("shadowed skills:")
        for shadow in detail["shadowed_skills"]:
            print(f"  {shadow['detail']}")
    if detail["problems"]:
        print("problems:")
        for problem in detail["problems"]:
            print(f"  [{problem['kind']}] {problem['detail']}")
            print(f"    remedy: {problem['remedy']}")
    raise typer.Exit(0)


@plugins_app.command("validate")
def plugins_validate_cmd(
    project_root: str | None = typer.Option(
        None,
        "--project-root",
        help="Project whose project-level plugins to scan (default: current directory)",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the findings as JSON"),
    strict: bool = typer.Option(
        False,
        "--strict",
        help="Treat warnings (blocked project plugins, orphan dirs, shadows) as failures too",
    ),
) -> None:
    """Check every plugin manifest and contribution file.

    Exit codes: 0 healthy, 1 problems (or warnings with ``--strict``). Suitable
    as a CI gate before shipping a plugin set.

    Examples:
        ih plugins validate
        ih plugins validate --strict --json
    """
    from iterate_harness.plugins.inventory import build_plugin_inventory

    inventory = build_plugin_inventory(project_root=_plugins_project_root(project_root))
    problems = inventory["problems"]
    warnings = inventory["warnings"]
    failed = bool(problems) or (strict and bool(warnings))
    if as_json:
        print(
            json.dumps(
                {
                    "ok": not failed,
                    "summary": inventory["summary"],
                    "problems": problems,
                    "warnings": warnings,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for problem in problems:
            print(
                f"[problem] {problem.get('target')}: {problem.get('detail')}\n"
                f"  path: {problem.get('path') or '(unknown)'}\n"
                f"  remedy: {problem.get('remedy')}"
            )
        if strict:
            for warning in warnings:
                print(
                    f"[warning] {warning.get('target')}: {warning.get('detail')}\n"
                    f"  remedy: {warning.get('remedy')}"
                )
        if failed:
            print(
                f"FAILED: {len(problems)} problem(s), {len(warnings)} warning(s)",
                file=sys.stderr,
            )
        else:
            print(
                f"OK: {inventory['summary']['enabled']} enabled plugin(s), no problems"
                + (f", {len(warnings)} warning(s) ignored" if warnings else "")
            )
    raise typer.Exit(1 if failed else 0)


@plugins_app.command("install")
def plugins_install_cmd(
    source: str = typer.Argument(
        ...,
        help="Plugin directory containing plugin.json (or .claude-plugin/plugin.json)",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        help="Replace an already-installed plugin with the same directory name",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the result as JSON"),
) -> None:
    """Install a plugin directory into the user plugin directory.

    The manifest is validated before anything is copied, and the copy is
    staged and swapped into place so an interrupted install cannot leave a
    half-written plugin. Enable/disable stays in settings.json
    (``enabled_plugins``); project plugins still require
    ``allow_project_plugins``.

    Examples:
        ih plugins install ./my-plugin
        ih plugins install ./my-plugin --force
    """
    from iterate_harness.plugins.installer import install_plugin_from_path

    try:
        installed = install_plugin_from_path(source, overwrite=force)
    except FileExistsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    if as_json:
        print(json.dumps({"status": "ok", "path": str(installed)}, ensure_ascii=False, indent=2))
    else:
        print(f"Installed plugin: {installed}")
        print("Next: `ih plugins show <name>` to inspect contributions; restart a session to load it.")
    raise typer.Exit(0)


@plugins_app.command("remove")
def plugins_remove_cmd(
    name: str = typer.Argument(..., help="Installed plugin manifest name or directory name"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
    as_json: bool = typer.Option(False, "--json", help="Emit the result as JSON"),
) -> None:
    """Remove a user-installed plugin directory.

    Only directories directly under ``~/.iterate-harness/plugins`` that contain
    a manifest can be removed, so a mistyped name cannot delete anything else.
    Use ``--yes`` for scripts and CI.

    Examples:
        ih plugins remove demo --yes
    """
    from iterate_harness.plugins.installer import uninstall_plugin

    if not yes:
        if not sys.stdin.isatty():
            print(
                "Error: non-interactive removal requires --yes (no prompt is possible).",
                file=sys.stderr,
            )
            raise typer.Exit(1)
        try:
            confirmed = typer.confirm(f"Remove installed plugin '{name}'?")
        except typer.Abort:
            raise typer.Exit(1)
        if not confirmed:
            print("Aborted.")
            raise typer.Exit(1)
    try:
        removed = uninstall_plugin(name)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise typer.Exit(1)
    if not removed:
        print(f"Error: plugin not installed: {name}", file=sys.stderr)
        raise typer.Exit(1)
    if as_json:
        print(json.dumps({"status": "ok", "removed": name}, ensure_ascii=False, indent=2))
    else:
        print(f"Removed plugin: {name}")
    raise typer.Exit(0)


# ---------------------------------------------------------------------------
# Main command
# ---------------------------------------------------------------------------

@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-v",
        help="Show version and exit",
        callback=_version_callback,
        is_eager=True,
    ),
    # --- Session ---
    continue_session: bool = typer.Option(
        False,
        "--continue",
        "-c",
        help="Continue the most recent conversation in the current directory",
        rich_help_panel="Session",
    ),
    resume: str | None = typer.Option(
        None,
        "--resume",
        "-r",
        help="Resume a conversation by session ID (pass '' to open the picker)",
        rich_help_panel="Session",
    ),
    # --- Model & Effort ---
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        help="Model alias (e.g. 'sonnet', 'opus') or full model ID",
        rich_help_panel="Model & Effort",
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help="Effort level for the session (low, medium, high, max)",
        rich_help_panel="Model & Effort",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        help="Override verbose mode setting from config",
        rich_help_panel="Model & Effort",
    ),
    max_turns: int | None = typer.Option(
        None,
        "--max-turns",
        help="Maximum number of agentic turns (enforced by default in --print; optional cap for interactive mode)",
        rich_help_panel="Model & Effort",
    ),
    # --- Output ---
    print_mode: str | None = typer.Option(
        None,
        "--print",
        "-p",
        help="Print response and exit. Pass your prompt as the value: -p 'your prompt'",
        rich_help_panel="Output",
    ),
    output_format: str | None = typer.Option(
        None,
        "--output-format",
        help="Output format with --print: text (default), json, or stream-json",
        rich_help_panel="Output",
    ),
    admin_opt_in: bool = typer.Option(
        False,
        "--admin-opt-in",
        help="With --print: explicitly allow local-management slash commands (/config, /login, /permissions, ...). Off by default — remote invocations must opt in.",
        rich_help_panel="Output",
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Preview resolved runtime config, skills, commands, and tools without executing the model or tools",
        rich_help_panel="Output",
    ),
    # --- Permissions ---
    permission_mode: str | None = typer.Option(
        None,
        "--permission-mode",
        help="Permission mode: default, plan, or full_auto",
        rich_help_panel="Permissions",
    ),
    dangerously_skip_permissions: bool = typer.Option(
        False,
        "--dangerously-skip-permissions",
        help="Bypass all permission checks (only for sandboxed environments)",
        rich_help_panel="Permissions",
    ),
    allowed_tools: Optional[list[str]] = typer.Option(
        None,
        "--allowed-tools",
        help="Comma or space-separated list of tool names to allow",
        rich_help_panel="Permissions",
    ),
    disallowed_tools: Optional[list[str]] = typer.Option(
        None,
        "--disallowed-tools",
        help="Comma or space-separated list of tool names to deny",
        rich_help_panel="Permissions",
    ),
    # --- System & Context ---
    system_prompt: str | None = typer.Option(
        None,
        "--system-prompt",
        "-s",
        help="Override the default system prompt",
        rich_help_panel="System & Context",
    ),
    append_system_prompt: str | None = typer.Option(
        None,
        "--append-system-prompt",
        help="Append text to the default system prompt",
        rich_help_panel="System & Context",
    ),
    settings_file: str | None = typer.Option(
        None,
        "--settings",
        help="Path to a JSON settings file to load (replaces the default ~/.iterate-harness/settings.json)",
        rich_help_panel="System & Context",
    ),
    base_url: str | None = typer.Option(
        None,
        "--base-url",
        help="Anthropic-compatible API base URL",
        rich_help_panel="System & Context",
    ),
    api_key: str | None = typer.Option(
        None,
        "--api-key",
        "-k",
        help="API key (overrides config and environment)",
        rich_help_panel="System & Context",
    ),
    api_format: str | None = typer.Option(
        None,
        "--api-format",
        help="API format: 'anthropic' (default) or 'openai' (OpenAI-compatible: DeepSeek, DashScope, SiliconFlow, etc.)",
        rich_help_panel="System & Context",
    ),
    theme: str | None = typer.Option(
        None,
        "--theme",
        help="TUI theme: default, dark, minimal, cyberpunk, solarized, or custom name",
        rich_help_panel="System & Context",
    ),
    # --- Advanced ---
    debug: bool = typer.Option(
        False,
        "--debug",
        "-d",
        help="Enable debug logging",
        rich_help_panel="Advanced",
    ),
    cwd: str = typer.Option(
        "",
        "--cwd",
        help="Working directory for the session (default: current directory)",
        hidden=True,
    ),
    backend_only: bool = typer.Option(
        False,
        "--backend-only",
        help="Run the structured backend host for the React terminal UI",
        hidden=True,
    ),
    task_worker: bool = typer.Option(
        False,
        "--task-worker",
        help="Run the stdin-driven headless worker loop used for background agent tasks",
        hidden=True,
    ),
    task_mode: str | None = typer.Option(
        None,
        "--task-mode",
        help="Task mode ('code' or 'iterate') for the session; workers inherit "
        "the leader's mode so subagents run the same defensive kernel",
        hidden=True,
    ),
    restore_session: str | None = typer.Option(
        None,
        "--restore-session",
        help="Internal: restore the given session id when the React frontend "
        "spawns the backend host (errors out when the session is missing)",
        hidden=True,
    ),
) -> None:
    """Start an interactive session or run a single prompt."""
    _maybe_start_background_auto_update()
    if ctx.invoked_subcommand is not None:
        return

    import asyncio
    import logging

    if debug:
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
            stream=sys.stderr,
        )
        logging.getLogger("iterate_harness").setLevel(logging.DEBUG)
    elif os.environ.get("ITERATE_LOG_LEVEL"):
        level_name = os.environ["ITERATE_LOG_LEVEL"].upper()
        level = getattr(logging, level_name, None)
        if not isinstance(level, int):
            print(
                f"Unknown ITERATE_LOG_LEVEL {os.environ['ITERATE_LOG_LEVEL']!r}, defaulting to WARNING.",
                file=sys.stderr,
            )
            level = logging.WARNING
        logging.basicConfig(level=level, format="%(asctime)s [%(name)s] %(levelname)s %(message)s", stream=sys.stderr)

    if dangerously_skip_permissions:
        permission_mode = "full_auto"

    # Validate --settings explicitly: a path that does not exist silently
    # falls back to the default config file (load_settings treats it as if
    # nothing was passed), which is an easy foot-gun. Error out instead.
    if settings_file:
        settings_file = str(Path(settings_file).expanduser().resolve())
        if not Path(settings_file).is_file():
            print(
                f"Error: --settings file not found: {settings_file}",
                file=sys.stderr,
            )
            raise typer.Exit(1)

    # Apply --theme override to settings
    if theme:
        from iterate_harness.config.settings import load_settings, save_settings

        settings = load_settings()
        settings.theme = theme
        save_settings(settings)
        print(f"Theme set to {theme} (persisted to global settings).", file=sys.stderr)

    # Resolve the working directory at call time (the typer default is
    # evaluated at import time, which is stale for any long-lived process).
    cwd = str(Path(cwd).expanduser()) if cwd else str(Path.cwd())

    from iterate_harness.ui.app import run_print_mode, run_repl, run_task_worker

    if dry_run and (continue_session or resume is not None):
        print("Error: --dry-run does not support --continue/--resume yet.", file=sys.stderr)
        raise typer.Exit(1)

    if restore_session and dry_run:
        print("Error: --dry-run does not support --restore-session.", file=sys.stderr)
        raise typer.Exit(1)

    # ``--restore-session`` is how the React frontend's spawned backend host
    # receives the resumed conversation. Fail closed when the session cannot
    # be loaded: silently starting an empty session would fabricate a resume.
    restore_messages: list[dict[str, object]] | None = None
    restore_tool_metadata: dict[str, object] | None = None
    if restore_session:
        from iterate_harness.services.session_storage import load_session_by_id

        restored = load_session_by_id(cwd, restore_session)
        if restored is None:
            print(f"Error: --restore-session session not found: {restore_session}", file=sys.stderr)
            raise typer.Exit(1)
        messages = restored.get("messages")
        if not isinstance(messages, list):
            print(
                f"Error: session {restore_session} has no message history; cannot restore.",
                file=sys.stderr,
            )
            raise typer.Exit(1)
        restore_messages = messages
        metadata = restored.get("tool_metadata")
        restore_tool_metadata = metadata if isinstance(metadata, dict) else None
        restored_model = restored.get("model")
        if model is None and isinstance(restored_model, str) and restored_model:
            model = restored_model

    if dry_run:
        prompt = print_mode.strip() if print_mode is not None else None
        if print_mode is not None and not prompt:
            print("Error: -p/--print requires a prompt value, e.g. -p 'your prompt'", file=sys.stderr)
            raise typer.Exit(1)
        preview = _build_dry_run_preview(
            prompt=prompt,
            cwd=cwd,
            model=model,
            max_turns=max_turns,
            base_url=base_url,
            system_prompt=system_prompt,
            append_system_prompt=append_system_prompt,
            api_key=api_key,
            api_format=api_format,
            permission_mode=permission_mode,
            config_path=settings_file,
            effort=effort,
            verbose=verbose or None,
            allowed_tools=_split_tool_names(allowed_tools),
            disallowed_tools=_split_tool_names(disallowed_tools),
        )
        effective_output_format = output_format or "text"
        if effective_output_format == "text":
            print(_format_dry_run_preview(preview))
        elif effective_output_format == "json":
            print(json.dumps(preview, ensure_ascii=False, indent=2))
        elif effective_output_format == "stream-json":
            print(json.dumps(preview, ensure_ascii=False))
        else:
            print(
                "Error: --dry-run only supports --output-format text, json, or stream-json",
                file=sys.stderr,
            )
            raise typer.Exit(1)
        return

    # -p/--print is a non-interactive one-shot; --continue/--resume launch an
    # interactive REPL. Combining them used to silently DROP the prompt and
    # open the TUI (a pipe/CI run then hung on a full-screen UI). Reject the
    # combination instead of guessing which side the user meant.
    if print_mode is not None and (continue_session or resume is not None):
        print(
            "Error: -p/--print cannot be combined with --continue or --resume "
            "(print mode starts a fresh one-shot session).",
            file=sys.stderr,
        )
        raise typer.Exit(1)

    # Handle --continue and --resume flags
    if continue_session or resume is not None:
        from iterate_harness.services.session_storage import (
            list_session_snapshots,
            load_session_by_id,
            load_session_snapshot,
        )

        session_data = None
        if continue_session:
            session_data = load_session_snapshot(cwd)
            if session_data is None:
                print("No previous session found in this directory.", file=sys.stderr)
                raise typer.Exit(1)
            print(f"Continuing session: {session_data.get('summary', '(untitled)')[:60]}")
        elif resume == "" or resume is None:
            # --resume with no value: show session picker
            sessions = list_session_snapshots(cwd, limit=10)
            if not sessions:
                print("No saved sessions found.", file=sys.stderr)
                raise typer.Exit(1)
            print("Saved sessions:")
            for i, s in enumerate(sessions, 1):
                print(f"  {i}. [{s['session_id']}] {s.get('summary', '?')[:50]} ({s['message_count']} msgs)")
            choice = typer.prompt("Enter session number or ID")
            try:
                idx = int(choice) - 1
                if 0 <= idx < len(sessions):
                    session_data = load_session_by_id(cwd, sessions[idx]["session_id"])
                else:
                    print("Invalid selection.", file=sys.stderr)
                    raise typer.Exit(1)
            except ValueError:
                session_data = load_session_by_id(cwd, choice)
            if session_data is None:
                print(f"Session not found: {choice}", file=sys.stderr)
                raise typer.Exit(1)
        else:
            session_data = load_session_by_id(cwd, resume)
            if session_data is None:
                print(f"Session not found: {resume}", file=sys.stderr)
                raise typer.Exit(1)

        restored_messages = session_data.get("messages")
        if not isinstance(restored_messages, list):
            # Fail closed: a snapshot without message history cannot be
            # restored — error instead of opening an empty session that only
            # claims to be resumed.
            print(
                "Session snapshot is incomplete (no message history); cannot restore.",
                file=sys.stderr,
            )
            raise typer.Exit(1)
        restored_metadata = session_data.get("tool_metadata")
        restore_session_id = str(session_data.get("session_id") or "")

        # Pass restored session to the REPL
        asyncio.run(
            run_repl(
                prompt=None,
                cwd=cwd,
                model=session_data.get("model") or model,
                backend_only=backend_only,
                base_url=base_url,
                system_prompt=system_prompt,
                append_system_prompt=append_system_prompt,
                api_key=api_key,
                restore_messages=restored_messages,
                restore_tool_metadata=restored_metadata if isinstance(restored_metadata, dict) else None,
                restore_session_id=restore_session_id,
                permission_mode=permission_mode,
                api_format=api_format,
                config_path=settings_file,
                effort=effort,
                verbose=verbose or None,
                allowed_tools=_split_tool_names(allowed_tools),
                disallowed_tools=_split_tool_names(disallowed_tools),
            )
        )
        return

    if print_mode is not None:
        prompt = print_mode.strip()
        if not prompt:
            print("Error: -p/--print requires a prompt value, e.g. -p 'your prompt'", file=sys.stderr)
            raise typer.Exit(1)
        effective_output_format = output_format or "text"
        if effective_output_format not in ("text", "json", "stream-json"):
            print(
                "Error: --output-format must be one of: text, json, stream-json "
                f"(got '{output_format}')",
                file=sys.stderr,
            )
            raise typer.Exit(1)
        try:
            asyncio.run(
                run_print_mode(
                    prompt=prompt,
                    output_format=effective_output_format,
                    cwd=cwd,
                    model=model,
                    base_url=base_url,
                    system_prompt=system_prompt,
                    append_system_prompt=append_system_prompt,
                    api_key=api_key,
                    api_format=api_format,
                    permission_mode=permission_mode,
                    max_turns=max_turns,
                    config_path=settings_file,
                    effort=effort,
                    verbose=verbose or None,
                    allowed_tools=_split_tool_names(allowed_tools),
                    disallowed_tools=_split_tool_names(disallowed_tools),
                    admin_opt_in=admin_opt_in,
                )
            )
        except typer.Exit:
            raise
        except SystemExit:
            raise
        except Exception as exc:
            # A failed print-mode run must exit non-zero with a concise
            # message, not a bare traceback or a silent success.
            print(f"Error: print run failed: {exc}", file=sys.stderr)
            raise typer.Exit(1) from exc
        return

    if task_worker:
        asyncio.run(
            run_task_worker(
                cwd=cwd,
                model=model,
                max_turns=max_turns,
                base_url=base_url,
                system_prompt=system_prompt,
                append_system_prompt=append_system_prompt,
                api_key=api_key,
                api_format=api_format,
                permission_mode=permission_mode,
                task_mode=task_mode,
                config_path=settings_file,
                effort=effort,
                verbose=verbose or None,
                allowed_tools=_split_tool_names(allowed_tools),
                disallowed_tools=_split_tool_names(disallowed_tools),
            )
        )
        return

    asyncio.run(
        run_repl(
            prompt=None,
            cwd=cwd,
            model=model,
            max_turns=max_turns,
            backend_only=backend_only,
            base_url=base_url,
            system_prompt=system_prompt,
            append_system_prompt=append_system_prompt,
            api_key=api_key,
            api_format=api_format,
            restore_messages=restore_messages,
            restore_tool_metadata=restore_tool_metadata,
            restore_session_id=restore_session or "",
            permission_mode=permission_mode,
            config_path=settings_file,
            effort=effort,
            verbose=verbose or None,
            allowed_tools=_split_tool_names(allowed_tools),
            disallowed_tools=_split_tool_names(disallowed_tools),
        )
    )


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    # ``python -m iterate_harness.cli`` used to exit 0 without printing a
    # single byte: the app was only wired up in ``iterate_harness.__main__``,
    # so importing the module succeeded, did nothing, and looked like a
    # successful empty run. Run the app here so the module path behaves like
    # the package path.
    app()
