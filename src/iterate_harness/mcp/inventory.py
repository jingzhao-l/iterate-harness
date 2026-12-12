"""MCP workbench: live status, tools/resources and one-off calls.

MCP servers are the harness's biggest external extension surface, but before
this module the only surfaces were:

* ``ih capabilities`` / the console's *Capabilities* page — a **static** view of
  the configured servers (command exists? URL parses?). It never starts one, so
  it cannot answer "is my server actually connected, what tools does it expose,
  and why did it fail on the last run?";
* a live run, where a broken server only surfaced as a failed tool call long
  after the operator left the console.

:func:`build_mcp_inventory` keeps the static checks and adds an explicit,
bounded **probe**: it starts each configured server, lists its tools and
resources, and shuts it down again. Nothing here is allowed to hang the caller —
every probe and every call is clamped by a timeout — and every failure carries a
copyable remedy instead of a stack trace. :func:`call_mcp_tool` and
:func:`read_mcp_resource` expose the same connections one-shot from the CLI, so
an operator can test an MCP tool without spending a model turn.

The module is read-only with respect to the project and the settings file. It
only starts the servers the project already configured, exactly as a run
would.
"""

from __future__ import annotations

import asyncio
import datetime
import difflib
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Awaitable, Iterable, cast
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from ..config.settings import Settings, load_settings
from .config import load_mcp_server_configs_with_sources

UTC = datetime.timezone.utc

#: Default per-server probe budget. A server that never finishes its handshake
#: must not turn a diagnostic command into an indefinite wait; 15 s is longer
#: than a cold `npx` start on a normal machine and short enough to keep the
#: command useful in CI.
DEFAULT_PROBE_TIMEOUT_SECONDS = 30.0
#: Closing a session is best-effort; never let it extend the probe budget.
CLOSE_TIMEOUT_SECONDS = 5.0
#: Upper bound accepted from callers (CLI/HTTP). Longer means a hung server.
MAX_TIMEOUT_SECONDS = 300.0

_SENSITIVE_QUERY_KEYS = frozenset(
    {
        "access_token",
        "apikey",
        "api_key",
        "auth",
        "authorization",
        "key",
        "password",
        "secret",
        "sig",
        "signature",
        "token",
    }
)

#: Substrings that mark an stdio argument as carrying a credential. Command
#: lines are shown in the terminal and the console, and MCP servers are often
#: launched as ``--token <value>`` or with ``TOKEN=<value>`` in the environment.
_SECRET_ARG_MARKERS = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "api-key",
    "apikey",
    "authorization",
    "credential",
)


def _is_secret_name(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _SECRET_ARG_MARKERS)


def _sensitive_arg_values(args: object) -> list[str]:
    """Return stdio argument values that must not be echoed back."""
    if not isinstance(args, list):
        return []
    values: list[str] = []
    redact_next = False
    for item in args:
        text = str(item)
        if redact_next:
            if text.strip():
                values.append(text)
            redact_next = False
            continue
        name, sep, value = text.partition("=")
        if sep and value.strip() and _is_secret_name(name):
            values.append(value)
            continue
        if text.startswith("-") and _is_secret_name(text):
            redact_next = True
    return values


class UnknownMcpServerError(ValueError):
    """Raised when a requested server name is not configured."""

    def __init__(self, name: str, available: Iterable[str]) -> None:
        self.name = name
        self.available = sorted(available)
        suggestions = difflib.get_close_matches(name, self.available, n=3)
        detail = f"unknown MCP server: {name}"
        if suggestions:
            detail += f"; did you mean: {', '.join(suggestions)}"
        elif self.available:
            detail += f"; configured: {', '.join(self.available)}"
        else:
            detail += "; no MCP servers are configured (settings.json -> mcp_servers)"
        super().__init__(detail)


class McpCallError(RuntimeError):
    """A one-shot tool/resource call could not be completed."""


def _problem(kind: str, name: str, detail: str, remedy: str) -> dict[str, str]:
    return {"kind": kind, "name": name, "detail": detail, "remedy": remedy}


def _redact_url(raw: str) -> str:
    """Hide credentials in a URL before it reaches a terminal or the console.

    ``target`` is printed in ``ih mcp status`` and returned by the HTTP route,
    so a token embedded as userinfo or as a query parameter (a common pattern
    for hosted MCP endpoints) must not be echoed back. The host and path stay
    visible because they are what the operator needs to identify the server.
    """
    parsed = urlparse(raw.strip())
    if not parsed.scheme and not parsed.netloc:
        return raw
    netloc = parsed.netloc
    if "@" in netloc:
        userinfo, _, host = netloc.rpartition("@")
        # Keep a human username when the URL uses ``user:password``; a bare
        # userinfo token (``https://<token>@host``) is itself the credential,
        # so hide it entirely instead of promoting it to a visible username.
        if ":" in userinfo:
            netloc = f"{userinfo.split(':', 1)[0]}:***@{host}"
        else:
            netloc = f"***@{host}"
    query = [
        (key, "***" if key.lower() in _SENSITIVE_QUERY_KEYS else value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
    ]
    return urlunparse(
        (
            parsed.scheme,
            netloc,
            parsed.path,
            parsed.params,
            urlencode(query),
            parsed.fragment,
        )
    )


def _scrub_detail(text: str, config: object) -> str:
    """Remove configured secrets from a library error message.

    HTTP client errors routinely embed the full request URL (including its
    query token). The redacted display target is reused here so a failed probe
    cannot leak a credential through the ``detail`` field either.
    """
    if not text:
        return text
    raw_url = config.get("url") if isinstance(config, dict) else getattr(config, "url", None)
    if isinstance(raw_url, str) and raw_url.strip():
        scrubbed = _redact_url(raw_url)
        text = text.replace(raw_url.strip(), scrubbed)
    headers = config.get("headers") if isinstance(config, dict) else getattr(config, "headers", None)
    if isinstance(headers, dict):
        for value in headers.values():
            if isinstance(value, str) and len(value) >= 8:
                text = text.replace(value, "***")
    env = config.get("env") if isinstance(config, dict) else getattr(config, "env", None)
    if isinstance(env, dict):
        for key, value in env.items():
            if isinstance(value, str) and len(value) >= 8 and any(
                marker in str(key).lower()
                for marker in ("token", "key", "secret", "password", "auth")
            ):
                text = text.replace(value, "***")
    args = config.get("args") if isinstance(config, dict) else getattr(config, "args", None)
    for value in _sensitive_arg_values(args):
        if len(value) >= 4:
            text = text.replace(value, "***")
    return text


def _redact_stdio_args(args: list[object]) -> str:
    """Render stdio arguments with credential-bearing values masked."""
    rendered: list[str] = []
    redact_next = False
    for item in args:
        text = str(item)
        if redact_next:
            rendered.append("***")
            redact_next = False
            continue
        name, sep, value = text.partition("=")
        if sep and value.strip() and _is_secret_name(name):
            rendered.append(f"{name}=***")
            continue
        rendered.append(text)
        if text.startswith("-") and _is_secret_name(text):
            redact_next = True
    return " ".join(rendered)


def mcp_transport_preview(config: object) -> dict[str, str]:
    """Return a human-readable transport + target for one MCP config.

    Targets are redacted: the returned value is shown in terminals, JSON output
    and the WebUI, and hosted MCP endpoints commonly carry their token in the
    URL.
    """
    if hasattr(config, "type"):
        transport = str(getattr(config, "type") or "unknown")
    elif isinstance(config, dict):
        transport = str(config.get("type") or "unknown")
    else:
        transport = "unknown"

    if transport == "stdio":
        command = getattr(config, "command", None) if not isinstance(config, dict) else config.get("command")
        args = getattr(config, "args", None) if not isinstance(config, dict) else config.get("args")
        rendered_args = (
            _redact_stdio_args(args) if isinstance(args, list) and args else ""
        )
        target = " ".join(part for part in (str(command or "").strip(), rendered_args.strip()) if part).strip()
        return {"transport": "stdio", "target": target or "configured"}
    if transport in {"http", "ws"}:
        url = getattr(config, "url", None) if not isinstance(config, dict) else config.get("url")
        raw = str(url or "").strip()
        return {"transport": transport, "target": _redact_url(raw) if raw else "configured"}
    return {"transport": transport, "target": "configured"}


def validate_mcp_server(name: str, config: object) -> dict[str, Any]:
    """Statically validate one MCP server config.

    The checks deliberately mirror what a connection attempt would fail on
    (missing executable, missing cwd, malformed URL) without performing the
    connection. ``remedy`` is populated for errors so the CLI/console can show
    a copyable fix instead of just a red badge.
    """
    preview = mcp_transport_preview(config)
    issues: list[str] = []
    remedies: list[str] = []
    transport = preview["transport"]

    if transport == "stdio":
        command = getattr(config, "command", None) if not isinstance(config, dict) else config.get("command")
        raw_cwd = getattr(config, "cwd", None) if not isinstance(config, dict) else config.get("cwd")
        command_text = str(command or "").strip()
        if not command_text:
            issues.append("missing command")
            remedies.append(
                f"Set `mcp_servers.{name}.command` to an executable (settings.json or the plugin's mcp.json)."
            )
        elif shutil.which(command_text) is None:
            issues.append(f"command not found in PATH: {command_text}")
            remedies.append(
                f"Install `{command_text}` or change `mcp_servers.{name}.command` to an absolute executable path."
            )
        if raw_cwd:
            resolved_cwd = Path(str(raw_cwd)).expanduser()
            if not resolved_cwd.exists():
                issues.append(f"cwd does not exist: {resolved_cwd}")
                remedies.append(f"Create `{resolved_cwd}` or fix `mcp_servers.{name}.cwd`.")
    elif transport in {"http", "ws"}:
        raw_url = getattr(config, "url", None) if not isinstance(config, dict) else config.get("url")
        parsed = urlparse(str(raw_url or "").strip())
        expected = {"http", "https"} if transport == "http" else {"ws", "wss"}
        if parsed.scheme not in expected or not parsed.netloc:
            issues.append(f"invalid {transport} url: {preview['target']}")
            schemes = " or ".join(f"`{scheme}://`" for scheme in sorted(expected))
            remedies.append(
                f"Use an absolute URL starting with {schemes} for `mcp_servers.{name}.url`."
            )

    return {
        "name": name,
        **preview,
        "status": "error" if issues else "ok",
        "issues": issues,
        "remedy": " ".join(remedies),
    }


def _schema_arguments(schema: object) -> dict[str, list[str]]:
    """Return required/optional argument names for one tool input schema."""
    if not isinstance(schema, dict):
        return {"required": [], "optional": []}
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return {"required": [], "optional": []}
    raw_required = schema.get("required")
    required = (
        sorted(str(name) for name in raw_required if isinstance(name, str))
        if isinstance(raw_required, list)
        else []
    )
    optional = sorted(str(name) for name in properties if name not in required)
    return {"required": required, "optional": optional}


def _run(coro: Awaitable[Any]) -> Any:
    """Run a coroutine from sync code, even when a loop is already running.

    The CLI is synchronous and the FastAPI route is a plain ``def`` (so it runs
    in a worker thread), but tests and other callers may invoke this from inside
    an event loop. In that case the coroutine is executed on a dedicated thread
    with its own loop instead of raising ``RuntimeError: asyncio.run() cannot be
    called from a running event loop``.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)  # type: ignore[arg-type]
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="mcp-probe") as pool:
        return pool.submit(asyncio.run, coro).result()  # type: ignore[arg-type]


def _coerce_timeout(timeout_seconds: float | None) -> float:
    """Clamp a caller-supplied timeout into the supported range."""
    if timeout_seconds is None:
        return DEFAULT_PROBE_TIMEOUT_SECONDS
    try:
        value = float(timeout_seconds)
    except (TypeError, ValueError):
        return DEFAULT_PROBE_TIMEOUT_SECONDS
    if value <= 0 or value != value:  # NaN
        return DEFAULT_PROBE_TIMEOUT_SECONDS
    return min(value, MAX_TIMEOUT_SECONDS)


def _failed_remedy(name: str, detail: str, *, timeout_seconds: float) -> str:
    if "timed out" in detail.lower():
        return (
            f"Server `{name}` did not answer within {timeout_seconds:g}s. Raise `--timeout` "
            f"for a slow cold start, or check that it can start outside the harness "
            f"(run its command directly in a terminal and read its stderr)."
        )
    return (
        f"Run the server's command directly in a terminal to see its stderr, then fix "
        f"`mcp_servers.{name}` in settings.json (or the contributing plugin's mcp.json). "
        f"`ih capabilities` shows static problems without starting it."
    )


async def _probe_one(
    name: str, config: object, *, timeout_seconds: float
) -> dict[str, Any]:
    """Start one server, list its tools/resources, then close it."""
    from .client import McpClientManager

    started = time.monotonic()
    manager = McpClientManager({name: config})
    try:
        await asyncio.wait_for(manager.connect_all(), timeout=timeout_seconds)
        status = manager.list_statuses()[0]
        elapsed_ms = int((time.monotonic() - started) * 1000)
        tools = [
            {
                "server": name,
                "name": tool.name,
                "description": tool.description or "",
                **_schema_arguments(tool.input_schema),
            }
            for tool in status.tools
        ]
        resources = [
            {
                "server": name,
                "name": resource.name,
                "uri": resource.uri,
                "description": resource.description or "",
            }
            for resource in status.resources
        ]
        if status.state == "connected":
            return {
                "state": "connected",
                "detail": status.detail,
                "elapsed_ms": elapsed_ms,
                "tools": tools,
                "resources": resources,
            }
        detail = _scrub_detail(status.detail or "connection failed", config)
        return {
            "state": "failed",
            "detail": detail,
            "elapsed_ms": elapsed_ms,
            "remedy": _failed_remedy(name, detail, timeout_seconds=timeout_seconds),
            "tools": tools,
            "resources": resources,
        }
    except asyncio.TimeoutError:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        detail = f"probe timed out after {timeout_seconds:g}s"
        return {
            "state": "failed",
            "detail": detail,
            "elapsed_ms": elapsed_ms,
            "remedy": _failed_remedy(name, detail, timeout_seconds=timeout_seconds),
            "tools": [],
            "resources": [],
        }
    except asyncio.CancelledError:
        raise
    except BaseException as exc:  # noqa: BLE001 - one bad server must not abort the inventory
        elapsed_ms = int((time.monotonic() - started) * 1000)
        detail = _scrub_detail(str(exc) or type(exc).__name__, config)
        return {
            "state": "failed",
            "detail": detail,
            "elapsed_ms": elapsed_ms,
            "remedy": _failed_remedy(name, detail, timeout_seconds=timeout_seconds),
            "tools": [],
            "resources": [],
        }
    finally:
        try:
            await asyncio.wait_for(manager.close(), timeout=CLOSE_TIMEOUT_SECONDS)
        except BaseException:  # noqa: BLE001 - cleanup is best-effort
            pass


async def probe_mcp_server(
    name: str, config: object, *, timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS
) -> dict[str, Any]:
    """Public async probe for one server (used by tests and embedders)."""
    return await _probe_one(name, config, timeout_seconds=_coerce_timeout(timeout_seconds))


async def probe_mcp_servers(
    configs: dict[str, object],
    *,
    timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS,
) -> dict[str, dict[str, Any]]:
    """Probe several servers concurrently, each bounded by ``timeout_seconds``."""
    if not configs:
        return {}
    budget = _coerce_timeout(timeout_seconds)
    results = await asyncio.gather(
        *(
            _probe_one(name, config, timeout_seconds=budget)
            for name, config in sorted(configs.items())
        ),
        return_exceptions=True,
    )
    probed: dict[str, dict[str, Any]] = {}
    for (name, config), result in zip(sorted(configs.items()), results):
        if isinstance(result, BaseException):
            if isinstance(result, asyncio.CancelledError):
                raise result
            detail = _scrub_detail(str(result) or type(result).__name__, config)
            probed[name] = {
                "state": "failed",
                "detail": detail,
                "elapsed_ms": None,
                "remedy": _failed_remedy(name, detail, timeout_seconds=budget),
                "tools": [],
                "resources": [],
            }
        else:
            probed[name] = result
    return probed


def _resolve_configs(
    project_root: str | Path,
    settings: Settings | None,
) -> tuple[dict[str, tuple[object, str]], list[dict[str, str]]]:
    """Load the runtime config set plus any loader problems (never raises)."""
    problems: list[dict[str, str]] = []
    try:
        resolved = settings or load_settings()
    except Exception as exc:  # noqa: BLE001 - a broken settings file is reportable
        resolved = Settings()
        problems.append(
            _problem(
                "settings",
                "settings",
                f"{type(exc).__name__}: {exc}",
                "Fix or move the settings file, then rerun; `ih doctor` reports the same failure.",
            )
        )
    try:
        from ..plugins.loader import load_plugins

        plugins = load_plugins(resolved, Path(project_root).expanduser().resolve())
    except Exception as exc:  # noqa: BLE001
        plugins = []
        problems.append(
            _problem(
                "plugins",
                "plugins",
                f"{type(exc).__name__}: {exc}",
                "Run `ih capabilities` to identify the broken plugin, then fix or disable it.",
            )
        )
    try:
        configs = load_mcp_server_configs_with_sources(resolved, plugins)
    except Exception as exc:  # noqa: BLE001
        configs = {}
        problems.append(
            _problem(
                "mcp",
                "config",
                f"{type(exc).__name__}: {exc}",
                "Check `mcp_servers` in settings.json and each plugin's mcp.json.",
            )
        )
    return configs, problems


def load_mcp_runtime_configs(
    project_root: str | Path, *, settings: Settings | None = None
) -> dict[str, object]:
    """Return the effective server configs, keyed by runtime name.

    Used by the one-shot ``ih mcp call`` / ``ih mcp read`` commands, which need
    the exact same merge (settings win, plugin servers namespaced) as a probe
    but do not need the provenance or problem list. Loader failures are not
    fatal here: an unknown name still produces
    :class:`UnknownMcpServerError` with the configured names.
    """
    root = Path(project_root).expanduser().resolve()
    configs, _problems = _resolve_configs(root, settings)
    return {name: config for name, (config, _source) in configs.items()}


def build_mcp_inventory(
    project_root: str | Path,
    *,
    settings: Settings | None = None,
    probe: bool = False,
    only: Iterable[str] | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Build the read-only MCP inventory, optionally probing live servers.

    ``only`` filters the reported servers *after* loading the full config set;
    an unknown name raises :class:`UnknownMcpServerError` (with close matches)
    so a typo in the CLI/console is corrected instead of silently showing an
    empty list. With ``probe=False`` no process is started and every valid
    server is reported as ``not_probed``.
    """
    root = Path(project_root).expanduser().resolve()
    configs, problems = _resolve_configs(root, settings)
    wanted = [name for name in (only or []) if str(name).strip()]
    if wanted:
        missing = [name for name in wanted if name not in configs]
        if missing:
            raise UnknownMcpServerError(missing[0], configs.keys())
        selected = {name: configs[name] for name in wanted}
    else:
        selected = configs

    probe_results: dict[str, dict[str, Any]] = {}
    if probe and selected:
        # Skip statically invalid servers: starting a command we already know
        # is missing only adds noise (and can hang a wrapper on some platforms).
        probeable = {
            name: config
            for name, (config, _source) in selected.items()
            if validate_mcp_server(name, config)["status"] == "ok"
        }
        if probeable:
            probe_results = _run(
                probe_mcp_servers(probeable, timeout_seconds=_coerce_timeout(timeout_seconds))
            )

    budget = _coerce_timeout(timeout_seconds)
    rows: list[dict[str, Any]] = []
    all_tools: list[dict[str, Any]] = []
    all_resources: list[dict[str, Any]] = []
    for name in sorted(selected):
        config, source = selected[name]
        static = validate_mcp_server(name, config)
        if static["status"] == "error":
            state = "invalid"
            detail = "; ".join(static["issues"])
            remedy = str(static["remedy"])
            elapsed_ms: int | None = None
            tools: list[dict[str, Any]] = []
            resources: list[dict[str, Any]] = []
            problems.append(
                _problem("mcp", name, detail, remedy)
            )
        elif name in probe_results:
            result = probe_results[name]
            state = str(result.get("state") or "failed")
            detail = str(result.get("detail") or "")
            remedy = str(result.get("remedy") or "")
            elapsed = result.get("elapsed_ms")
            elapsed_ms = elapsed if isinstance(elapsed, int) else None
            tools = list(result.get("tools") or [])
            resources = list(result.get("resources") or [])
        else:
            state = "not_probed"
            detail = ""
            remedy = f"Run `ih mcp status --server {name}` or click 探测 to start it once."
            elapsed_ms = None
            tools = []
            resources = []
        all_tools.extend(tools)
        all_resources.extend(resources)
        rows.append(
            {
                "name": name,
                "transport": static["transport"],
                "target": static["target"],
                "source": source,
                "source_label": "settings.json" if source == "settings" else source,
                "status": static["status"],
                "state": state,
                "detail": detail,
                "issues": list(static["issues"]),
                "remedy": remedy,
                "auth_configured": bool(
                    getattr(config, "headers", None)
                    or getattr(config, "env", None)
                    or (isinstance(config, dict) and (config.get("headers") or config.get("env")))
                ),
                "elapsed_ms": elapsed_ms,
                "tools": tools,
                "resources": resources,
                "tool_count": len(tools),
                "resource_count": len(resources),
            }
        )

    states = [str(row["state"]) for row in rows]
    summary = {
        "servers": len(rows),
        "connected": states.count("connected"),
        "failed": states.count("failed"),
        "invalid": states.count("invalid"),
        "not_probed": states.count("not_probed"),
        "tools": len(all_tools),
        "resources": len(all_resources),
        "problems": len(problems),
        "probed": len(probe_results),
        "timeout_seconds": int(budget) if budget.is_integer() else budget,
    }
    return {
        "project_root": str(root),
        "generated_at": datetime.datetime.now(UTC).isoformat(),
        "probe": bool(probe),
        "timeout_seconds": int(budget) if budget.is_integer() else budget,
        "summary": summary,
        "has_problems": bool(problems),
        "problems": problems,
        "servers": rows,
        "tools": all_tools,
        "resources": all_resources,
    }


def suggest_mcp_server_names(inventory: dict[str, Any], name: str) -> list[str]:
    """Return close server-name matches for a typo in the CLI/console."""
    names = [str(row.get("name") or "") for row in inventory.get("servers") or []]
    return difflib.get_close_matches(name, [item for item in names if item], n=3)


def render_mcp_tools(inventory: dict[str, Any]) -> str:
    """Render only the discovered tools (``ih mcp tools``)."""
    summary = inventory.get("summary") or {}
    lines = [
        f"MCP tools — {inventory.get('project_root', '')}",
        (
            f"servers: {summary.get('servers', 0)} · connected: {summary.get('connected', 0)} · "
            f"failed: {summary.get('failed', 0)} · tools: {summary.get('tools', 0)}"
        ),
    ]
    rows = inventory.get("servers") or []
    for row in rows:
        tools = row.get("tools") or []
        if not tools:
            continue
        lines.append("")
        lines.append(f"{row.get('name')}:")
        for tool in tools:
            required = ", ".join(tool.get("required") or [])
            hint = f" (required: {required})" if required else ""
            lines.append(f"  - {tool.get('name')}{hint} — {tool.get('description', '')}")
    if not summary.get("tools"):
        lines.append("")
        if not summary.get("servers"):
            lines.append(
                "No MCP servers configured. Add one under `mcp_servers` in settings.json."
            )
        else:
            lines.append(
                "No tools discovered. Run `ih mcp status` to see why each server did not "
                "connect, or raise `--timeout-ms` for a slow cold start."
            )
    return "\n".join(lines)


def _state_label(row: dict[str, Any]) -> str:
    state = str(row.get("state") or "")
    if state == "connected":
        return "connected"
    if state == "failed":
        return "failed"
    if state == "invalid":
        return "invalid config"
    if state == "not_probed":
        return "not probed"
    return state or "unknown"


def render_mcp_inventory(inventory: dict[str, Any], *, show_tools: bool = True) -> str:
    """Render the inventory for a terminal (copyable, no wide tables)."""
    summary = inventory.get("summary") or {}
    server_count = int(summary.get("servers") or 0)
    elapsed = f" · probe budget: {inventory.get('timeout_seconds')}s" if inventory.get("probe") else ""
    lines = [
        f"MCP servers — {inventory.get('project_root', '')}{elapsed}",
        (
            f"servers: {server_count} · connected: {summary.get('connected', 0)} · "
            f"failed: {summary.get('failed', 0)} · invalid: {summary.get('invalid', 0)} · "
            f"not probed: {summary.get('not_probed', 0)} · tools: {summary.get('tools', 0)} · "
            f"resources: {summary.get('resources', 0)}"
        ),
    ]
    problems = inventory.get("problems") or []
    if problems:
        lines.append("")
        lines.append(f"Problems ({len(problems)}):")
        for problem in problems:
            lines.append(
                f"  [{problem.get('kind', '?')}] {problem.get('name', '')}: {problem.get('detail', '')}"
            )
            remedy = str(problem.get("remedy") or "").strip()
            if remedy:
                lines.append(f"    remedy: {remedy}")

    if not server_count:
        lines.append("")
        lines.append(
            "No MCP servers configured. Add one under `mcp_servers` in settings.json, "
            "for example:"
        )
        lines.append(
            '  {"mcp_servers": {"fixture": {"type": "stdio", "command": "python3", '
            '"args": ["server.py"]}}}'
        )
        return "\n".join(lines)

    lines.append("")
    for row in inventory.get("servers") or []:
        timing = ""
        elapsed_ms = row.get("elapsed_ms")
        if isinstance(elapsed_ms, int):
            timing = f" ({elapsed_ms} ms)"
        lines.append(
            f"- {row.get('name')} [{row.get('transport')}: {row.get('target')}] "
            f"{_state_label(row)}{timing}"
            f" · tools: {row.get('tool_count', 0)} · resources: {row.get('resource_count', 0)}"
            f" · source: {row.get('source_label') or row.get('source') or 'unknown'}"
            + (" · auth configured" if row.get("auth_configured") else "")
        )
        if row.get("detail"):
            lines.append(f"  detail: {row.get('detail')}")
        for issue in row.get("issues") or []:
            lines.append(f"  issue: {issue}")
        if row.get("remedy"):
            lines.append(f"  remedy: {row.get('remedy')}")
        if show_tools and row.get("tools"):
            lines.append("  tools:")
            for tool in row.get("tools") or []:
                required = ", ".join(tool.get("required") or [])
                hint = f" (required: {required})" if required else ""
                lines.append(f"    - {tool.get('name')}{hint} — {tool.get('description', '')}")
        if show_tools and row.get("resources"):
            lines.append("  resources:")
            for resource in row.get("resources") or []:
                lines.append(
                    f"    - {resource.get('name') or resource.get('uri')} "
                    f"<{resource.get('uri')}> — {resource.get('description', '')}"
                )
    return "\n".join(lines)


async def _call_tool_once(
    name: str,
    config: object,
    tool: str,
    arguments: dict[str, Any],
    *,
    timeout_seconds: float,
) -> str:
    from .client import McpClientManager

    manager = McpClientManager({name: config})
    try:
        await asyncio.wait_for(manager.connect_all(), timeout=timeout_seconds)
        status = manager.list_statuses()[0]
        if status.state != "connected":
            raise McpCallError(
                f"MCP server `{name}` is not connected: "
                f"{_scrub_detail(status.detail or 'connection failed', config)}"
            )
        call_timeout = min(max(timeout_seconds, 1.0), MAX_TIMEOUT_SECONDS)
        return await asyncio.wait_for(
            manager.call_tool(name, tool, arguments), timeout=call_timeout
        )
    except asyncio.TimeoutError as exc:
        raise McpCallError(
            f"MCP call `{name}/{tool}` timed out after {timeout_seconds:g}s"
        ) from exc
    finally:
        try:
            await asyncio.wait_for(manager.close(), timeout=CLOSE_TIMEOUT_SECONDS)
        except BaseException:  # noqa: BLE001
            pass


def call_mcp_tool(
    configs: dict[str, object],
    server: str,
    tool: str,
    arguments: dict[str, Any] | None = None,
    *,
    timeout_seconds: float | None = None,
) -> str:
    """Invoke one MCP tool once and return its text output.

    Raises :class:`UnknownMcpServerError` for an unconfigured server and
    :class:`McpCallError` for a connection/call failure; both carry actionable
    text so the CLI can print a remedy instead of a traceback.
    """
    if server not in configs:
        raise UnknownMcpServerError(server, configs.keys())
    if not isinstance(arguments, dict):
        raise McpCallError("arguments must be a JSON object")
    budget = _coerce_timeout(timeout_seconds)
    try:
        return cast(
            str,
            _run(
                _call_tool_once(
                    server, configs[server], tool, arguments, timeout_seconds=budget
                )
            ),
        )
    except McpCallError:
        raise
    except Exception as exc:  # noqa: BLE001 - normalize library errors
        raise McpCallError(f"MCP call `{server}/{tool}` failed: {exc}") from exc


async def _read_resource_once(
    name: str,
    config: object,
    uri: str,
    *,
    timeout_seconds: float,
) -> str:
    from .client import McpClientManager

    manager = McpClientManager({name: config})
    try:
        await asyncio.wait_for(manager.connect_all(), timeout=timeout_seconds)
        status = manager.list_statuses()[0]
        if status.state != "connected":
            raise McpCallError(
                f"MCP server `{name}` is not connected: "
                f"{_scrub_detail(status.detail or 'connection failed', config)}"
            )
        read_timeout = min(max(timeout_seconds, 1.0), MAX_TIMEOUT_SECONDS)
        return await asyncio.wait_for(
            manager.read_resource(name, uri), timeout=read_timeout
        )
    except asyncio.TimeoutError as exc:
        raise McpCallError(
            f"MCP resource `{name}` <{uri}> timed out after {timeout_seconds:g}s"
        ) from exc
    finally:
        try:
            await asyncio.wait_for(manager.close(), timeout=CLOSE_TIMEOUT_SECONDS)
        except BaseException:  # noqa: BLE001
            pass


def read_mcp_resource(
    configs: dict[str, object],
    server: str,
    uri: str,
    *,
    timeout_seconds: float | None = None,
) -> str:
    """Read one MCP resource once and return its text."""
    if server not in configs:
        raise UnknownMcpServerError(server, configs.keys())
    budget = _coerce_timeout(timeout_seconds)
    try:
        return cast(
            str,
            _run(
                _read_resource_once(server, configs[server], uri, timeout_seconds=budget)
            ),
        )
    except McpCallError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise McpCallError(f"MCP resource `{server}` <{uri}> failed: {exc}") from exc


__all__ = [
    "CLOSE_TIMEOUT_SECONDS",
    "DEFAULT_PROBE_TIMEOUT_SECONDS",
    "MAX_TIMEOUT_SECONDS",
    "McpCallError",
    "UnknownMcpServerError",
    "build_mcp_inventory",
    "call_mcp_tool",
    "load_mcp_runtime_configs",
    "mcp_transport_preview",
    "probe_mcp_server",
    "probe_mcp_servers",
    "read_mcp_resource",
    "render_mcp_inventory",
    "render_mcp_tools",
    "suggest_mcp_server_names",
    "validate_mcp_server",
]
