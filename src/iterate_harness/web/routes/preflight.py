"""Launch preflight route (design §18.3).

A single read-only endpoint the StartDialog calls before launching a loop.
It mirrors the real start path's conflict/ref/resume rules and returns one
structured check per concern, so the dialog can disable 启动 and name the fix
instead of failing after the click with a bare 400/409.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from ...iterate.run_lock import foreign_driver
from ..preflight import build_preflight
from ..run_manager import run_manager
from ..schemas import PreflightResponse
from ..security import allowed_roots, root_is_allowed

router = APIRouter(tags=["preflight"])


def _resolve_project(request: Request, project_root: str) -> str:
    """Resolve the target project root: explicit query arg > app state > CWD."""
    resolved = project_root.strip() if project_root else ""
    if not resolved:
        state_root = getattr(request.app.state, "project_root", None)
        resolved = str(state_root) if state_root else ""
    if not resolved:
        resolved = str(Path.cwd())
    root = Path(resolved)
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
    return str(root.resolve())


@router.get("/preflight", response_model=PreflightResponse)
async def get_preflight(
    request: Request,
    project_root: str = Query("", description="Project root (defaults to app/CWD)"),
    mode: Literal["review", "run", "resume"] = Query("review"),
    changed: bool = Query(False),
    ref: str = Query("HEAD"),
    permission_mode: Literal["full_auto", "plan", "default"] = Query("default"),
) -> PreflightResponse:
    """Read-only readiness report for a prospective iterate launch.

    The route never starts, stops or writes anything. ``ok=false`` means at
    least one check is a blocker; the dialog disables 启动 and shows the
    remedy. A live foreign lease is reported in ``driver`` so the operator
    knows which terminal owns the loop.
    """
    root = _resolve_project(request, project_root)
    lease = await asyncio.to_thread(foreign_driver, root)
    driver = (
        {
            "role": lease.role,
            "pid": lease.pid,
            "host": lease.host,
            "acquired_at": lease.acquired_at,
        }
        if lease is not None
        else None
    )
    status = run_manager.status()
    # The build shells out to git and hashes onboarding manifests; keep it off
    # the event loop so a slow repo cannot stall every SSE stream.
    return await asyncio.to_thread(
        build_preflight,
        root,
        mode=mode,
        changed=changed,
        ref=ref,
        permission_mode=permission_mode,
        driver=driver,
        run_state=status.state,
        run_id=status.run_id,
        run_mode=status.mode,
        run_round=status.round,
        run_project_root=status.project_root,
    )
