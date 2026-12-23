"""Sandbox workbench routes (design §17.3 P24).

Read-only console view of the CLI inventory plus a pure path-boundary check
that writes nothing. Probing Docker is bounded (``docker info`` timeout 5s in
the inventory); pass ``probe=false`` to skip it and get an honest
``unknown`` state instead of a result.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ...sandbox.inventory import build_sandbox_inventory, evaluate_sandbox_path
from ..roots import resolve_project_root
from ..schemas import SandboxPathCheckResponse, SandboxView

router = APIRouter(tags=["sandbox"])

#: Defensive bound for paths accepted from the query string.
MAX_PATH = 4096


@router.get("/sandbox", response_model=SandboxView)
def get_sandbox(
    request: Request,
    project_root: str = "",
    probe: bool = True,
) -> SandboxView:
    """Read the sandbox inventory (read-only; never creates config files)."""
    root = resolve_project_root(request, project_root)
    inventory = build_sandbox_inventory(project_root=root, probe=probe)
    return SandboxView(**{**inventory, "project_root": str(root)})


@router.get("/sandbox/check", response_model=SandboxPathCheckResponse)
def check_sandbox_path(
    request: Request,
    path: str = Query(..., min_length=1, max_length=MAX_PATH),
    mode: str = "read",
    project_root: str = "",
) -> SandboxPathCheckResponse:
    """Simulate whether *path* is inside the sandbox boundary for *mode*."""
    root = resolve_project_root(request, project_root)
    normalized = mode.strip().lower()
    if normalized not in {"read", "write"}:
        raise HTTPException(status_code=422, detail="mode must be read or write")
    try:
        result = evaluate_sandbox_path(
            path, root, mode="read" if normalized == "read" else "write"
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return SandboxPathCheckResponse(**result)
