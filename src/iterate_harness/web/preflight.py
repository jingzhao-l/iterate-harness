"""Read-only launch preflight for the WebUI StartDialog (design §18.3).

The launch dialog used to discover every problem only *after* the operator
clicked 启动: a live run (in this server or another front end), an invalid git
ref, a clean worktree with "only changed files" ticked, a missing resume
checkpoint, or a missing model credential all surfaced as one opaque 400/409
toast. This module answers the same questions before the click and names the
remedy for each blocker, using the exact engine helpers the real start path
uses (``git_scope`` / ``last_state`` / ``settings``) so the preview cannot
drift from the launch behaviour.

The function is intentionally pure and synchronous: the route runs it in a
worker thread because it shells out to git and hashes onboarding manifests.
It never mutates the project — every check is a read.
"""

from __future__ import annotations

import datetime
import logging
from pathlib import Path
from typing import Any, Literal

from ..iterate import git_scope, onboarding
from ..iterate.last_state import summarize_last_run
from ..iterate.settings import effective_review_rounds, project_config
from .schemas import PreflightCheck, PreflightResponse, PreflightStatus

log = logging.getLogger(__name__)

#: Upper bound on the changed-file list returned to the dialog. The collector
#: itself caps at ``git_scope.MAX_CHANGED_FILES``; this is only a display cap.
_MAX_PREVIEW_FILES = 50


def _check(
    check_id: str,
    status: PreflightStatus,
    title: str,
    detail: str = "",
    remedy: str | None = None,
) -> PreflightCheck:
    """Build one check, keeping the status vocabulary closed."""
    return PreflightCheck(
        id=check_id,
        status=status,
        title=title,
        detail=detail,
        remedy=remedy,
    )


def _run_check(
    driver: dict[str, Any] | None,
    run_state: str,
    run_id: str,
    run_mode: str,
    run_round: int,
    run_project_root: str,
) -> PreflightCheck:
    """Block when any front end already owns a loop for this project."""
    if driver is not None:
        role = str(driver.get("role") or "unknown")
        pid = driver.get("pid") or 0
        host = str(driver.get("host") or "")
        return _check(
            "run",
            "block",
            "另一个前端正在运行",
            f"{role} 进程 pid={pid}@{host} 持有该项目的运行租约。",
            "请先在原终端停止该循环，或等待其结束后再启动；"
            "WebUI 是辅助干预通道，不能并发启动第二个循环。",
        )
    if run_state not in ("idle", "stopped"):
        owner = f"（项目 {run_project_root}）" if run_project_root else ""
        return _check(
            "run",
            "block",
            "WebUI 已有运行中的循环",
            f"run {run_id or '(unknown)'} · {run_mode or 'unknown'} · "
            f"round {run_round} · 状态 {run_state}{owner}",
            "请在对话面板暂停/停止当前循环，或等待它结束后再启动。",
        )
    return _check("run", "ok", "没有其它运行中的循环", "当前项目可以启动新的 iterate 循环。")


def _auth_check() -> PreflightCheck:
    """Block when no model credential can be resolved for the runtime."""
    try:
        from ..iterate.onboard_cmd import check_auth_configured

        guidance = check_auth_configured()
    except Exception as exc:  # noqa: BLE001 - a readiness probe must not crash
        log.warning("preflight auth check failed: %s", exc)
        return _check(
            "auth",
            "warn",
            "无法确认模型凭证",
            f"凭证检查失败：{exc}",
            "若启动后提示鉴权失败，请运行 `ih auth login`（或 `ih setup`）后重试。",
        )
    if guidance is None:
        return _check("auth", "ok", "模型凭证已配置", "运行时可以解析到可用的模型凭证。")
    return _check(
        "auth",
        "block",
        "未配置模型凭证",
        guidance,
        "运行 `ih auth login` 或 `ih setup` 配置凭证，然后重新检查。",
    )


def _config_check(project_root: Path) -> tuple[PreflightCheck, str, int, str]:
    """Load the effective config; return the check plus goal/rounds/source."""
    try:
        effective = project_config(project_root)
        config = effective.config
        try:
            from ..config.settings import load_settings

            kernel = load_settings().iterate
            rounds = effective_review_rounds(kernel, effective)
        except Exception as exc:  # noqa: BLE001 - fall back to the project cap
            log.warning("preflight could not load harness settings: %s", exc)
            rounds = max(1, int(config.max_rounds))
        goal = str(config.goal or "")
        source = str(effective.source or "defaults")
        if source == "defaults":
            return (
                _check(
                    "config",
                    "warn",
                    "未找到 iterate.config.yaml",
                    "将使用内置默认 goal 与维度，审查范围可能不符合项目预期。",
                    "运行 `ih iterate onboard`（或 `ih iterate onboard --no-ai`）生成项目配置。",
                ),
                goal,
                rounds,
                source,
            )
        return (
            _check(
                "config",
                "ok",
                "已加载项目配置",
                f"goal：{goal or '(empty)'} · 轮次上限 {rounds} · "
                f"{len(config.dimensions)} 个审查维度",
            ),
            goal,
            rounds,
            source,
        )
    except Exception as exc:  # noqa: BLE001 - config is user input; never crash
        log.warning("preflight config check failed: %s", exc)
        return (
            _check(
                "config",
                "block",
                "项目配置无法加载",
                str(exc),
                "检查 iterate.config.yaml 的语法与字段类型，或运行 `ih iterate refresh` 重建配置。",
            ),
            "",
            0,
            "unknown",
        )


def _resume_check(project_root: Path) -> PreflightCheck:
    """A resume launch needs a checkpoint/report to continue from."""
    try:
        summary = summarize_last_run(str(project_root))
    except Exception as exc:  # noqa: BLE001 - malformed history is a real case
        return _check(
            "resume",
            "block",
            "无法读取上次运行记录",
            str(exc),
            "检查 .iterate/decision-log.jsonl 与 checkpoint 是否可读，或改选 review/run 模式。",
        )
    if not summary:
        return _check(
            "resume",
            "block",
            "没有可恢复的上一次运行",
            "决策日志与检查点都没有留下可续跑的记录。",
            "先启动一次 review（dry-run）或 run（normal）循环，成功写入检查点后再续跑。",
        )
    return _check(
        "resume",
        "ok",
        "可以续跑",
        f"上次运行：{summary.get('verdict') or 'unknown'} · "
        f"round {summary.get('rounds', 0)} · "
        f"{summary.get('totalFindings', 0)} 条 findings",
    )


def _scope_check(project_root: Path, changed: bool, ref: str) -> tuple[PreflightCheck, list[str]]:
    """Validate the repo / ref / changed-file scope for review and run."""
    repo_root = git_scope.detect_repo_root(project_root)
    if repo_root is None:
        return (
            _check(
                "scope",
                "warn",
                "项目不是 git 仓库",
                "review 仍可读取文件，但 normal 修复无法生成 diff、回滚或 worktree 隔离。",
                "在项目根目录运行 `git init`（并做一次初始提交）后再尝试修复模式。",
            ),
            [],
        )
    if not changed:
        return (
            _check(
                "scope",
                "ok",
                "审查范围：整个项目",
                f"仓库根目录：{repo_root}",
            ),
            [],
        )
    try:
        safe_ref = git_scope.validate_ref(ref)
    except ValueError as exc:
        return (
            _check(
                "scope",
                "block",
                "git ref 无效",
                str(exc),
                "改为 HEAD、main 或 HEAD~3 这类合法 ref。",
            ),
            [],
        )
    try:
        files = git_scope.collect_changed_files(project_root, safe_ref)
    except ValueError as exc:
        return (
            _check(
                "scope",
                "block",
                "无法收集变更文件",
                str(exc),
                "确认 ref 存在且工作区可读后重试。",
            ),
            [],
        )
    if not files:
        return (
            _check(
                "scope",
                "block",
                f"相对 {safe_ref} 没有变更文件",
                "工作区干净，限定变更文件的审查没有可审查目标。",
                "取消“仅审查自 ref 以来的变更文件”，或先提交/暂存要审查的变更。",
            ),
            [],
        )
    preview = ", ".join(files[:5])
    suffix = f" …（共 {len(files)} 个）" if len(files) > 5 else ""
    return (
        _check(
            "scope",
            "ok",
            f"将审查 {len(files)} 个变更文件",
            f"基准 {safe_ref}：{preview}{suffix}",
        ),
        files,
    )


def _onboarding_check(project_root: Path) -> PreflightCheck:
    """Warn when the knowledge base is missing or its manifests drifted."""
    iterate_md = project_root / "ITERATE.md"
    if not iterate_md.exists():
        return _check(
            "onboarding",
            "warn",
            "尚未生成项目知识库",
            "缺少 ITERATE.md，审查模型将缺少项目结构与测试命令的上下文。",
            "运行 `ih iterate onboard` 生成知识库（无凭证可用 `--no-ai`）。",
        )
    try:
        drift = onboarding.check_onboarding_drift(project_root)
    except Exception as exc:  # noqa: BLE001 - drift is advisory only
        log.warning("preflight onboarding drift check failed: %s", exc)
        return _check(
            "onboarding",
            "warn",
            "无法检查知识库漂移",
            str(exc),
            "可运行 `ih iterate refresh` 重新采集指纹。",
        )
    if drift is not None and drift.has_drift:
        return _check(
            "onboarding",
            "warn",
            "知识库与清单不一致",
            drift.summary(),
            "运行 `ih iterate refresh` 重新采集指纹，或 `ih iterate reonboard` 完整重扫。",
        )
    return _check("onboarding", "ok", "知识库指纹一致", "ITERATE.md 与项目清单匹配。")


def _permission_check(permission_mode: str) -> PreflightCheck:
    """Explain the write posture this launch will run under."""
    if permission_mode == "full_auto":
        return _check(
            "permission",
            "warn",
            "全自动写入",
            "写入前不再询问；适合无人值守，但不适合需要逐条确认的会话。",
            "如需逐条确认，请选择“先计划（plan）”。",
        )
    if permission_mode == "plan":
        return _check(
            "permission",
            "ok",
            "先计划后写入",
            "只读分析并给出计划，每次写入前都会请求确认。",
        )
    return _check(
        "permission",
        "ok",
        "沿用配置的权限模式",
        "使用 settings.json / CLI 中已配置的权限模式，不会从 WebUI 静默提升权限。",
    )


def build_preflight(
    project_root: str | Path,
    *,
    mode: Literal["review", "run", "resume"],
    changed: bool,
    ref: str,
    permission_mode: str,
    driver: dict[str, Any] | None = None,
    run_state: str = "idle",
    run_id: str = "",
    run_mode: str = "",
    run_round: int = 0,
    run_project_root: str = "",
) -> PreflightResponse:
    """Build the full readiness report for one prospective launch.

    ``driver`` / ``run_*`` describe the run manager's view of this process so
    the check matches :meth:`RunManager.start`'s own conflict rule. All checks
    are read-only; the caller is expected to run this in a worker thread.
    """
    root = Path(project_root)
    checks: list[PreflightCheck] = []

    checks.append(
        _run_check(driver, run_state, run_id, run_mode, run_round, run_project_root)
    )
    checks.append(_auth_check())
    config_check, goal, rounds, config_source = _config_check(root)
    checks.append(config_check)

    changed_files: list[str] = []
    if mode == "resume":
        checks.append(_resume_check(root))
    else:
        scope_check, changed_files = _scope_check(root, changed, ref)
        checks.append(scope_check)

    checks.append(_onboarding_check(root))
    checks.append(_permission_check(permission_mode))

    blockers = sum(1 for check in checks if check.status == "block")
    warnings = sum(1 for check in checks if check.status == "warn")
    active_run: dict[str, Any] | None = None
    if run_state not in ("idle", "stopped") or run_id:
        active_run = {
            "state": run_state,
            "run_id": run_id,
            "mode": run_mode,
            "round": run_round,
            "project_root": run_project_root,
        }

    return PreflightResponse(
        project_root=str(root.resolve()) if root.is_dir() else str(root),
        generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        mode=mode,
        changed=changed,
        ref=ref,
        permission_mode=permission_mode,
        ok=blockers == 0,
        blockers=blockers,
        warnings=warnings,
        goal=goal,
        rounds=rounds,
        config_source=config_source,
        changed_file_count=len(changed_files),
        changed_files=changed_files[:_MAX_PREVIEW_FILES],
        active_run=active_run,
        driver=driver,
        checks=checks,
    )
