"""Environment self-check for iterate-harness (``ih doctor``).

The interactive REPL has had a ``/doctor`` slash command for a long time, but
only the person sitting at the terminal could run it: CI, scripts and the
WebUI console had no way to ask "is this machine ready to iterate?" and get an
actionable answer. This module is the shared engine for the top-level
``ih doctor`` command and the console's 自检 page: it runs a deterministic,
network-free set of checks, each returning a status plus a human remedy the
operator can actually execute, and never prints a credential.

Every check is defensive by construction — a broken environment must produce a
``fail`` check with a remedy, never an exception, because the whole point of
doctor is to be the one command that still works when everything else is
broken. Checks are ordered by importance (interpreter → auth → storage →
project surface), and ``run_doctor`` never performs network I/O: connectivity
problems belong to the provider call, not to a self-check that is meant to run
in an offline CI sandbox.
"""

from __future__ import annotations

import datetime
import platform as _platform
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

#: Statuses a single check can report. ``fail`` is a hard blocker (the
#: harness cannot do its job), ``warn`` is a degraded-but-runnable condition,
#: ``ok`` is green.
OK = "ok"
WARN = "warn"
FAIL = "fail"

_ORDER = {FAIL: 0, WARN: 1, OK: 2}

#: Minimum interpreter version the package declares in ``pyproject.toml``.
MIN_PYTHON = (3, 10)


@dataclass(frozen=True)
class DoctorCheck:
    """One self-check result.

    ``id`` is a stable machine key (used by ``--json`` consumers and the
    console); ``title`` is the human label; ``detail`` carries the measured
    value or the concrete error; ``remedy`` is an executable instruction
    (never empty on ``fail``/``warn``).
    """

    id: str
    title: str
    status: str
    detail: str = ""
    remedy: str = ""

    def to_dict(self) -> dict[str, str]:
        return asdict(self)

    @property
    def is_ok(self) -> bool:
        return self.status == OK


@dataclass
class DoctorReport:
    """The aggregate result of :func:`run_doctor`."""

    project_root: str
    generated_at: str
    checks: list[DoctorCheck] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when no check is a hard failure (warnings are advisory)."""
        return not self.has_failures

    @property
    def has_failures(self) -> bool:
        return any(check.status == FAIL for check in self.checks)

    @property
    def has_warnings(self) -> bool:
        return any(check.status == WARN for check in self.checks)

    @property
    def summary(self) -> dict[str, int]:
        counts = {OK: 0, WARN: 0, FAIL: 0}
        for check in self.checks:
            counts[check.status] = counts.get(check.status, 0) + 1
        return counts

    def to_dict(self) -> dict[str, object]:
        return {
            "project_root": self.project_root,
            "generated_at": self.generated_at,
            "ok": self.ok,
            "has_failures": self.has_failures,
            "has_warnings": self.has_warnings,
            "summary": self.summary,
            "checks": [check.to_dict() for check in self.checks],
        }


def _check(
    check_id: str,
    title: str,
    status: str,
    detail: str = "",
    remedy: str = "",
) -> DoctorCheck:
    return DoctorCheck(
        id=check_id,
        title=title,
        status=status,
        detail=detail,
        remedy=remedy,
    )


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def _python_check() -> DoctorCheck:
    """Interpreter version floor (``requires-python = ">=3.10"``)."""
    version = sys.version_info
    current = (version.major, version.minor)
    if current >= MIN_PYTHON:
        return _check(
            "python",
            "Python 解释器",
            OK,
            detail=(
                f"{_platform.python_implementation()} "
                f"{version.major}.{version.minor}.{version.micro} at {sys.executable}"
            ),
        )
    return _check(
        "python",
        "Python 解释器",
        FAIL,
        detail=f"当前 {current[0]}.{current[1]}（需要 >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}）",
        remedy="使用 Python 3.10+ 的解释器重装 iterate-harness（如 `uv sync --python 3.11`）",
    )


def _package_check() -> DoctorCheck:
    """The installed package imports and reports a version."""
    try:
        from iterate_harness import __version__ as installed

        return _check(
            "package",
            "iterate-harness 安装",
            OK,
            detail=f"版本 {installed}",
        )
    except Exception as exc:  # noqa: BLE001 - doctor must not crash
        return _check(
            "package",
            "iterate-harness 安装",
            FAIL,
            detail=str(exc),
            remedy="重新安装：`pip install -U iterate-harness`（或 `npm install -g iterate-harness`）",
        )


def _config_check() -> DoctorCheck:
    """User settings load without error (credentials never printed)."""
    try:
        from iterate_harness.config.settings import load_settings

        settings = load_settings()
        return _check(
            "config",
            "用户配置（settings.json）",
            OK,
            detail=f"活动配置已加载（模型 {settings.model}）",
        )
    except Exception as exc:  # noqa: BLE001
        return _check(
            "config",
            "用户配置（settings.json）",
            FAIL,
            detail=str(exc),
            remedy="运行 `ih setup` 重建配置，或修复 `~/.iterate-harness/settings.json`",
        )


def _auth_check() -> DoctorCheck:
    """The active provider profile has a credential configured.

    Never prints the credential itself; only the source (env / file) and the
    profile name are surfaced. A ``local`` endpoint needs no key, so it is
    always ready.
    """
    try:
        from iterate_harness.auth.manager import AuthManager
        from iterate_harness.config.settings import load_settings

        settings = load_settings()
        manager = AuthManager(settings)
        statuses = manager.get_profile_statuses()
        active = manager.get_active_profile()
        profile = statuses.get(active) or {}
        configured = bool(profile.get("configured"))
        label = str(profile.get("label") or active)
        auth_source = str(profile.get("auth_source") or "?")
        if configured:
            source = str(profile.get("auth_state") or "configured")
            return _check(
                "auth",
                "认证（活动 profile）",
                OK,
                detail=f"{label} · 来源 {source} · auth_source {auth_source}",
            )
        env_hint = _auth_env_hint(auth_source)
        return _check(
            "auth",
            "认证（活动 profile）",
            FAIL,
            detail=f"{label}（auth_source {auth_source}）未配置凭证",
            remedy=(
                f"运行 `ih auth login` 选择 {label}，"
                + (f"或设置环境变量 {env_hint}" if env_hint else "")
            ),
        )
    except Exception as exc:  # noqa: BLE001 - doctor must not crash
        return _check(
            "auth",
            "认证（活动 profile）",
            FAIL,
            detail=str(exc),
            remedy="运行 `ih auth login` 配置凭证",
        )


def _auth_env_hint(auth_source: str) -> str:
    """Map an auth source onto the env var it reads (for the remedy text)."""
    from iterate_harness.config.settings import auth_source_env_var

    return auth_source_env_var(auth_source)


def _storage_check() -> DoctorCheck:
    """The harness data directory is writable (probe, not just ``exists``)."""
    try:
        from iterate_harness.config.paths import get_data_dir

        data_dir = get_data_dir()
        _probe_writable(data_dir)
        return _check(
            "storage",
            "数据目录可写",
            OK,
            detail=str(data_dir),
        )
    except Exception as exc:  # noqa: BLE001
        return _check(
            "storage",
            "数据目录可写",
            FAIL,
            detail=str(exc),
            remedy="设置 `export ITERATE_DATA_DIR=/可写路径` 后重试",
        )


def _probe_writable(directory: Path) -> None:
    """Create+delete a probe file in *directory*, raising on failure."""
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=str(directory), delete=True):
        pass


def _project_check(project_root: Path) -> DoctorCheck:
    """The project root exists, is a directory, and (ideally) a git repo."""
    if not project_root.exists():
        return _check(
            "project",
            "项目根目录",
            FAIL,
            detail=f"不存在：{project_root}",
            remedy=f"`cd` 到真实项目目录，或 `mkdir -p {project_root}`",
        )
    if not project_root.is_dir():
        return _check(
            "project",
            "项目根目录",
            FAIL,
            detail=f"不是目录：{project_root}",
            remedy="选择一个目录作为项目根目录",
        )
    try:
        _probe_writable(project_root)
    except Exception as exc:  # noqa: BLE001
        return _check(
            "project",
            "项目根目录",
            WARN,
            detail=f"目录不可写（iterate 需要写入 .iterate）：{exc}",
            remedy="修正目录权限，或把项目移到可写路径",
        )
    from iterate_harness.iterate.git_scope import detect_repo_root

    repo_root = detect_repo_root(project_root)
    if repo_root is None:
        return _check(
            "project",
            "项目根目录",
            WARN,
            detail=f"{project_root} 不在 git 仓库内（worktree / hook / diff 依赖 git）",
            remedy="在项目内运行 `git init`（或克隆真实仓库）",
        )
    return _check(
        "project",
        "项目根目录",
        OK,
        detail=f"git 仓库根：{repo_root}",
    )


def _iterate_config_check(project_root: Path) -> DoctorCheck:
    """iterate.config.yaml presence + parseability."""
    from iterate_harness.iterate.config_loader import CONFIG_FILENAME, load_effective_config

    config_path = project_root / CONFIG_FILENAME
    if not config_path.is_file():
        return _check(
            "iterate_config",
            "iterate 项目配置",
            WARN,
            detail="未找到 iterate.config.yaml（将使用内置默认值，不配置受信校验命令）",
            remedy="运行 `ih iterate init` 生成项目配置",
        )
    try:
        effective = load_effective_config(project_root)
        return _check(
            "iterate_config",
            "iterate 项目配置",
            OK,
            detail=(
                f"{effective.source} · goal {effective.config.goal} · "
                f"dimensions {len(effective.config.dimensions)}"
            ),
        )
    except Exception as exc:  # noqa: BLE001
        return _check(
            "iterate_config",
            "iterate 项目配置",
            FAIL,
            detail=f"解析失败：{exc}",
            remedy="修复 iterate.config.yaml（或删除后运行 `ih iterate init`）",
        )


def _validation_check(project_root: Path) -> DoctorCheck:
    """Trusted validation commands configured (gate-keeping needs them)."""
    from iterate_harness.iterate.config_loader import CONFIG_FILENAME, flatten_commands, load_effective_config

    if not (project_root / CONFIG_FILENAME).is_file():
        return _check(
            "validation",
            "受信校验命令",
            WARN,
            detail="无 iterate.config.yaml（受信校验命令只能来自该文件）",
            remedy="运行 `ih iterate init` 并在 validation.commands 中登记命令",
        )
    try:
        effective = load_effective_config(project_root)
        commands = flatten_commands(effective.config.validation.commands)
    except Exception as exc:  # noqa: BLE001
        return _check(
            "validation",
            "受信校验命令",
            FAIL,
            detail=f"配置读取失败：{exc}",
            remedy="修复 iterate.config.yaml 的 validation.commands",
        )
    if not commands:
        return _check(
            "validation",
            "受信校验命令",
            WARN,
            detail="validation.commands 为空（iterate 循环无法在修复后自动校验）",
            remedy="在 iterate.config.yaml 的 validation.commands 中登记命令（如 lint / test）",
        )
    return _check(
        "validation",
        "受信校验命令",
        OK,
        detail=f"已登记 {len(commands)} 条：{', '.join(commands[:4])}{' …' if len(commands) > 4 else ''}",
    )


def _lease_check(project_root: Path) -> DoctorCheck:
    """A live foreign run lease on this project (advisory, not a blocker)."""
    try:
        from iterate_harness.iterate.run_lock import active_lease

        lease = active_lease(project_root)
    except Exception as exc:  # noqa: BLE001 - best-effort
        return _check(
            "lease",
            "运行锁",
            WARN,
            detail=f"锁探测失败：{exc}",
            remedy="手动检查 `.iterate/run.lock` 与 `ps` 确认无残留循环",
        )
    if lease is None:
        return _check("lease", "运行锁", OK, detail="无活动运行（未占用）")
    if lease.is_ours:
        return _check("lease", "运行锁", WARN, detail="当前进程持有运行锁（正常）")
    return _check(
        "lease",
        "运行锁",
        WARN,
        detail=f"检测到外部运行：{lease.describe()}（acquired {lease.acquired_at}）",
        remedy="等待其完成；如确认是残留进程，用 `ih iterate agents` 查看并停止",
    )


def _sandbox_check() -> DoctorCheck:
    """Sandbox configuration and active-backend availability.

    Uses the same read-only inventory as ``ih sandbox`` / the WebUI workbench
    so the two can never disagree. In particular this probes the backend that
    is actually selected (``srt`` by default, ``docker`` when configured)
    instead of always asking Docker and reporting an enabled ``srt`` sandbox
    as "not enabled".
    """
    try:
        from iterate_harness.sandbox.inventory import build_sandbox_inventory

        inventory = build_sandbox_inventory(probe=True)
    except Exception as exc:  # noqa: BLE001
        return _check(
            "sandbox",
            "沙箱",
            WARN,
            detail=f"探测失败：{exc}",
            remedy="运行 `ih sandbox validate` 查看具体问题；修复后重跑 `ih doctor`",
        )

    active = inventory.get("active") or {}
    problems = inventory.get("problems") or []
    settings_problems = [
        item
        for item in problems
        if item.get("kind")
        in {"settings_file", "settings_json", "settings_sandbox_invalid"}
    ]
    if settings_problems:
        first = settings_problems[0]
        return _check(
            "sandbox",
            "沙箱",
            WARN,
            detail=f"配置不可读：{first.get('detail', '')}",
            remedy="修复 settings.json 后再运行 `ih doctor`（详见 `ih sandbox validate`）",
        )
    if not active.get("enabled"):
        return _check("sandbox", "沙箱", OK, detail="未启用（settings.sandbox.enabled=false）")

    backend = str(active.get("backend") or "")
    label = (
        "sandbox-runtime (srt)"
        if backend == "srt"
        else ("Docker" if backend == "docker" else backend)
    )
    state = str(active.get("state") or "")
    if state == "active" and problems:
        first = problems[0]
        return _check(
            "sandbox",
            "沙箱",
            WARN,
            detail=(
                f"{label} 可用，但存在 {len(problems)} 个配置问题 — "
                f"{first.get('kind')}: {first.get('detail', '')}".strip()
            ),
            remedy=f"{first.get('remedy', '运行 `ih sandbox validate` 查看')} "
            "（完整列表：`ih sandbox validate`）",
        )
    if state == "active":
        detail = "Docker 可用" if backend == "docker" else f"{label} 可用"
        return _check("sandbox", "沙箱", OK, detail=detail)

    first = problems[0] if problems else {}
    has_error = any(item.get("severity") == "error" for item in problems)
    detail = str(first.get("detail") or active.get("headline") or f"{label} 不可用")
    remedy = str(
        first.get("remedy")
        or "运行 `ih sandbox validate` 查看原因；或关闭沙箱（ITERATE_SANDBOX_ENABLED=0）"
    )
    return _check(
        "sandbox",
        "沙箱",
        FAIL if has_error else WARN,
        detail=detail,
        remedy=remedy,
    )


def _hook_check(project_root: Path) -> DoctorCheck:
    """The git pre-commit hook that gate-keeps commits on findings."""
    from iterate_harness.iterate.git_scope import detect_repo_root
    from iterate_harness.iterate.git_hook import hook_status

    repo_root = detect_repo_root(project_root)
    if repo_root is None:
        return _check(
            "hook",
            "pre-commit 门禁",
            WARN,
            detail="不在 git 仓库内（无法安装 hook）",
            remedy="在项目内运行 `git init` 后 `ih iterate hook install`",
        )
    try:
        status = hook_status(repo_root)
    except Exception as exc:  # noqa: BLE001
        return _check(
            "hook",
            "pre-commit 门禁",
            WARN,
            detail=f"状态探测失败：{exc}",
            remedy="运行 `ih iterate hook install`",
        )
    if status.get("installed"):
        return _check(
            "hook",
            "pre-commit 门禁",
            OK,
            detail=f"已安装（{status.get('path', '')}）",
        )
    return _check(
        "hook",
        "pre-commit 门禁",
        WARN,
        detail="未安装（提交不会被 finding 门禁拦截）",
        remedy="运行 `ih iterate hook install`",
    )


def _permission_check(project_root: Path) -> DoctorCheck:
    """Permission policy integrity (design §17.3 P16).

    A rule that can never take effect (empty pattern, allow/deny collision,
    invalid regex, iterate boundaries disabled) is silently skipped by the
    engine at run time. Doctor surfaces it so the pre-flight check catches a
    degraded security posture, not just a missing credential.
    """
    try:
        from iterate_harness.permissions.inventory import build_permission_policy

        policy = build_permission_policy(project_root)
    except Exception as exc:  # noqa: BLE001 - doctor must never raise
        return _check(
            "permission_policy",
            "权限策略",
            WARN,
            detail=f"策略加载失败：{type(exc).__name__}: {exc}",
            remedy="运行 `ih permissions show --strict` 查看具体问题；修复配置后重跑 `ih doctor`",
        )
    problems = policy.get("problems") or []
    if not problems:
        return _check(
            "permission_policy",
            "权限策略",
            OK,
            detail=(
                f"模式 {policy.get('mode')} · {len(policy.get('path_rules') or [])} 条路径规则 · "
                f"{len(policy.get('sensitive_paths') or [])} 个敏感路径"
            ),
        )
    summary = "; ".join(f"{item.get('kind')}:{item.get('name')}" for item in problems[:3])
    if len(problems) > 3:
        summary += " …"
    return _check(
        "permission_policy",
        "权限策略",
        WARN,
        detail=f"{len(problems)} 条规则永远不会生效 — {summary}",
        remedy=f"{problems[0].get('remedy', '修复配置后重跑 `ih doctor`')} （完整列表：`ih permissions show --strict`）",
    )


def _defense_check(project_root: Path) -> DoctorCheck:
    """Defensive-kernel guard integrity (design §17.3 P17).

    The kernel rolls an edit back when an invariant fails, so a guard that is
    disabled, points at validation commands that no longer exist, or contains
    an entry that can never execute does not "warn later" -- it stops code-mode
    edits. Doctor resolves the effective guard with the kernel's own rule set
    and reports the same problems the console page shows.
    """
    try:
        from iterate_harness.defensive.inventory import build_defense_inventory

        inventory = build_defense_inventory(project_root)
    except Exception as exc:  # noqa: BLE001 - doctor must never raise
        return _check(
            "defense_guard",
            "防御守卫",
            WARN,
            detail=f"守卫清单加载失败：{type(exc).__name__}: {exc}",
            remedy="运行 `ih defense show --strict` 查看具体问题；修复配置后重跑 `ih doctor`",
        )
    policy = inventory.get("policy") or {}
    summary = inventory.get("summary") or {}
    problems = inventory.get("problems") or []
    if problems:
        first = problems[0]
        detail = (
            f"{len(problems)} 项问题会持续回滚编辑 — "
            f"{first.get('kind')}:{first.get('name')} {first.get('detail', '')}".strip()
        )
        return _check(
            "defense_guard",
            "防御守卫",
            WARN,
            detail=detail,
            remedy=f"{first.get('remedy', '修复配置后重跑 `ih doctor`')} （完整列表：`ih defense show --strict`）",
        )
    if not policy.get("enabled"):
        source = policy.get("source_label") or policy.get("source") or "unknown"
        return _check(
            "defense_guard",
            "防御守卫",
            WARN,
            detail=f"守卫未运行（{source}）：code 模式编辑不会被事后校验或回滚",
            remedy=(
                "在 iterate.config.yaml 的 invariants.ensure / invariants.commands 中登记检查，"
                "或用 `ih defense check` 验证当前配置"
            ),
        )
    return _check(
        "defense_guard",
        "防御守卫",
        OK,
        detail=(
            f"{policy.get('checks', 0)} 个检查 · 来源 {policy.get('source_label', 'unknown')} · "
            f"{summary.get('rollbacks', 0)} 次回滚"
        ),
    )


def _skills_check(project_root: Path) -> DoctorCheck:
    """Skill-layer integrity: encoding, frontmatter and shadowing.

    A malformed SKILL.md is swallowed by the loader (it falls back to a guessed
    name/description), and a same-named user skill silently replaces a bundled
    one. Both are impossible to notice from a normal run, so doctor reports the
    same findings ``ih skills validate`` does.
    """
    try:
        from iterate_harness.skills.inventory import build_skill_inventory

        inventory = build_skill_inventory(project_root)
    except Exception as exc:  # noqa: BLE001 - doctor must never raise
        return _check(
            "skills",
            "技能清单",
            WARN,
            detail=f"技能清单加载失败：{type(exc).__name__}: {exc}",
            remedy="运行 `ih skills validate` 查看具体问题；修复后重跑 `ih doctor`",
        )
    summary = inventory.get("summary") or {}
    problems = inventory.get("problems") or []
    warnings = inventory.get("warnings") or []
    detail = f"{summary.get('effective', 0)} 个生效技能"
    if summary.get("shadowed"):
        detail += f" · {summary.get('shadowed')} 个被完全覆盖"
    if problems:
        first = problems[0]
        return _check(
            "skills",
            "技能清单",
            WARN,
            detail=(
                f"{len(problems)} 个 SKILL.md 无法加载或格式错误 — "
                f"{first.get('kind')}:{first.get('name')} {first.get('detail', '')}".strip()
            ),
            remedy=f"{first.get('remedy', '修复后重跑 `ih doctor`')} （完整列表：`ih skills validate`）",
        )
    if warnings:
        first = warnings[0]
        return _check(
            "skills",
            "技能清单",
            WARN,
            detail=f"{detail} — {len(warnings)} 条警告（{first.get('kind')}:{first.get('name')}）",
            remedy=f"{first.get('remedy', '运行 `ih skills` 查看')} （完整列表：`ih skills`）",
        )
    return _check("skills", "技能清单", OK, detail=detail)


def _plugins_check(project_root: Path) -> DoctorCheck:
    """Plugin-layer integrity: invalid manifests, blocked project plugins, shadows.

    A plugin that fails to load used to leave no trace outside a debug log, and
    project plugins are ignored entirely unless ``allow_project_plugins`` is
    on. Doctor surfaces both, plus plugin skills that silently replace a
    bundled skill, using the same inventory as ``ih plugins``.
    """
    try:
        from iterate_harness.plugins.inventory import build_plugin_inventory

        inventory = build_plugin_inventory(project_root=project_root)
    except Exception as exc:  # noqa: BLE001 - doctor must never raise
        return _check(
            "plugins",
            "插件清单",
            WARN,
            detail=f"插件清单加载失败：{type(exc).__name__}: {exc}",
            remedy="运行 `ih plugins validate` 查看具体问题；修复后重跑 `ih doctor`",
        )
    summary = inventory.get("summary") or {}
    problems = inventory.get("problems") or []
    warnings = inventory.get("warnings") or []
    detail = (
        f"{summary.get('discovered', 0)} 个插件 · {summary.get('enabled', 0)} 启用 · "
        f"{summary.get('disabled', 0)} 停用"
    )
    if summary.get("skills"):
        detail += f" · {summary['skills']} 个插件技能"
    if problems:
        first = problems[0]
        return _check(
            "plugins",
            "插件清单",
            WARN,
            detail=(
                f"{len(problems)} 个插件无法加载 — "
                f"{first.get('kind')}:{first.get('target')} {first.get('detail', '')}".strip()
            ),
            remedy=f"{first.get('remedy', '修复后重跑 `ih doctor`')} （完整列表：`ih plugins validate`）",
        )
    if warnings:
        first = warnings[0]
        return _check(
            "plugins",
            "插件清单",
            WARN,
            detail=f"{detail} — {len(warnings)} 条警告（{first.get('kind')}:{first.get('target')}）",
            remedy=f"{first.get('remedy', '运行 `ih plugins` 查看')} （完整列表：`ih plugins`）",
        )
    return _check("plugins", "插件清单", OK, detail=detail)


def _appearance_check() -> DoctorCheck:
    """Theme/style/keybinding/voice integrity (the ``appearance`` workbench).

    A malformed custom theme or an unknown keybinding action used to be
    silently ignored: the picker simply lost the theme and the keystroke did
    nothing. Doctor reports the same problems ``ih appearance validate`` lists.
    """
    try:
        from iterate_harness.appearance.inventory import build_appearance_inventory

        inventory = build_appearance_inventory()
    except Exception as exc:  # noqa: BLE001 - doctor must never raise
        return _check(
            "appearance",
            "外观与输入",
            WARN,
            detail=f"外观清单加载失败：{type(exc).__name__}: {exc}",
            remedy="运行 `ih appearance list` 查看具体问题；修复后重跑 `ih doctor`",
        )
    summary = inventory.get("summary") or {}
    problems = inventory.get("problems") or []
    detail = (
        f"{int(summary.get('themes') or 0)} 个主题"
        f"（自定义 {int(summary.get('custom_themes') or 0)}） · "
        f"{int(summary.get('styles') or 0)} 个输出样式 · "
        f"{int(summary.get('bindings') or 0)} 个按键"
    )
    if summary.get("voice_enabled"):
        detail += " · 语音开" + ("（不可用）" if not summary.get("voice_available") else "")
    if problems:
        first = problems[0]
        return _check(
            "appearance",
            "外观与输入",
            WARN,
            detail=(
                f"{len(problems)} 个问题 — "
                f"{first.get('section')}/{first.get('kind')}: "
                f"{first.get('detail', '')}".strip()
            ),
            remedy=f"{first.get('remedy', '运行 `ih appearance list` 查看')} "
            "（完整列表：`ih appearance validate`）",
        )
    return _check("appearance", "外观与输入", OK, detail=detail)


def _sessions_check(project_root: Path) -> DoctorCheck:
    """Session-snapshot & checkpoint integrity (the ``sessions`` workbench).

    A corrupt ``latest.json``, a malformed snapshot or an unreadable
    checkpoint used to be swallowed silently by the loader: a resume simply
    behaved as if no session existed. Doctor reports the same problems
    ``ih sessions validate`` lists, read-only (never creates the sessions
    directory or ``.iterate``).
    """
    try:
        from iterate_harness.sessions.inventory import build_sessions_inventory

        inventory = build_sessions_inventory(project_root)
    except Exception as exc:  # noqa: BLE001 - doctor must never raise
        return _check(
            "sessions",
            "会话与恢复",
            WARN,
            detail=f"会话清单加载失败：{type(exc).__name__}: {exc}",
            remedy="运行 `ih sessions validate` 查看具体问题；修复后重跑 `ih doctor`",
        )
    summary = inventory.get("summary") or {}
    problems = inventory.get("problems") or []
    detail = (
        f"{int(summary.get('session_count') or 0)} 个会话"
        f"（{int(summary.get('resumable_count') or 0)} 个可恢复"
        f"{'，' + str(int(summary.get('corrupt_count') or 0)) + ' 个损坏' if summary.get('corrupt_count') else ''}）"
    )
    checkpoint = inventory.get("checkpoint") or {}
    if checkpoint.get("exists"):
        detail += " · checkpoint " + ("有效" if checkpoint.get("valid") else "无效")
    if summary.get("interrupted"):
        detail += " · 上次 iterate 运行被中断"
    if problems:
        first = problems[0]
        return _check(
            "sessions",
            "会话与恢复",
            WARN,
            detail=(
                f"{len(problems)} 个问题 — "
                f"{first.get('section')}/{first.get('kind')}: "
                f"{first.get('detail', '')}".strip()
            ),
            remedy=f"{first.get('remedy', '运行 `ih sessions validate` 查看')} "
            "（完整列表：`ih sessions validate`）",
        )
    return _check("sessions", "会话与恢复", OK, detail=detail)


def _teams_check() -> DoctorCheck:
    """Persisted Teams & Swarm data integrity (the ``teams`` workbench).

    Surfaces corrupt ``team.json`` files, malformed permission requests,
    orphan/corrupt inboxes and missing member worktrees that used to fail
    silently inside the swarm engine. Read-only: never creates the teams root.
    """
    try:
        from iterate_harness.swarm.teams_inventory import build_teams_inventory

        inventory = build_teams_inventory()
    except Exception as exc:  # noqa: BLE001 - doctor must never raise
        return _check(
            "teams",
            "团队协作",
            WARN,
            detail=f"团队清单加载失败：{type(exc).__name__}: {exc}",
            remedy="运行 `ih teams validate` 查看具体问题；修复后重跑 `ih doctor`",
        )
    summary = inventory.get("summary") or {}
    problems = inventory.get("problems") or []
    detail = (
        f"{int(summary.get('team_count') or 0)} 个团队"
        f"（{int(summary.get('member_count') or 0)} 个成员，"
        f"{int(summary.get('pending_permission_count') or 0)} 个待审批权限）"
    )
    if int(summary.get("unread_message_count") or 0):
        detail += f" · {int(summary.get('unread_message_count') or 0)} 条未读消息"
    if problems:
        first = problems[0]
        return _check(
            "teams",
            "团队协作",
            WARN,
            detail=(
                f"{len(problems)} 个问题 — "
                f"{first.get('target')}: {first.get('detail', '')}".strip()
            ),
            remedy=f"{first.get('remedy', '运行 `ih teams validate` 查看')} "
            "（完整列表：`ih teams validate`）",
        )
    return _check("teams", "团队协作", OK, detail=detail)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

#: Every check, in run order. ``project_root`` is passed for project-scoped
#: checks; the rest are machine-global.
def run_doctor(
    project_root: str | Path | None = None,
) -> DoctorReport:
    """Run the full self-check suite for *project_root* (default: cwd)."""
    root = Path(project_root) if project_root else Path.cwd()
    root = root.expanduser().resolve()
    checks: list[DoctorCheck] = [
        _python_check(),
        _package_check(),
        _config_check(),
        _auth_check(),
        _storage_check(),
        _project_check(root),
        _iterate_config_check(root),
        _validation_check(root),
        _lease_check(root),
        _permission_check(root),
        _defense_check(root),
        _skills_check(root),
        _plugins_check(root),
        _sandbox_check(),
        _hook_check(root),
        _appearance_check(),
        _sessions_check(root),
        _teams_check(),
    ]
    # Failures and warnings first so a broken environment is visible at the
    # top of a long terminal report instead of after a wall of green lines.
    checks.sort(key=lambda check: (_ORDER.get(check.status, 3), check.id))
    return DoctorReport(
        project_root=str(root),
        generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        checks=checks,
    )


def render_doctor(report: DoctorReport) -> str:
    """Render the report as aligned terminal text (mirrors the CLI)."""
    lines = [
        f"iterate-harness doctor — {report.project_root}",
        f"generated {report.generated_at}",
        "",
    ]
    status_labels = {OK: "ok  ", WARN: "warn", FAIL: "FAIL"}
    for check in report.checks:
        lines.append(f"[{status_labels.get(check.status, check.status)}] {check.title}")
        if check.detail:
            lines.append(f"      {check.detail}")
        if check.remedy:
            lines.append(f"      remedy: {check.remedy}")
    summary = report.summary
    lines.append("")
    lines.append(
        f"summary: {summary[OK]} ok, {summary[WARN]} warn, {summary[FAIL]} fail"
    )
    if report.has_failures:
        lines.append("FAIL — 存在阻塞性问题；按上方 remedy 修复后重跑 `ih doctor`。")
    elif report.has_warnings:
        lines.append("OK（有告警）— 可以运行，但建议按上方 remedy 处理告警。")
    else:
        lines.append("OK — 环境就绪。")
    return "\n".join(lines)


__all__ = [
    "FAIL",
    "OK",
    "WARN",
    "DoctorCheck",
    "DoctorReport",
    "render_doctor",
    "run_doctor",
]
