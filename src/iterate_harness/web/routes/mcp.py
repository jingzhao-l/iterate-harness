"""MCP server workbench routes (design §17.3 P21).

``GET /api/v1/mcp`` is the console's view over the same inventory the CLI uses
for ``ih mcp status``. It is read-only: with ``probe=false`` it only validates
the configured commands/URLs, and with ``probe=true`` it starts each server
once, lists its tools/resources, then closes it. Every probe is bounded by
``timeout_ms`` so a hung server cannot pin the request thread.

The route is a plain ``def`` (not ``async``) on purpose: FastAPI runs it in its
worker threadpool, and the probe helper then owns a fresh event loop instead of
blocking the server's loop.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ...mcp.inventory import UnknownMcpServerError, build_mcp_inventory
from ..roots import resolve_project_root
from ..schemas import McpView

router = APIRouter(tags=["mcp"])

#: Mirrors :data:`iterate_harness.mcp.inventory.MAX_TIMEOUT_SECONDS`.
_MAX_TIMEOUT_MS = 300_000


@router.get("/mcp", response_model=McpView)
def get_mcp(
    request: Request,
    project_root: str = "",
    probe: bool = False,
    only: str = Query(
        "",
        description="Comma-separated server names to inspect (unknown names answer 404)",
    ),
    timeout_ms: int = Query(
        15_000,
        ge=1,
        le=_MAX_TIMEOUT_MS,
        description="Per-server probe budget in milliseconds",
    ),
) -> McpView:
    """Return the configured MCP servers and, when asked, their live state."""
    root = resolve_project_root(request, project_root)
    names = [part.strip() for part in only.split(",") if part.strip()]
    try:
        inventory = build_mcp_inventory(
            root,
            probe=probe,
            only=names,
            timeout_seconds=timeout_ms / 1000.0,
        )
    except UnknownMcpServerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return McpView(**inventory)


__all__ = ["router"]
