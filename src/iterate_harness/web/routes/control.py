"""Cross-process run control routes (design §11.4.3 / §17.3 P18).

The dashboard already knows when *another* process holds this project's run
lease, but until now it could only say so: pause/stop/nudge existed for runs
the WebUI itself started, and a headless ``ih iterate run`` could only be
controlled from a terminal. These routes expose the same on-disk channel the
CLI uses (``iterate.control``), so the operation console can inspect, nudge,
pause, stop and clear a console run without leaving the browser.

Security and safety mirror the CLI:

* every route resolves the caller-selected project root through the same
  allow-list as the rest of the console;
* a command is refused (409) when no controllable run is live instead of
  writing into a journal nobody reads;
* ``stop`` and ``clear`` require ``confirm=true`` — the destructive actions
  get the same secondary confirmation as every other mutating route;
* every applied command is written to the web audit journal (best effort).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException

from ...iterate import control
from ..schemas import (
    ControlCommandRequest,
    ControlCommandResult,
    ControlPendingCommand,
    ControlStatusView,
)
from ..security import AuditLog, allowed_roots, default_root, root_is_allowed

router = APIRouter(tags=["control"])


def _resolve_project(project_root: str) -> Path:
    root = Path(project_root) if project_root else (default_root() or Path.cwd())
    if not root.is_dir():
        raise HTTPException(status_code=404, detail=f"Project root not found: {root}")
    # ``project_root`` is caller-controlled, so containment inside the root is
    # not enough on its own: without this the parameter *selects* the root, and
    # a valid token granted read/write over any directory on the machine.
    if not root_is_allowed(root):
        raise HTTPException(
            status_code=403,
            detail=(
                f"Project root is outside the roots this WebUI serves: {root}. "
                f"Allowed: {', '.join(sorted(allowed_roots())) or '(none)'}"
            ),
        )
    return root


@router.get("/control/status", response_model=ControlStatusView)
def get_control_status(project_root: str = "") -> ControlStatusView:
    """Read-only view of the headless run this channel can control.

    Never mutates the state file, the journal, the lease or the checkpoint —
    the dashboard polls this route while a run is live.
    """
    root = _resolve_project(project_root)
    view = control.run_status(root)
    return ControlStatusView(
        project_root=str(root.resolve()),
        generated_at=datetime.now(timezone.utc).isoformat(),
        **view,
    )


def _pending_count(root: Path) -> int:
    return len(control.read_pending(root))


@router.post("/control/command", response_model=ControlCommandResult)
def post_control_command(
    body: ControlCommandRequest,
    project_root: str = "",
) -> ControlCommandResult:
    """Append a nudge/pause/stop — or clear queued commands — for a live run.

    ``stop`` and ``clear`` are destructive and require ``confirm=true``.
    ``pause``/``stop`` take effect at the next round boundary, exactly like the
    CLI: the current round finishes, the checkpoint is kept and the run can be
    continued with ``ih iterate resume --run``.
    """
    root = _resolve_project(project_root)
    action = body.action
    if action in {"stop", "clear"} and not body.confirm:
        raise HTTPException(
            status_code=422,
            detail=f"{action} requires confirm=true (secondary confirmation)",
        )

    if action == "clear":
        dropped = control.clear_pending(root)
        AuditLog(root).record(
            "run.control",
            "clear",
            summary={"cleared": dropped},
        )
        message = (
            f"已清除 {dropped} 条待应用命令。"
            if dropped
            else "没有待应用的控制命令。"
        )
        return ControlCommandResult(
            ok=True,
            action=action,
            message=message,
            cleared=dropped,
            pendingCount=_pending_count(root),
        )

    try:
        command = control.append_command(root, action, body.content)
    except control.ControlChannelError as exc:
        status = 409 if exc.code == "no_active_run" else 422
        detail = str(exc)
        if exc.remedy:
            detail = f"{detail}. {exc.remedy}"
        raise HTTPException(status_code=status, detail=detail) from exc

    AuditLog(root).record(
        "run.control",
        action,
        summary={
            "commandId": command.id,
            "contentChars": len(command.content),
        },
    )
    if action == "nudge":
        message = "督促已排队，将在下一轮开始时注入。"
    elif action == "pause":
        message = "暂停已请求：当前轮结束后优雅收尾，checkpoint 保留，可用 ih iterate resume --run 续跑。"
    else:
        message = "停止已请求：当前轮结束后优雅收尾，checkpoint 保留。"
    return ControlCommandResult(
        ok=True,
        action=action,
        message=message,
        command=ControlPendingCommand(**command.to_dict()),
        pendingCount=_pending_count(root),
    )


__all__ = ["router"]
