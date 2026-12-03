"""Trusted validation inventory + run routes (design §17.3 P18).

The engine has always known which commands a project trusts — the Set of
exact-match entries under ``validation.commands`` — but the console could not
show it and could not run one. The only path was a terminal inside the project
directory, so an operator sitting at the console had to leave the run page,
find a shell, retype a command they had to remember, and lose the result.

This module closes that engine → console gap:

- ``GET /validation`` returns the same inventory as ``ih iterate validate
  --list`` (one shared loader, so terminal and browser cannot disagree);
- ``POST /validation/run`` executes one of those commands with a bounded
  timeout and output cap, requires ``confirm=true``, and writes an audit entry.

Security stays exactly as strict as the CLI: the command must match an entry
in ``validation.commands`` exactly; arbitrary commands are rejected before a
process is spawned. The console cannot become a remote shell.
"""

from __future__ import annotations

import datetime
import threading

from fastapi import APIRouter, HTTPException, Request

from ...iterate.validate import (
    list_validation_commands,
    run_validation,
    validation_outcome,
)
from ..roots import resolve_project_root
from ..schemas import (
    ValidationCommandView,
    ValidationRunRequest,
    ValidationRunView,
    ValidationView,
)
from ..security import AuditLog

router = APIRouter(tags=["validation"])

#: Upper bound on output returned to a browser per stream. The runner caps a
#: trusted command at 10 MB, which is fine for a terminal pipe but absurd in a
#: JSON response (and the browser has to parse it). 256 KiB keeps a failing
#: test tail readable while the child still drains normally past the cap.
WEB_OUTPUT_BYTES = 256 * 1024

#: One run at a time per server. Two console tabs clicking "run" would start
#: two builds against the same worktree — usually not what the operator meant,
#: and exactly the kind of race that produces phantom failures. A second
#: request gets a 409 naming the running command instead of queueing silently.
_RUN_LOCK = threading.Lock()
_RUNNING_COMMAND = ""


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


@router.get("/validation", response_model=ValidationView)
def get_validation(request: Request, project_root: str = "") -> ValidationView:
    """List the project's trusted validation commands.

    Read-only and never executes anything. Malformed config entries are
    surfaced in ``problems`` rather than silently dropped, because a command
    missing from this list is a command the operator cannot run from the
    console.
    """
    root = resolve_project_root(request, project_root)
    inventory = list_validation_commands(root)
    return ValidationView(
        project_root=str(root),
        generated_at=_now(),
        source=inventory.source,
        configured=inventory.configured,
        reason=inventory.reason,
        commands=[
            ValidationCommandView(group=entry.group, command=entry.command)
            for entry in inventory.commands
        ],
        problems=list(inventory.problems),
    )


@router.post("/validation/run", response_model=ValidationRunView)
def run_validation_route(
    body: ValidationRunRequest,
    request: Request,
    project_root: str = "",
    confirm: bool = False,
) -> ValidationRunView:
    """Run one trusted command and return its structured outcome.

    Mutating in the sense that it spawns a project process, so it requires
    ``confirm=true`` and is audited. Rejections are returned as normal 200
    payloads with ``outcome="rejected"``: the operator asked a valid question
    ("can I run this?") and the answer is no plus the remedy — that is not an
    HTTP error, and turning it into one would hide the reason in a toast.
    """
    global _RUNNING_COMMAND
    if not confirm:
        raise HTTPException(
            status_code=422,
            detail="validation run requires confirm=true (secondary confirmation)",
        )
    root = resolve_project_root(request, project_root)
    command = body.command.strip()
    if not command:
        raise HTTPException(status_code=422, detail="command must not be empty")

    if not _RUN_LOCK.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail=(
                "another validation command is already running"
                + (f": {_RUNNING_COMMAND}" if _RUNNING_COMMAND else "")
                + ". Wait for it to finish before starting another."
            ),
        )
    try:
        _RUNNING_COMMAND = command
        result = run_validation(
            command,
            root,
            timeout_ms=body.timeout_ms,
            max_output_bytes=WEB_OUTPUT_BYTES,
        )
    finally:
        _RUNNING_COMMAND = ""
        _RUN_LOCK.release()

    outcome = validation_outcome(
        allowed=result.allowed,
        timed_out=result.timed_out,
        exit_code=result.exit_code,
    )
    # Audit every attempt, including a rejected one: an operator typing an
    # untrusted command is precisely the event the journal should preserve.
    AuditLog(root).record(
        "validation.run",
        command,
        summary={
            "project": str(root),
            "outcome": outcome,
            "exitCode": result.exit_code,
            "durationMs": result.duration_ms,
            "timedOut": result.timed_out,
            "truncated": result.truncated,
            "timeoutMs": body.timeout_ms,
        },
    )
    return ValidationRunView(
        project_root=str(root),
        command=result.command,
        allowed=result.allowed,
        outcome=outcome,
        exit_code=result.exit_code,
        timed_out=result.timed_out,
        duration_ms=result.duration_ms,
        stdout=result.stdout,
        stderr=result.stderr,
        reject_reason=result.reject_reason,
        truncated=result.truncated,
    )


__all__ = ["router"]
