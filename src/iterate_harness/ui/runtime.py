"""Shared runtime assembly for headless and Textual UIs."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

from iterate_harness.api.client import AnthropicApiClient, SupportsStreamingMessages
from iterate_harness.api.openai_client import OpenAICompatibleClient
from iterate_harness.api.provider import auth_status, detect_provider
from iterate_harness.bridge import get_bridge_manager
from iterate_harness.commands import (
    CommandContext,
    CommandRegistry,
    CommandResult,
    MemoryCommandBackend,
    create_default_command_registry,
    lookup_skill_slash_command,
    remote_invocation_allowed,
)
from iterate_harness.config import get_config_file_path, load_settings
from iterate_harness.config.settings import ResolvedAuth, Settings
from iterate_harness.engine import QueryEngine
from iterate_harness.engine.messages import (
    ConversationMessage,
    ToolResultBlock,
    ToolUseBlock,
    sanitize_conversation_messages,
)
from iterate_harness.engine.query import MaxTurnsExceeded
from iterate_harness.engine.stream_events import StreamEvent
from iterate_harness.hooks import HookEvent, HookExecutionContext, HookExecutor
from iterate_harness.hooks.hot_reload import HookReloader
from iterate_harness.hooks.loader import load_hook_registry
from iterate_harness.mcp.client import McpClientManager
from iterate_harness.mcp.config import load_mcp_server_configs
from iterate_harness.permissions import build_permission_checker
from iterate_harness.plugins import LoadedPlugin
from iterate_harness.plugins.loader import load_plugins
from iterate_harness.prompts import build_runtime_system_prompt
from iterate_harness.state import AppState, AppStateStore
from iterate_harness.services.session_backend import DEFAULT_SESSION_BACKEND, SessionBackend
from iterate_harness.tools import ToolRegistry, create_default_tool_registry
from iterate_harness.keybindings import load_keybindings
from iterate_harness.themes.loader import theme_payload

log = logging.getLogger(__name__)

PermissionPrompt = Callable[[str, str], Awaitable[bool]]
AskUserPrompt = Callable[[str], Awaitable[str]]
AskUserSelect = Callable[[str, list[dict[str, str]]], Awaitable[str]]
SystemPrinter = Callable[[str], Awaitable[None]]
StreamRenderer = Callable[[StreamEvent], Awaitable[None]]
ClearHandler = Callable[[], Awaitable[None]]


def _resolve_vision_config(settings: Settings) -> dict[str, str]:
    """Resolve the vision model configuration from settings or environment.

    Priority: settings.vision fields > environment variables > empty.
    """
    from iterate_harness.config.settings import VisionModelConfig

    cfg = settings.vision
    if cfg.is_configured:
        return {
            "model": cfg.model,
            "api_key": cfg.api_key,
            "base_url": cfg.base_url,
        }

    # Fall back to environment variables
    env_cfg = VisionModelConfig.from_env()
    if env_cfg.is_configured:
        return {
            "model": env_cfg.model,
            "api_key": env_cfg.api_key,
            "base_url": env_cfg.base_url,
        }

    return {}


@dataclass
class RuntimeBundle:
    """Shared runtime objects for one interactive session."""

    api_client: SupportsStreamingMessages
    cwd: str
    mcp_manager: McpClientManager
    tool_registry: ToolRegistry
    app_state: AppStateStore
    hook_executor: HookExecutor
    engine: QueryEngine
    commands: CommandRegistry
    external_api_client: bool
    enforce_max_turns: bool = True
    session_id: str = ""
    settings_overrides: dict[str, Any] = field(default_factory=dict)
    session_backend: SessionBackend = DEFAULT_SESSION_BACKEND
    extra_skill_dirs: tuple[str, ...] = ()
    extra_plugin_roots: tuple[str, ...] = ()
    memory_backend: MemoryCommandBackend | None = None
    include_project_memory: bool = True
    config_path: str | None = None
    #: ``--append-system-prompt`` text re-applied on every prompt rebuild.
    append_system_prompt: str | None = None

    def current_settings(self) -> Settings:
        """Return the effective settings for this session.

        We persist most settings to disk (``~/.iterate-harness/settings.json``), but
        CLI options like ``--model``/``--api-format`` should remain in effect for
        the lifetime of the running process. Without this overlay, issuing any
        slash command (e.g. ``/fast``) would refresh UI state from disk and
        "snap back" the model/provider to whatever is stored in the config file.
        """
        return load_settings(
            Path(self.config_path).expanduser().resolve() if self.config_path else None
        ).merge_cli_overrides(**self.settings_overrides)

    def session_system_prompt(self, *, latest_user_prompt: str | None = None) -> str:
        """Build the runtime system prompt with ``--append-system-prompt`` applied.

        Every prompt rebuild (plain turn, ``/command`` submission, pending
        continuation) must route through here: rebuilding without the
        appended text silently dropped the flag after the first rebuild.
        """
        prompt = build_runtime_system_prompt(
            self.current_settings(),
            cwd=self.cwd,
            latest_user_prompt=latest_user_prompt,
            extra_skill_dirs=self.extra_skill_dirs,
            extra_plugin_roots=self.extra_plugin_roots,
            include_project_memory=self.include_project_memory,
        )
        extra = (self.append_system_prompt or "").strip()
        if extra:
            prompt = f"{prompt}\n\n{extra}"
        style = self._output_style_instruction()
        if style:
            prompt = f"{prompt}\n\n{style}"
        return prompt

    def _output_style_instruction(self) -> str:
        """Return the selected output style as a system-prompt directive.

        ``/output-style`` used to persist a name and say "set", while nothing
        ever read the style's content: a user creating
        ``~/.iterate-harness/output_styles/verbose.md`` and selecting it saw
        zero change. The style text is now appended to the system prompt on
        every rebuild (``default`` adds nothing).
        """
        name = (self.current_settings().output_style or "").strip()
        if not name or name == "default":
            return ""
        from iterate_harness.output_styles.loader import load_output_styles

        for style in load_output_styles():
            if style.name == name and style.content.strip():
                return f"# Output style: {style.name}\n{style.content.strip()}"
        return ""

    def current_plugins(self) -> list[LoadedPlugin]:
        """Return currently visible plugins for the working tree."""
        return load_plugins(
            self.current_settings(),
            self.cwd,
            extra_roots=self.extra_plugin_roots,
        )

    def hook_summary(self) -> str:
        """Return the current hook summary."""
        return load_hook_registry(self.current_settings(), self.current_plugins()).summary()

    def plugin_summary(self) -> str:
        """Return the current plugin summary."""
        plugins = self.current_plugins()
        if not plugins:
            return "No plugins discovered."
        lines = ["Plugins:"]
        for plugin in plugins:
            state = "enabled" if plugin.enabled else "disabled"
            lines.append(f"- {plugin.manifest.name} [{state}] {plugin.manifest.description}")
        return "\n".join(lines)

    def mcp_summary(self) -> str:
        """Return the current MCP summary."""
        statuses = self.mcp_manager.list_statuses()
        if not statuses:
            return "No MCP servers configured."
        lines = ["MCP servers:"]
        for status in statuses:
            suffix = f" - {status.detail}" if status.detail else ""
            lines.append(f"- {status.name}: {status.state}{suffix}")
            if status.tools:
                lines.append(f"  tools: {', '.join(tool.name for tool in status.tools)}")
            if status.resources:
                lines.append(f"  resources: {', '.join(resource.uri for resource in status.resources)}")
        return "\n".join(lines)


def _resolve_api_client_from_settings(settings: Settings) -> SupportsStreamingMessages:
    """Build the appropriate API client for the resolved settings."""
    # Ensure profile fields (base_url, model, api_format) are projected to settings
    settings = settings.materialize_active_profile()

    def _safe_resolve_auth() -> ResolvedAuth:
        try:
            return settings.resolve_auth()
        except Exception:
            print(
                "Error: No API key configured.\n"
                "  Run `ih auth login` to set up authentication, or set the\n"
                "  ANTHROPIC_API_KEY (or OPENAI_API_KEY) environment variable.",
                file=sys.stderr,
            )
            raise SystemExit(1)

    if settings.api_format in ("openai", "openai_compat"):
        auth = _safe_resolve_auth()
        return OpenAICompatibleClient(
            api_key=auth.value,
            base_url=settings.base_url,
            timeout=settings.timeout,
        )
    auth = _safe_resolve_auth()
    return AnthropicApiClient(
        api_key=auth.value,
        base_url=settings.base_url,
        timeout=settings.timeout,
    )


async def build_runtime(
    *,
    prompt: str | None = None,
    cwd: str | None = None,
    model: str | None = None,
    max_turns: int | None = None,
    base_url: str | None = None,
    system_prompt: str | None = None,
    api_key: str | None = None,
    api_format: str | None = None,
    active_profile: str | None = None,
    api_client: SupportsStreamingMessages | None = None,
    permission_prompt: PermissionPrompt | None = None,
    ask_user_prompt: AskUserPrompt | None = None,
    ask_user_select: AskUserSelect | None = None,
    restore_messages: list[dict[str, object]] | None = None,
    restore_tool_metadata: dict[str, object] | None = None,
    enforce_max_turns: bool = True,
    session_backend: SessionBackend | None = None,
    permission_mode: str | None = None,
    extra_skill_dirs: Iterable[str | Path] | None = None,
    extra_plugin_roots: Iterable[str | Path] | None = None,
    memory_backend: MemoryCommandBackend | None = None,
    include_project_memory: bool = True,
    task_mode: str | None = None,
    config_path: str | Path | None = None,
    effort: str | None = None,
    verbose: bool | None = None,
    allowed_tools: Iterable[str] | None = None,
    disallowed_tools: Iterable[str] | None = None,
    append_system_prompt: str | None = None,
) -> RuntimeBundle:
    """Build the shared runtime for an IterateHarness session."""
    settings_overrides: dict[str, Any] = {
        "model": model,
        "max_turns": max_turns,
        "base_url": base_url,
        "system_prompt": system_prompt,
        "api_key": api_key,
        "api_format": api_format,
        "active_profile": active_profile,
        "permission_mode": permission_mode,
        "effort": effort,
        "verbose": verbose,
        "allowed_tools": list(allowed_tools) if allowed_tools else None,
        "disallowed_tools": list(disallowed_tools) if disallowed_tools else None,
    }
    resolved_config_path = str(Path(config_path).expanduser().resolve()) if config_path else None
    settings = load_settings(Path(resolved_config_path) if resolved_config_path else None).merge_cli_overrides(
        **settings_overrides
    )
    cwd = str(Path(cwd).expanduser().resolve()) if cwd else str(Path.cwd())
    normalized_skill_dirs = tuple(str(Path(path).expanduser().resolve()) for path in (extra_skill_dirs or ()))
    normalized_plugin_roots = tuple(str(Path(path).expanduser().resolve()) for path in (extra_plugin_roots or ()))
    plugins = load_plugins(settings, cwd, extra_roots=normalized_plugin_roots)
    if api_client:
        resolved_api_client = api_client
    else:
        resolved_api_client = _resolve_api_client_from_settings(settings)
    mcp_manager = McpClientManager(load_mcp_server_configs(settings, plugins))
    try:
        await mcp_manager.connect_all()
    except Exception:
        # MCP is best-effort: a config typo / unreachable endpoint must not
        # abort runtime construction (the web UI should still boot and show
        # the server as failed). ``connect_all`` per-server failure handling
        # already marks individual servers failed; this catch is for
        # unexpected top-level errors.
        log.exception("MCP connect_all failed; continuing with partial MCP state")
    tool_registry = create_default_tool_registry(mcp_manager)
    # Register plugin-provided tools
    for plugin in plugins:
        if plugin.enabled and plugin.tools:
            for tool in plugin.tools:
                tool_registry.register(tool)
    provider = detect_provider(settings)
    bridge_manager = get_bridge_manager()
    app_state = AppStateStore(
        AppState(
            # Show the effective runtime model (after CLI/env/profile merges),
            # not profile.last_model which may be stale.
            model=settings.model,
            permission_mode=settings.permission.mode.value,
            theme=settings.theme,
            cwd=cwd,
            provider=provider.name,
            auth_status=auth_status(settings),
            base_url=settings.base_url or "",
            vim_enabled=settings.vim_mode,
            voice_enabled=settings.voice_mode,
            voice_available=provider.voice_supported,
            voice_reason=provider.voice_reason,
            fast_mode=settings.fast_mode,
            effort=settings.effort,
            passes=settings.passes,
            mcp_connected=sum(1 for status in mcp_manager.list_statuses() if status.state == "connected"),
            mcp_failed=sum(1 for status in mcp_manager.list_statuses() if status.state == "failed"),
            bridge_sessions=len(bridge_manager.list_sessions()),
            output_style=settings.output_style,
            keybindings=load_keybindings(),
            theme_config=theme_payload(settings.theme),
        )
    )
    hook_reloader = HookReloader(get_config_file_path())
    hook_executor = HookExecutor(
        hook_reloader.current_registry() if api_client is None else load_hook_registry(settings, plugins),
        HookExecutionContext(
            cwd=Path(cwd).resolve(),
            api_client=resolved_api_client,
            default_model=settings.model,
        ),
    )
    # The configured cap is the default, not a CLI-only override: discarding
    # ``settings.max_turns`` in the interactive path silently disabled the one
    # runaway-loop guard a user can set from config, while ``/turns show``
    # still advertised the (never enforced) value. ``enforce_max_turns`` keeps
    # its distinct meaning: re-apply the saved cap after every run, which
    # would otherwise undo an explicit ``/turns unlimited``.
    #
    # An explicit cap always wins. Otherwise the default cap (``settings.max_turns``,
    # default 200) applies to enforcing surfaces (``--print``) but NOT to a plain
    # interactive console, which stays unbounded-by-default — max-turns is an
    # *optional* cap for interactive use (CLI help) and the turns selector
    # presents "unlimited" as the active choice there.
    engine_max_turns = max_turns if max_turns is not None else (
        settings.max_turns if enforce_max_turns else None
    )
    system_prompt_text = build_runtime_system_prompt(
        settings,
        cwd=cwd,
        latest_user_prompt=prompt,
        extra_skill_dirs=normalized_skill_dirs,
        extra_plugin_roots=normalized_plugin_roots,
        include_project_memory=include_project_memory,
    )
    appended_prompt = (append_system_prompt or "").strip()
    if appended_prompt:
        # ``--append-system-prompt`` extends the assembled prompt (the flag
        # used to be parsed but silently dropped). ``build_system_prompt``
        # treats a custom prompt as a REPLACEMENT, so the append must happen
        # after assembly — mirroring ``RuntimeBundle.session_system_prompt``.
        system_prompt_text = f"{system_prompt_text}\n\n{appended_prompt}"
    from uuid import uuid4

    session_id = uuid4().hex[:12]

    restored_metadata: dict[str, object] = {
        "permission_mode": settings.permission.mode.value,
        "read_file_state": [],
        "invoked_skills": [],
        "async_agent_state": [],
        "async_agent_tasks": [],
        "recent_work_log": [],
        "recent_verified_work": [],
        "task_focus_state": {
            "goal": "",
            "recent_goals": [],
            "active_artifacts": [],
            "verified_state": [],
            "next_step": "",
        },
        "compact_checkpoints": [],
    }
    if isinstance(restore_tool_metadata, dict):
        for key, value in restore_tool_metadata.items():
            restored_metadata[key] = value

    engine = QueryEngine(
        api_client=resolved_api_client,
        tool_registry=tool_registry,
        permission_checker=build_permission_checker(settings),
        cwd=cwd,
        model=settings.model,
        system_prompt=system_prompt_text,
        max_tokens=settings.max_tokens,
        context_window_tokens=settings.context_window_tokens or settings.memory.context_window_tokens,
        auto_compact_threshold_tokens=(
            settings.auto_compact_threshold_tokens
            or settings.memory.auto_compact_threshold_tokens
        ),
        max_turns=engine_max_turns,
        permission_prompt=permission_prompt,
        ask_user_prompt=ask_user_prompt,
        ask_user_select=ask_user_select,
        hook_executor=hook_executor,
        tool_metadata={
            "mcp_manager": mcp_manager,
            "bridge_manager": bridge_manager,
            "extra_skill_dirs": normalized_skill_dirs,
            "extra_plugin_roots": normalized_plugin_roots,
            "session_id": session_id,
            "vision_model_config": _resolve_vision_config(settings),
            **restored_metadata,
        },
    )
    # Restore messages from a saved session if provided
    if restore_messages:
        restored = sanitize_conversation_messages(
            [ConversationMessage.model_validate(m) for m in restore_messages]
        )
        engine.load_messages(restored)

    # Task-mode inheritance (design §20.5): workers spawned by a ``code``-mode
    # leader carry ``--task-mode code`` and must run their own defensive
    # kernel; ``iterate`` workers keep the 1.x review loop. No-op when unset.
    if task_mode:
        engine.set_task_mode(task_mode)

    # Start Docker sandbox if configured
    if settings.sandbox.enabled and settings.sandbox.backend == "docker":
        from iterate_harness.sandbox.session import start_docker_sandbox

        try:
            await start_docker_sandbox(settings, session_id, Path(cwd))
        except Exception:
            # Never leak a half-built runtime: MCP stdio subprocesses started
            # by connect_all() above must be closed before the partial failure
            # propagates (fail_if_unavailable semantics preserved — a required
            # sandbox failing to start still aborts the build).
            try:
                await mcp_manager.close()
            except Exception:
                log.debug("additional MCP close failure during build abort", exc_info=True)
            raise

    return RuntimeBundle(
        api_client=resolved_api_client,
        cwd=cwd,
        mcp_manager=mcp_manager,
        tool_registry=tool_registry,
        app_state=app_state,
        hook_executor=hook_executor,
        engine=engine,
        commands=create_default_command_registry(
            plugin_commands=[
                command
                for plugin in plugins
                if plugin.enabled
                for command in plugin.commands
            ]
        ),
        external_api_client=api_client is not None,
        enforce_max_turns=enforce_max_turns or max_turns is not None,
        session_id=session_id,
        settings_overrides=settings_overrides,
        session_backend=session_backend or DEFAULT_SESSION_BACKEND,
        extra_skill_dirs=normalized_skill_dirs,
        extra_plugin_roots=normalized_plugin_roots,
        memory_backend=memory_backend,
        include_project_memory=include_project_memory,
        config_path=resolved_config_path,
        append_system_prompt=append_system_prompt,
    )


async def start_runtime(bundle: RuntimeBundle) -> None:
    """Run session start hooks."""
    await bundle.hook_executor.execute(
        HookEvent.SESSION_START,
        {"cwd": bundle.cwd, "event": HookEvent.SESSION_START.value},
    )


async def close_runtime(bundle: RuntimeBundle) -> None:
    """Close runtime-owned resources (best-effort; never raises).

    Every resource call is wrapped so a teardown failure (subprocess already
    reaped, dead docker container, MCP exec error) cannot prevent the
    remaining resources — and the SESSION_END hook — from running.
    """
    from iterate_harness.sandbox.session import stop_docker_sandbox

    try:
        await stop_docker_sandbox()
    except Exception:
        log.exception("closing docker sandbox failed (continuing)")
    # Extract local environment rules from session before closing
    try:
        from iterate_harness.personalization.session_hook import update_rules_from_session
        update_rules_from_session(bundle.engine.messages)
    except Exception:
        pass  # personalization is best-effort, never block session end

    try:
        await bundle.mcp_manager.close()
    except Exception:
        log.exception("closing MCP manager failed (continuing)")
    try:
        await bundle.hook_executor.execute(
            HookEvent.SESSION_END,
            {"cwd": bundle.cwd, "event": HookEvent.SESSION_END.value},
        )
    except Exception:
        log.exception("SESSION_END hook failed (continuing)")


def _last_user_text(messages: list[ConversationMessage]) -> str:
    for msg in reversed(messages):
        if msg.role == "user" and msg.text.strip():
            return msg.text.strip()
    return ""


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


def _format_pending_tool_results(messages: list[ConversationMessage]) -> str | None:
    """Render a compact summary when we stop after tool execution but before the follow-up model turn."""
    if not messages:
        return None

    last = messages[-1]
    if last.role != "user":
        return None
    tool_results = [block for block in last.content if isinstance(block, ToolResultBlock)]
    if not tool_results:
        return None

    tool_uses_by_id: dict[str, ToolUseBlock] = {}
    assistant_text = ""
    for msg in reversed(messages[:-1]):
        if msg.role != "assistant":
            continue
        if not msg.tool_uses:
            continue
        assistant_text = msg.text.strip()
        for tu in msg.tool_uses:
            tool_uses_by_id[tu.id] = tu
        break

    lines: list[str] = [
        "Pending continuation: tool results were produced, but the model did not get a chance to respond yet."
    ]
    if assistant_text:
        lines.append(f"Last assistant message: {_truncate(assistant_text, 400)}")

    max_results = 3
    for tr in tool_results[:max_results]:
        matched_tu = tool_uses_by_id.get(tr.tool_use_id)
        if matched_tu is not None:
            raw_input = json.dumps(matched_tu.input, ensure_ascii=True, sort_keys=True)
            lines.append(
                f"- {matched_tu.name} {_truncate(raw_input, 200)} -> {_truncate(tr.content.strip(), 400)}"
            )
        else:
            lines.append(
                f"- tool_result[{tr.tool_use_id}] -> {_truncate(tr.content.strip(), 400)}"
            )

    if len(tool_results) > max_results:
        lines.append(f"(+{len(tool_results) - max_results} more tool results)")

    lines.append("To continue from these results, run: /continue [COUNT].")
    return "\n".join(lines)


def sync_app_state(bundle: RuntimeBundle) -> None:
    """Refresh UI state from current settings and dynamic keybindings."""
    settings = bundle.current_settings()
    if bundle.enforce_max_turns:
        bundle.engine.set_max_turns(settings.max_turns)
    provider = detect_provider(settings)
    bundle.app_state.set(
        model=settings.model,
        permission_mode=settings.permission.mode.value,
        theme=settings.theme,
        cwd=bundle.cwd,
        provider=provider.name,
        auth_status=auth_status(settings),
        base_url=settings.base_url or "",
        vim_enabled=settings.vim_mode,
        voice_enabled=settings.voice_mode,
        voice_available=provider.voice_supported,
        voice_reason=provider.voice_reason,
        fast_mode=settings.fast_mode,
        effort=settings.effort,
        passes=settings.passes,
        mcp_connected=sum(1 for status in bundle.mcp_manager.list_statuses() if status.state == "connected"),
        mcp_failed=sum(1 for status in bundle.mcp_manager.list_statuses() if status.state == "failed"),
        bridge_sessions=len(get_bridge_manager().list_sessions()),
        output_style=settings.output_style,
        keybindings=load_keybindings(),
        theme_config=theme_payload(settings.theme),
    )


def refresh_runtime_client(bundle: RuntimeBundle) -> None:
    """Refresh the active runtime client after provider/auth/profile changes."""
    settings = bundle.current_settings()
    if not bundle.external_api_client:
        bundle.api_client = _resolve_api_client_from_settings(settings)
        bundle.engine.set_api_client(bundle.api_client)
        bundle.hook_executor.update_context(
            api_client=bundle.api_client,
            default_model=settings.model,
        )
    bundle.engine.set_model(settings.model)
    sync_app_state(bundle)


async def handle_line(
    bundle: RuntimeBundle,
    line: str,
    *,
    print_system: SystemPrinter,
    render_event: StreamRenderer,
    clear_output: ClearHandler,
    remote_context: bool = False,
    remote_admin_opt_in_requested: bool = False,
    propagate_errors: bool = False,
) -> bool:
    """Handle one submitted line for either headless or TUI rendering.

    ``remote_context=True`` marks a model-driven / non-interactive invocation
    (e.g. ``--print`` driven by an orchestrator) so that local-management
    slash commands (``remote_invocable=False``) are refused unless the caller
    explicitly opts in. Interactive consoles pass the default and keep full
    access.

    ``propagate_errors=True`` is the non-interactive contract: a failed model
    turn is surfaced AND re-raised (after the session snapshot) so the caller
    can exit non-zero. Interactive consoles keep the default (contain the
    error and stay alive).
    """
    if not bundle.external_api_client:
        bundle.hook_executor.update_registry(
            load_hook_registry(bundle.current_settings(), bundle.current_plugins())
        )

    command_context = CommandContext(
        engine=bundle.engine,
        hooks_summary=bundle.hook_summary(),
        mcp_summary=bundle.mcp_summary(),
        plugin_summary=bundle.plugin_summary(),
        cwd=bundle.cwd,
        tool_registry=bundle.tool_registry,
        app_state=bundle.app_state,
        session_backend=bundle.session_backend,
        session_id=bundle.session_id,
        extra_skill_dirs=bundle.extra_skill_dirs,
        extra_plugin_roots=bundle.extra_plugin_roots,
        memory_backend=bundle.memory_backend,
        include_project_memory=bundle.include_project_memory,
    )
    parsed = bundle.commands.lookup(line) or lookup_skill_slash_command(line, command_context)
    if parsed is not None:
        command, args = parsed
        if remote_context:
            allowed, refusal_detail = remote_invocation_allowed(
                command, admin_opt_in_requested=remote_admin_opt_in_requested
            )
            if not allowed:
                # Surface a crisp refusal and skip the handler entirely — a
                # remote caller must never mutate local credentials/config.
                await print_system(refusal_detail)
                return True
        try:
            result = await command.handler(
                args,
                command_context,
            )
        except Exception as exc:  # noqa: BLE001 - a bad /command must not kill the TUI
            # Handlers raise on ordinary user error (unknown provider profile,
            # bad task id, …). An escape here used to propagate out of the
            # backend request loop (which only catches cancellation) and kill
            # the whole interactive session — one typo ended the process.
            log.exception("slash command %r failed", parsed[0])
            await print_system(f"Command failed: {type(exc).__name__}: {exc}")
            return True
        if result.refresh_runtime:
            refresh_runtime_client(bundle)
        await _render_command_result(result, print_system, clear_output, render_event)
        if result.submit_prompt is not None:
            original_model = bundle.engine.model
            if result.submit_model:
                bundle.engine.set_model(result.submit_model)
            submit_prompt = result.submit_prompt
            system_prompt = bundle.session_system_prompt(latest_user_prompt=submit_prompt)
            bundle.engine.set_system_prompt(system_prompt)
            try:
                async for event in bundle.engine.submit_message(submit_prompt):
                    await render_event(event)
            except MaxTurnsExceeded as exc:
                await print_system(f"Stopped after {exc.max_turns} turns (max_turns).")
                pending = _format_pending_tool_results(bundle.engine.messages)
                if pending:
                    await print_system(pending)
            finally:
                if result.submit_model:
                    bundle.engine.set_model(original_model)
            bundle.session_backend.save_snapshot(
                cwd=bundle.cwd,
                # Record the model this turn actually ran under - the engine
                # model may already be restored to the pre-command value by
                # the finally block above.
                model=result.submit_model or bundle.engine.model,
                system_prompt=system_prompt,
                messages=bundle.engine.messages,
                usage=bundle.engine.total_usage,
                session_id=bundle.session_id,
                tool_metadata=bundle.engine.tool_metadata,
            )
        if result.continue_pending:
            settings = bundle.current_settings()
            if bundle.enforce_max_turns:
                bundle.engine.set_max_turns(settings.max_turns)
            system_prompt = bundle.session_system_prompt(
                latest_user_prompt=_last_user_text(bundle.engine.messages)
            )
            bundle.engine.set_system_prompt(system_prompt)
            turns = result.continue_turns if result.continue_turns is not None else bundle.engine.max_turns
            try:
                async for event in bundle.engine.continue_pending(max_turns=turns):
                    await render_event(event)
            except MaxTurnsExceeded as exc:
                await print_system(f"Stopped after {exc.max_turns} turns (max_turns).")
                pending = _format_pending_tool_results(bundle.engine.messages)
                if pending:
                    await print_system(pending)
            bundle.session_backend.save_snapshot(
                cwd=bundle.cwd,
                model=settings.model,
                system_prompt=system_prompt,
                messages=bundle.engine.messages,
                usage=bundle.engine.total_usage,
                session_id=bundle.session_id,
                tool_metadata=bundle.engine.tool_metadata,
            )
        sync_app_state(bundle)
        return not result.should_exit

    settings = bundle.current_settings()
    if bundle.enforce_max_turns:
        bundle.engine.set_max_turns(settings.max_turns)
    system_prompt = bundle.session_system_prompt(latest_user_prompt=line)
    bundle.engine.set_system_prompt(system_prompt)
    failure: Exception | None = None
    try:
        async for event in bundle.engine.submit_message(line):
            await render_event(event)
    except MaxTurnsExceeded as exc:
        await print_system(f"Stopped after {exc.max_turns} turns (max_turns).")
        pending = _format_pending_tool_results(bundle.engine.messages)
        if pending:
            await print_system(pending)
    except asyncio.CancelledError:
        # User interrupt / shutdown: propagate (the caller owns teardown), but
        # the snapshot below is skipped intentionally — the turn is incomplete.
        raise
    except Exception as exc:
        # An unexpected query failure must never crash the whole backend: the
        # TUI request loop and backend_host have no except clause, so a bare
        # escape here would tear down the process (or wedge the web session).
        # Surface it, snapshot whatever survived, and keep the loop alive —
        # unless the caller asked for the non-interactive contract
        # (``propagate_errors``), where the error is re-raised after the
        # snapshot so the process can exit non-zero.
        log.exception("submit_message raised for line: %.200s", line)
        if not propagate_errors:
            await print_system(
                f"Session error: {type(exc).__name__}: {exc}\nThe session is still healthy."
            )
        failure = exc
    try:
        bundle.session_backend.save_snapshot(
            cwd=bundle.cwd,
            model=settings.model,
            system_prompt=system_prompt,
            messages=bundle.engine.messages,
            usage=bundle.engine.total_usage,
            session_id=bundle.session_id,
            tool_metadata=bundle.engine.tool_metadata,
        )
    except Exception:
        log.exception("snapshot save failed (session continues)")
    sync_app_state(bundle)
    if failure is not None and propagate_errors:
        raise failure
    return True


async def _render_command_result(
    result: CommandResult,
    print_system: SystemPrinter,
    clear_output: ClearHandler,
    render_event: StreamRenderer | None = None,
) -> None:
    if result.clear_screen:
        await clear_output()
    if result.replay_messages and render_event is not None:
        # Replay restored conversation messages as transcript events
        from iterate_harness.engine.stream_events import AssistantTextDelta, AssistantTurnComplete
        from iterate_harness.api.usage import UsageSnapshot

        await clear_output()
        await print_system("Session restored:")
        for msg in result.replay_messages:
            if msg.role == "user":
                await print_system(f"> {msg.text}")
            elif msg.role == "assistant" and msg.text.strip():
                await render_event(AssistantTextDelta(text=msg.text))
                await render_event(AssistantTurnComplete(message=msg, usage=UsageSnapshot()))
    if result.message and not result.replay_messages:
        await print_system(result.message)
