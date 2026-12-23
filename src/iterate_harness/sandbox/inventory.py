"""Sandbox workbench: backend availability, policy and path-boundary checks.

Sandboxing is configured under ``settings.sandbox`` but was effectively
invisible: ``ih doctor`` only probed Docker and reported an enabled ``srt``
sandbox as "not enabled", domain policy silently did nothing on the Docker
backend, and there was no way to ask whether a path would be inside the
boundary short of triggering a tool failure.

:func:`build_sandbox_inventory` is **read-only** (it never creates the config
directory, quarantines or writes anything) and returns the single model shared
by ``ih sandbox``, ``GET /api/v1/sandbox`` and the WebUI page. It:

* probes ``srt`` and Docker separately, with honest ``unknown`` when Docker
  probing is disabled and explicit reasons/remedies when unavailable;
* exposes the effective network/filesystem policy and redacts Docker env
  **values** (only keys are emitted);
* reports configuration problems that used to fail silently (invalid backend,
  Docker ignoring domain rules, allow/deny overlaps, malformed Docker limits)
  with a copyable remedy;
* :func:`evaluate_sandbox_path` simulates the path boundary for read/write
  modes using the same relative-path semantics as the runtime.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from iterate_harness.config.paths import resolve_config_file_path
from iterate_harness.config.settings import SandboxSettings, Settings
from iterate_harness.platforms import get_platform, get_platform_capabilities
from iterate_harness.sandbox.session import get_docker_sandbox, is_docker_sandbox_active

UTC = datetime.timezone.utc

BACKENDS = ("srt", "docker")
KNOWN_PLATFORMS = frozenset({"macos", "linux", "wsl", "windows", "unknown"})
SRT_INSTALL_HINT = "npm install -g @anthropic-ai/sandbox-runtime"
DOCKER_INSTALL_HINT = "https://docs.docker.com/get-docker/"

_MEMORY_LIMIT_RE = re.compile(r"^\d+(?:\.\d+)?[bkmgBKMG]?$")
_ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}

SandboxMode = Literal["read", "write"]


def _problem(
    section: str,
    kind: str,
    target: str,
    detail: str,
    remedy: str,
    *,
    severity: str = "warning",
) -> dict[str, str]:
    return {
        "section": section,
        "kind": kind,
        "target": target,
        "severity": severity,
        "detail": detail,
        "remedy": remedy,
    }


def _apply_env_overrides(sandbox: SandboxSettings) -> tuple[SandboxSettings, list[str]]:
    """Apply the ``ITERATE_SANDBOX_*`` overrides the loader honours.

    The workbench reads the settings file itself (so a read never creates or
    quarantines files), which means it must repeat the four sandbox overrides
    from :func:`iterate_harness.config.settings._apply_env_overrides`. Only
    the variable names are reported back — values are never echoed.
    """
    updates: dict[str, Any] = {}
    names: list[str] = []

    raw_enabled = os.environ.get("ITERATE_SANDBOX_ENABLED")
    if raw_enabled is not None:
        updates["enabled"] = raw_enabled.strip().lower() in {"1", "true", "yes", "on"}
        names.append("ITERATE_SANDBOX_ENABLED")
    raw_fail = os.environ.get("ITERATE_SANDBOX_FAIL_IF_UNAVAILABLE")
    if raw_fail is not None:
        updates["fail_if_unavailable"] = raw_fail.strip().lower() in {"1", "true", "yes", "on"}
        names.append("ITERATE_SANDBOX_FAIL_IF_UNAVAILABLE")
    raw_backend = os.environ.get("ITERATE_SANDBOX_BACKEND")
    if raw_backend is not None:
        updates["backend"] = raw_backend
        names.append("ITERATE_SANDBOX_BACKEND")
    raw_image = os.environ.get("ITERATE_SANDBOX_DOCKER_IMAGE")
    if raw_image is not None:
        updates["docker"] = sandbox.docker.model_copy(update={"image": raw_image})
        names.append("ITERATE_SANDBOX_DOCKER_IMAGE")

    if not updates:
        return sandbox, names
    return sandbox.model_copy(update=updates), names


def _load_sandbox_settings(
    settings: Settings | None,
) -> tuple[Settings, list[dict[str, str]], list[str], bool]:
    """Return effective settings plus snapshot problems and env override names.

    An explicit ``settings`` argument is used verbatim (no file read, no env
    overrides) so tests and callers can inspect an exact configuration. When
    omitted, only ``settings.json``'s ``sandbox`` section is parsed so this
    inspector stays read-only even if other sections are broken or missing.
    """
    path = resolve_config_file_path()
    exists = path.exists() or path.is_symlink()
    if settings is not None:
        return settings, [], [], exists

    problems: list[dict[str, str]] = []
    sandbox = SandboxSettings()
    if exists:
        if not path.is_file():
            problems.append(
                _problem(
                    "settings",
                    "settings_file",
                    str(path),
                    f"沙箱设置路径不是普通文件：{path}",
                    f"先把 {path} 移走（例如 `mv {path} {path}.bak`），"
                    "再运行 `ih setup` 重建配置。",
                    severity="error",
                )
            )
        else:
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
                        "当前展示的是默认沙箱设置。",
                        severity="error",
                    )
                )
            else:
                if not isinstance(raw, dict):
                    problems.append(
                        _problem(
                            "settings",
                            "settings_json",
                            str(path),
                            "设置文件必须是 JSON 对象。",
                            f"修复 {path} 为 JSON 对象，或运行 `ih setup` 重建。",
                            severity="error",
                        )
                    )
                else:
                    section = raw.get("sandbox", {})
                    if not isinstance(section, dict):
                        problems.append(
                            _problem(
                                "settings",
                                "settings_sandbox_invalid",
                                "sandbox",
                                "settings.sandbox 必须是 JSON 对象。",
                                f"修复 {path} 中 sandbox 字段为对象，或删除该字段使用默认值。",
                                severity="error",
                            )
                        )
                    else:
                        try:
                            sandbox = SandboxSettings.model_validate(section)
                        except ValidationError as exc:
                            # Do not echo ``input_value``: docker.extra_env may
                            # hold credentials. Field locations + messages are
                            # enough to locate the fix.
                            parts = []
                            for error in exc.errors()[:5]:
                                loc = ".".join(str(part) for part in error.get("loc", ()))
                                parts.append(f"{loc or 'sandbox'}: {error.get('msg', 'invalid')}")
                            problems.append(
                                _problem(
                                    "settings",
                                    "settings_sandbox_invalid",
                                    "sandbox",
                                    "settings.sandbox 校验失败：" + "; ".join(parts),
                                    f"按上述字段修复 {path} 的 sandbox 段，"
                                    "或运行 `ih sandbox validate` 逐项确认。",
                                    severity="error",
                                )
                            )

    sandbox, env_names = _apply_env_overrides(sandbox)
    return Settings(sandbox=sandbox), problems, env_names, exists


@dataclass(frozen=True)
class _BackendProbe:
    name: str
    label: str
    supported: bool
    available: bool | None
    probed: bool
    reason: str
    command: str | None
    remedy: str
    install_hint: str = ""


def backend_label(name: str) -> str:
    """Human label for a backend name (unknown values are shown verbatim)."""
    if name == "srt":
        return "sandbox-runtime (srt)"
    if name == "docker":
        return "Docker"
    return name


def _probe_srt(
    sandbox: SandboxSettings,
    platform_name: str,
    capabilities: Any,
) -> _BackendProbe:
    label = backend_label("srt")
    supported = bool(capabilities.supports_sandbox_runtime)
    if not supported:
        if platform_name == "windows":
            reason = (
                "sandbox runtime is not supported on native Windows; "
                "use WSL for sandboxed execution"
            )
            remedy = "在 WSL 中运行并启用 srt，或改用 `settings.sandbox.backend=\"docker\"`。"
        else:
            reason = f"sandbox runtime is not supported on platform {platform_name}"
            remedy = "srt 不支持当前平台；改用 Docker 后端或不启用沙箱。"
        return _BackendProbe(
            "srt", label, False, False, True, reason, None, remedy, SRT_INSTALL_HINT
        )

    enabled_platforms = {
        name.strip().lower() for name in sandbox.enabled_platforms if name.strip()
    }
    if enabled_platforms and platform_name not in enabled_platforms:
        return _BackendProbe(
            "srt",
            label,
            True,
            False,
            True,
            f"sandbox is disabled for platform {platform_name} by configuration",
            None,
            "从 settings.sandbox.enabled_platforms 移除 "
            f"`{platform_name}`，或只在已列出的平台启用 srt。",
            SRT_INSTALL_HINT,
        )

    srt = shutil.which("srt")
    if not srt:
        return _BackendProbe(
            "srt",
            label,
            True,
            False,
            True,
            "sandbox runtime CLI not found; install it with "
            "`npm install -g @anthropic-ai/sandbox-runtime`",
            None,
            "运行 `npm install -g @anthropic-ai/sandbox-runtime` 安装 srt 后重试。",
            SRT_INSTALL_HINT,
        )

    if platform_name in {"linux", "wsl"} and shutil.which("bwrap") is None:
        return _BackendProbe(
            "srt",
            label,
            True,
            False,
            True,
            "bubblewrap (`bwrap`) is required for sandbox runtime on Linux/WSL",
            srt,
            "安装 bubblewrap（提供 `bwrap`，例如 `apt install bubblewrap` 或 "
            "`brew install bubblewrap`）后重试。",
            SRT_INSTALL_HINT,
        )

    if platform_name == "macos" and shutil.which("sandbox-exec") is None:
        return _BackendProbe(
            "srt",
            label,
            True,
            False,
            True,
            "`sandbox-exec` is required for sandbox runtime on macOS",
            srt,
            "确认系统自带 `/usr/bin/sandbox-exec` 存在且可执行（精简系统可能缺少）。",
            SRT_INSTALL_HINT,
        )

    return _BackendProbe("srt", label, True, True, True, "可用", srt, "", "")


def _probe_docker(
    platform_name: str,
    capabilities: Any,
    *,
    probe: bool,
) -> _BackendProbe:
    label = backend_label("docker")
    supported = bool(capabilities.supports_docker_sandbox)
    if not supported:
        return _BackendProbe(
            "docker",
            label,
            False,
            False,
            True,
            f"Docker sandbox is not supported on platform {platform_name}",
            None,
            "Docker 后端不支持当前平台；改用受支持的平台或关闭沙箱。",
            DOCKER_INSTALL_HINT,
        )

    docker = shutil.which("docker")
    if not docker:
        return _BackendProbe(
            "docker",
            label,
            True,
            False,
            True,
            "Docker CLI not found; install Docker Desktop or Docker Engine",
            None,
            "安装 Docker Desktop/Engine 并确保 `docker` 在 PATH 中。",
            DOCKER_INSTALL_HINT,
        )

    if not probe:
        return _BackendProbe(
            "docker",
            label,
            True,
            None,
            False,
            "已跳过 Docker 守护进程探测（--no-probe / probe=false）",
            docker,
            "重新运行并启用探测（`ih sandbox validate`）或执行 `docker info` 确认守护进程状态。",
            DOCKER_INSTALL_HINT,
        )

    try:
        subprocess.run(
            [docker, "info"],
            capture_output=True,
            timeout=5,
            check=True,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return _BackendProbe(
            "docker",
            label,
            True,
            False,
            True,
            "Docker daemon is not running",
            docker,
            "启动 Docker Desktop 或 Docker daemon（例如 `sudo systemctl start docker`）后重试。",
            DOCKER_INSTALL_HINT,
        )

    return _BackendProbe("docker", label, True, True, True, "可用", docker, "", "")


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            ordered.append(value)
    return ordered


def build_sandbox_inventory(
    settings: Settings | None = None,
    project_root: Path | str | None = None,
    *,
    probe: bool = True,
) -> dict[str, Any]:
    """Build the read-only sandbox workbench model.

    ``probe=False`` never runs ``docker info``; the Docker row records
    ``available=None`` / ``probed=False`` and an enabled Docker backend is
    reported as ``unknown`` instead of pretending to be healthy.
    """
    root = Path(project_root).expanduser() if project_root else Path.cwd()
    root = root.resolve()
    resolved, problems, env_names, settings_exists = _load_sandbox_settings(settings)
    sandbox = resolved.sandbox

    platform = get_platform()
    platform_name = str(platform)
    capabilities = get_platform_capabilities(platform)
    srt_probe = _probe_srt(sandbox, platform_name, capabilities)
    docker_probe = _probe_docker(platform_name, capabilities, probe=probe)
    probes = {"srt": srt_probe, "docker": docker_probe}

    backend_raw = sandbox.backend
    backend_valid = backend_raw in BACKENDS
    selected_probe = probes.get(backend_raw)

    if not sandbox.enabled:
        state = "disabled"
        headline = "未启用"
    elif not backend_valid or selected_probe is None:
        state = "unavailable"
        headline = f"未知后端 {backend_raw}"
    elif selected_probe.available is False:
        state = "unavailable"
        headline = f"{selected_probe.label} 不可用"
    elif selected_probe.available is None:
        state = "unknown"
        headline = f"{selected_probe.label} 状态未知（未探测）"
    else:
        state = "active"
        headline = f"{selected_probe.label} 可用"

    backends: list[dict[str, Any]] = []
    for name in BACKENDS:
        item = probes[name]
        backends.append(
            {
                "name": item.name,
                "label": item.label,
                "selected": backend_valid and backend_raw == name,
                "supported": item.supported,
                "available": item.available,
                "probed": item.probed,
                "reason": item.reason,
                "command": item.command,
                "remedy": item.remedy,
                "install_hint": item.install_hint,
            }
        )

    # ---- configuration diagnostics (errors before warnings) ----
    if backend_valid:
        if sandbox.enabled and selected_probe is not None:
            if selected_probe.available is False:
                severity = "error" if sandbox.fail_if_unavailable else "warning"
                tail = (
                    "当前 fail_if_unavailable=true，运行将在启动前直接失败。"
                    if sandbox.fail_if_unavailable
                    else "当前 fail_if_unavailable=false，运行会退化到本机执行（无隔离）。"
                )
                problems.append(
                    _problem(
                        "backend",
                        "backend_unavailable",
                        backend_raw,
                        f"已启用 {selected_probe.label} 但不可用：{selected_probe.reason}",
                        f"{selected_probe.remedy} {tail}",
                        severity=severity,
                    )
                )
            elif selected_probe.available is None:
                problems.append(
                    _problem(
                        "backend",
                        "backend_probe_skipped",
                        backend_raw,
                        f"已启用 {selected_probe.label}，但守卫进程状态未被探测，"
                        "无法确认沙箱是否会真正生效。",
                        "运行 `ih sandbox validate`（默认探测）或 `docker info` 确认守护进程状态。",
                        severity="warning",
                    )
                )
    else:
        problems.append(
            _problem(
                "backend",
                "invalid_backend",
                backend_raw,
                f"未知沙箱后端 {backend_raw!r}；运行时只识别小写 `srt` 与 `docker`"
                "（其他值不会被当作 Docker，且不会启用预期后端）。",
                f"将 settings.sandbox.backend 设为 `srt` 或 `docker`"
                f"（当前值：{backend_raw!r}）。",
                severity="error",
            )
        )
        if sandbox.enabled:
            problems.append(
                _problem(
                    "backend",
                    "backend_unavailable",
                    backend_raw,
                    f"已启用沙箱，但后端 {backend_raw!r} 无效，无法启动沙箱。",
                    "将 settings.sandbox.backend 修正为 `srt` 或 `docker` 后重试。",
                    severity="error" if sandbox.fail_if_unavailable else "warning",
                )
            )

    network = sandbox.network
    has_domain_rules = bool(network.allowed_domains or network.denied_domains)
    docker_ignores_domains = backend_raw == "docker" and has_domain_rules
    if docker_ignores_domains:
        rule_count = len(network.allowed_domains) + len(network.denied_domains)
        problems.append(
            _problem(
                "network",
                "docker_domains_not_enforced",
                "docker",
                f"Docker 沙箱始终以 `--network none` 运行，"
                f"{rule_count} 条 allowed_domains/denied_domains 规则不会生效。",
                "如需按域名放行/拦截，改用 `srt` 后端；或清空 "
                "settings.sandbox.network.allowed_domains 与 denied_domains "
                "以消除配置误导（Docker 仍保持完全断网）。",
                severity="warning",
            )
        )

    filesystem = sandbox.filesystem
    for allow_name, deny_name, label in (
        ("allow_read", "deny_read", "读取"),
        ("allow_write", "deny_write", "写入"),
    ):
        allow_values = getattr(filesystem, allow_name)
        deny_values = set(getattr(filesystem, deny_name))
        for entry in _dedupe(allow_values):
            if entry in deny_values:
                problems.append(
                    _problem(
                        "filesystem",
                        "filesystem_rule_overlap",
                        entry,
                        f"`{entry}` 同时出现在 {allow_name} 与 {deny_name} 中；"
                        f"{label}拒绝规则优先，该路径实际会被阻止。",
                        f"从 {deny_name} 移除 `{entry}` 以放行，或从 {allow_name} 移除"
                        f"以明确拒绝（避免规则互相矛盾）。",
                        severity="warning",
                    )
                )

    for entry in sandbox.enabled_platforms:
        normalized = str(entry).strip().lower()
        if normalized not in KNOWN_PLATFORMS:
            problems.append(
                _problem(
                    "platform",
                    "enabled_platforms_unknown",
                    str(entry),
                    f"enabled_platforms 含未知平台 {entry!r}；有效值为 "
                    + "、".join(sorted(KNOWN_PLATFORMS))
                    + "。",
                    f"从 settings.sandbox.enabled_platforms 移除 `{entry}`，"
                    "或改为受支持的平台名。",
                    severity="warning",
                )
            )

    docker_cfg = sandbox.docker
    if not math.isfinite(docker_cfg.cpu_limit) or docker_cfg.cpu_limit < 0:
        problems.append(
            _problem(
                "docker",
                "docker_cpu_limit_invalid",
                "cpu_limit",
                f"docker.cpu_limit={docker_cfg.cpu_limit!r} 非法（必须为 0 或正数）；"
                "运行时只会忽略该限制。",
                "将 settings.sandbox.docker.cpu_limit 设为 0（不限制）或正数，例如 2。",
                severity="warning",
            )
        )
    memory_limit = docker_cfg.memory_limit.strip()
    if memory_limit and not _MEMORY_LIMIT_RE.match(memory_limit):
        problems.append(
            _problem(
                "docker",
                "docker_memory_limit_invalid",
                docker_cfg.memory_limit,
                f"docker.memory_limit={docker_cfg.memory_limit!r} 格式无效；"
                "`docker run --memory` 会拒绝启动。",
                "使用 Docker 内存格式，例如 `512m`、`2g` 或字节数；留空表示不限制。",
                severity="warning",
            )
        )
    for mount in docker_cfg.extra_mounts:
        if not mount.strip() or ":" not in mount:
            problems.append(
                _problem(
                    "docker",
                    "docker_mount_invalid",
                    mount,
                    f"docker.extra_mounts 条目 {mount!r} 不是 host:container 形式；"
                    "`docker run -v` 会失败。",
                    "改为 `host_path:container_path[:ro]`，例如 `/data:/data:ro`。",
                    severity="warning",
                )
            )
    for key in docker_cfg.extra_env:
        if not _ENV_KEY_RE.match(key):
            problems.append(
                _problem(
                    "docker",
                    "docker_env_key_invalid",
                    key,
                    f"docker.extra_env 含无效环境变量名 {key!r}（值已隐藏）；"
                    "容器启动会失败。",
                    "环境变量名只能包含字母、数字和下划线且不能以数字开头；"
                    "修正或删除该条目。",
                    severity="warning",
                )
            )

    problems.sort(
        key=lambda item: (
            _SEVERITY_ORDER.get(item.get("severity", "warning"), 1),
            item.get("section", ""),
            item.get("kind", ""),
            item.get("target", ""),
        )
    )

    error_count = sum(1 for item in problems if item.get("severity") == "error")
    warning_count = sum(1 for item in problems if item.get("severity") == "warning")
    active_available = (
        selected_probe.available if backend_valid and selected_probe is not None else None
    )
    available_backends = [row["name"] for row in backends if row["available"] is True]
    session = get_docker_sandbox()
    container_name = session.container_name if session is not None else None

    summary: dict[str, Any] = {
        "state": state,
        "severity": "error" if error_count else ("warning" if warning_count else "ok"),
        "backend": backend_raw,
        "backend_valid": backend_valid,
        "enabled": sandbox.enabled,
        "fail_if_unavailable": sandbox.fail_if_unavailable,
        "probe": probe,
        "problem_count": len(problems),
        "error_count": error_count,
        "warning_count": warning_count,
        "available_backends": available_backends,
        "active_available": active_available,
    }

    return {
        "project_root": str(root),
        "generated_at": datetime.datetime.now(UTC).isoformat(),
        "settings_path": str(resolve_config_file_path()),
        "settings_exists": settings_exists,
        "probe": probe,
        "platform": {
            "name": platform_name,
            "supports_sandbox_runtime": bool(capabilities.supports_sandbox_runtime),
            "supports_docker_sandbox": bool(capabilities.supports_docker_sandbox),
        },
        "active": {
            "enabled": sandbox.enabled,
            "backend": backend_raw,
            "backend_valid": backend_valid,
            "state": state,
            "headline": headline,
            "fail_if_unavailable": sandbox.fail_if_unavailable,
            "enabled_platforms": list(sandbox.enabled_platforms),
            "env_overrides": env_names,
        },
        "backends": backends,
        "network": {
            "allowed_domains": list(network.allowed_domains),
            "denied_domains": list(network.denied_domains),
            "enforced_by": (
                "docker-network-none" if backend_raw == "docker" else backend_raw
            ),
            "docker_ignores_domains": docker_ignores_domains,
        },
        "filesystem": {
            "project_root": str(root),
            "allow_read": list(filesystem.allow_read),
            "deny_read": list(filesystem.deny_read),
            "allow_write": list(filesystem.allow_write),
            "deny_write": list(filesystem.deny_write),
        },
        "docker": {
            "image": docker_cfg.image,
            "auto_build_image": docker_cfg.auto_build_image,
            "cpu_limit": docker_cfg.cpu_limit,
            "memory_limit": docker_cfg.memory_limit,
            "extra_mounts": list(docker_cfg.extra_mounts),
            "extra_env_keys": sorted(docker_cfg.extra_env),
            "extra_env_count": len(docker_cfg.extra_env),
            "extra_env_values_redacted": True,
            "session_active": is_docker_sandbox_active(),
            "container_name": container_name,
        },
        "problems": problems,
        "summary": summary,
    }


def _resolve_rule(rule: str, cwd: Path) -> Path:
    """Resolve a settings path pattern relative to *cwd* (not the process cwd)."""
    expanded = Path(rule.strip()).expanduser()
    base = expanded if expanded.is_absolute() else (cwd / expanded)
    return base.resolve()


def _matches(target: Path, rule: str, cwd: Path) -> bool:
    try:
        target.relative_to(_resolve_rule(rule, cwd))
        return True
    except ValueError:
        return False


def evaluate_sandbox_path(
    path: str | Path,
    cwd: Path | str,
    settings: Settings | None = None,
    *,
    mode: SandboxMode = "read",
) -> dict[str, Any]:
    """Simulate whether *path* is inside the sandbox boundary for *mode*.

    Relative paths and relative rule entries are resolved against *cwd* (the
    project root), not the process working directory. Explicit deny rules win
    over allows. Reads outside the project root require an ``allow_read``
    match; writes require an ``allow_write`` match (the default ``["."]``
    covers the project root), so clearing ``allow_write`` fails closed.
    """
    if mode not in {"read", "write"}:
        raise ValueError(f"mode must be 'read' or 'write', got {mode!r}")
    raw = str(path).strip()
    if not raw:
        raise ValueError("path must not be empty")

    resolved_settings, _problems, _env_names, _exists = _load_sandbox_settings(settings)
    sandbox = resolved_settings.sandbox
    cwd_resolved = Path(cwd).expanduser().resolve()
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = cwd_resolved / candidate
    target = candidate.resolve()

    fs = sandbox.filesystem
    deny_rules = fs.deny_read if mode == "read" else fs.deny_write
    allow_rules = fs.allow_read if mode == "read" else fs.allow_write
    deny_source = "deny_read" if mode == "read" else "deny_write"
    allow_source = "allow_read" if mode == "read" else "allow_write"

    rule_type: str | None = None
    rule_source: str | None = None
    rule_pattern: str | None = None
    allowed = False
    reason = ""

    for rule in deny_rules:
        if rule.strip() and _matches(target, rule, cwd_resolved):
            rule_type, rule_source, rule_pattern = "deny", deny_source, rule
            reason = (
                f"路径 {target} 命中 {deny_source} 规则 {rule!r}，被拒绝"
                "（拒绝规则优先）。"
            )
            break

    if rule_type is None:
        for rule in allow_rules:
            if rule.strip() and _matches(target, rule, cwd_resolved):
                rule_type, rule_source, rule_pattern = "allow", allow_source, rule
                allowed = True
                reason = f"路径 {target} 命中 {allow_source} 规则 {rule!r}。"
                break

    if rule_type is None and mode == "read":
        try:
            target.relative_to(cwd_resolved)
        except ValueError:
            allowed = False
            reason = (
                f"path {target} is outside the sandbox boundary ({cwd_resolved})，"
                "且未命中 allow_read 规则。"
            )
        else:
            rule_type, rule_source = "boundary", "project_root"
            allowed = True
            reason = f"路径 {target} 位于项目根目录 {cwd_resolved} 内。"

    if rule_type is None and mode == "write":
        allowed = False
        reason = (
            f"路径 {target} 不在 allow_write 允许范围内（项目根目录 {cwd_resolved}）；"
            "写入会被拒绝。"
        )

    backend_raw = sandbox.backend
    if backend_raw == "docker":
        note = (
            "Docker 后端只挂载项目根目录（及 extra_mounts）、网络始终禁用；"
            "此结果按路径规则推演，额外 allow_* 路径需在 docker.extra_mounts 中挂载才可见。"
        )
    else:
        note = ""

    return {
        "project_root": str(cwd_resolved),
        "path": raw,
        "resolved_path": str(target),
        "mode": mode,
        "allowed": allowed,
        "reason": reason,
        "rule_type": rule_type,
        "rule_source": rule_source,
        "rule_pattern": rule_pattern,
        "backend": backend_raw,
        "enforcement_note": note,
    }


def render_sandbox_inventory(inventory: dict[str, Any]) -> str:
    """Render the inventory as copyable terminal text."""
    active = inventory.get("active") or {}
    platform = inventory.get("platform") or {}
    summary = inventory.get("summary") or {}
    network = inventory.get("network") or {}
    filesystem = inventory.get("filesystem") or {}
    docker = inventory.get("docker") or {}

    lines = ["沙箱工作台（后端 / 网络 / 文件系统 / 路径边界）"]
    lines.append(f"项目根目录: {inventory.get('project_root', '')}")
    lines.append(f"设置文件: {inventory.get('settings_path', '')}")
    lines.append(f"平台: {platform.get('name', '')}")
    lines.append(
        f"沙箱状态: {active.get('state', '')} — {active.get('headline', '')}"
    )
    lines.append(
        f"启用: {'是' if active.get('enabled') else '否'} · "
        f"后端: {active.get('backend', '')}"
        f"（{'有效' if active.get('backend_valid') else '无效'}） · "
        f"不可用即失败: {'是' if active.get('fail_if_unavailable') else '否'}"
    )
    if active.get("env_overrides"):
        lines.append("环境变量覆盖: " + "、".join(active["env_overrides"]))
    if active.get("enabled_platforms"):
        lines.append("启用平台限制: " + "、".join(active["enabled_platforms"]))

    lines.append("")
    lines.append("后端可用性：")
    for row in inventory.get("backends") or []:
        marker = "*" if row.get("selected") else "-"
        if row.get("available") is True:
            status = "可用"
        elif row.get("available") is False:
            status = "不可用"
        else:
            status = "未探测"
        lines.append(f" {marker} {row.get('label')}（{row.get('name')}）: {status}")
        lines.append(f"    原因: {row.get('reason', '')}")
        if row.get("command"):
            lines.append(f"    命令: {row.get('command')}")
        if row.get("available") is not True and row.get("remedy"):
            lines.append(f"    修复: {row.get('remedy')}")

    lines.append("")
    lines.append("网络策略：")
    lines.append(
        "  允许域名: " + ("、".join(network.get("allowed_domains") or []) or "（无）")
    )
    lines.append(
        "  拒绝域名: " + ("、".join(network.get("denied_domains") or []) or "（无）")
    )
    lines.append(f"  生效方式: {network.get('enforced_by', '')}")
    if network.get("docker_ignores_domains"):
        lines.append("  注意: Docker 后端忽略域名规则（始终 --network none）")

    lines.append("")
    lines.append("文件系统策略：")
    for key, label in (
        ("allow_read", "允许读取"),
        ("deny_read", "拒绝读取"),
        ("allow_write", "允许写入"),
        ("deny_write", "拒绝写入"),
    ):
        values = filesystem.get(key) or []
        lines.append(f"  {label}: " + ("、".join(values) or "（无）"))

    lines.append("")
    lines.append("Docker 配置：")
    lines.append(f"  镜像: {docker.get('image', '')}")
    lines.append(
        f"  CPU 限制: {docker.get('cpu_limit')} · 内存限制: "
        f"{docker.get('memory_limit') or '（无）'}"
    )
    env_keys = docker.get("extra_env_keys") or []
    lines.append(
        "  额外环境变量: "
        + ("、".join(env_keys) + "（仅显示键名，值已隐藏）" if env_keys else "（无）")
    )
    lines.append(f"  活动会话: {'是' if docker.get('session_active') else '否'}")
    if docker.get("container_name"):
        lines.append(f"  容器: {docker.get('container_name')}")

    problems = inventory.get("problems") or []
    lines.append("")
    if problems:
        lines.append(f"需要处理的问题（{len(problems)}）：")
        for problem in problems:
            lines.append(
                f"- [{problem.get('severity', 'warning')}] "
                f"{problem.get('section', '?')}/{problem.get('kind', '?')}: "
                f"{problem.get('detail', '')}"
            )
            remedy = str(problem.get("remedy") or "")
            if remedy:
                lines.append(f"  修复: {remedy}")
    else:
        lines.append("没有发现问题。")
    lines.append(
        f"摘要: state={summary.get('state')} severity={summary.get('severity')} "
        f"problems={summary.get('problem_count', 0)} "
        f"available={','.join(summary.get('available_backends') or []) or 'none'}"
    )
    return "\n".join(lines)


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def sandbox_to_markdown(inventory: dict[str, Any]) -> str:
    """Render the inventory as a portable Markdown document."""
    active = inventory.get("active") or {}
    platform = inventory.get("platform") or {}
    network = inventory.get("network") or {}
    filesystem = inventory.get("filesystem") or {}
    docker = inventory.get("docker") or {}
    lines = [
        "# 沙箱 / Sandbox",
        "",
        f"- 项目根目录：`{inventory.get('project_root', '')}`",
        f"- 设置文件：`{inventory.get('settings_path', '')}`",
        f"- 平台：`{platform.get('name', '')}`",
        f"- 状态：`{active.get('state', '')}` — {active.get('headline', '')}",
        f"- 启用：{'是' if active.get('enabled') else '否'}",
        f"- 后端：`{active.get('backend', '')}`（"
        f"{'有效' if active.get('backend_valid') else '无效'}）",
        f"- 不可用即失败：{'是' if active.get('fail_if_unavailable') else '否'}",
    ]
    if active.get("env_overrides"):
        lines.append(
            "- 环境变量覆盖：`" + "`, `".join(active["env_overrides"]) + "`"
        )
    lines.extend(
        [
            "",
            "## 后端可用性",
            "",
            "| 后端 | 选中 | 可用 | 探测 | 原因 | 命令 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for row in inventory.get("backends") or []:
        available = row.get("available")
        available_text = "是" if available is True else ("否" if available is False else "未知")
        lines.append(
            f"| {_cell(row.get('label'))} (`{_cell(row.get('name'))}`) | "
            f"{'是' if row.get('selected') else ''} | {available_text} | "
            f"{'是' if row.get('probed') else '否'} | "
            f"{_cell(row.get('reason'))} | `{_cell(row.get('command') or '')}` |"
        )
    lines.extend(
        [
            "",
            "## 网络策略",
            "",
            f"- 允许域名：`{', '.join(network.get('allowed_domains') or []) or '（无）'}`",
            f"- 拒绝域名：`{', '.join(network.get('denied_domains') or []) or '（无）'}`",
            f"- 生效方式：`{network.get('enforced_by', '')}`",
        ]
    )
    if network.get("docker_ignores_domains"):
        lines.append("- 注意：Docker 后端忽略域名规则（始终 `--network none`）")
    lines.extend(
        [
            "",
            "## 文件系统策略",
            "",
            "| 规则 | 路径 |",
            "| --- | --- |",
        ]
    )
    for key in ("allow_read", "deny_read", "allow_write", "deny_write"):
        values = filesystem.get(key) or []
        rendered = "<br>".join(f"`{_cell(value)}`" for value in values) or "（无）"
        lines.append(f"| `{key}` | {rendered} |")
    lines.extend(
        [
            "",
            "## Docker 配置",
            "",
            f"- 镜像：`{docker.get('image', '')}`",
            f"- CPU 限制：`{docker.get('cpu_limit')}`",
            f"- 内存限制：`{docker.get('memory_limit') or '（无）'}`",
            "- 额外环境变量键："
            + (
                "`" + "`, `".join(docker.get("extra_env_keys") or []) + "`"
                "（值已隐藏）"
                if docker.get("extra_env_keys")
                else "（无）"
            ),
            f"- 活动会话：{'是' if docker.get('session_active') else '否'}",
        ]
    )
    problems = inventory.get("problems") or []
    lines.extend(["", "## 问题", ""])
    if problems:
        for problem in problems:
            lines.append(
                f"- **[{_cell(problem.get('severity', 'warning'))}] "
                f"{_cell(problem.get('section'))}/{_cell(problem.get('kind'))}**："
                f"{_cell(problem.get('detail'))}"
            )
            remedy = str(problem.get("remedy") or "")
            if remedy:
                lines.append(f"  - 修复：{_cell(remedy)}")
    else:
        lines.append("_没有发现问题。_")
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "BACKENDS",
    "KNOWN_PLATFORMS",
    "backend_label",
    "build_sandbox_inventory",
    "evaluate_sandbox_path",
    "render_sandbox_inventory",
    "sandbox_to_markdown",
]
