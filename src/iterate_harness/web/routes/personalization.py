"""Personalization workbench routes (local environment rules).

The engine injects auto-learned environment facts into every system prompt,
but the store was previously reachable only by finding an undocumented file
under ``~/.iterate-harness/local_rules``. This module exposes the read-only
inventory plus the two recovery actions an operator needs from the console:
remove one wrong fact, or clear the whole store. Both writes require
``confirm=true`` and are audited.

The store is machine-global (not project-scoped), but the project root still
has to pass the console's root allow-list before any request is served, so a
token holder cannot use this route as an arbitrary-root probe and audit writes
land in the project the operator is actually looking at.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from ...personalization.inventory import (
    build_personalization_inventory,
    personalization_to_markdown,
)
from ...personalization.rules import RulesStoreError, clear_facts, remove_fact
from ..roots import resolve_project_root
from ..schemas import PersonalizationView
from ..security import AuditLog

router = APIRouter(tags=["personalization"])

#: Longest fact key accepted by the remove route (keys are extractor-generated
#: ``type:value`` strings; this is a defensive bound, not a schema limit).
MAX_KEY = 512


@router.get("/personalization", response_model=PersonalizationView)
def get_personalization(
    request: Request,
    project_root: str = "",
) -> PersonalizationView:
    """Read the local environment-rules inventory (read-only)."""
    root = resolve_project_root(request, project_root)
    inventory = build_personalization_inventory()
    return PersonalizationView(project_root=str(root), **inventory)


@router.get("/personalization/export")
def export_personalization(
    request: Request,
    format: str = "json",
    project_root: str = "",
) -> Response:
    """Download the inventory as JSON or Markdown.

    The page can render its own download from the view, but a server-side
    export keeps the CLI and the browser byte-identical (same inventory
    builder, same Markdown renderer) and makes the artifact scriptable.
    """
    root = resolve_project_root(request, project_root)
    inventory = build_personalization_inventory()
    payload = dict(inventory)
    payload["project_root"] = str(root)
    normalized = format.strip().lower()
    if normalized == "json":
        content = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        media_type = "application/json"
        filename = "iterate-personalization.json"
    elif normalized in {"markdown", "md"}:
        content = personalization_to_markdown(payload)
        media_type = "text/markdown; charset=utf-8"
        filename = "iterate-personalization.md"
    else:
        raise HTTPException(
            status_code=422,
            detail="format must be json or markdown (alias: md)",
        )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/personalization/fact")
def delete_personalization_fact(
    request: Request,
    key: str = Query(..., min_length=1, max_length=MAX_KEY),
    project_root: str = "",
    confirm: bool = False,
) -> dict[str, object]:
    """Remove one learned fact and regenerate the injected rules text."""
    if not confirm:
        raise HTTPException(
            status_code=422,
            detail="personalization fact removal requires confirm=true (secondary confirmation)",
        )
    root = resolve_project_root(request, project_root)
    try:
        removed_one = remove_fact(key)
    except RulesStoreError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not removed_one:
        raise HTTPException(status_code=404, detail=f"fact not found: {key}")
    AuditLog(root).record("personalization.remove-fact", key)
    return {
        "status": "ok",
        "message": f"已删除事实 {key}，rules.md 已按剩余事实重建",
        "target": key,
    }


@router.delete("/personalization/facts")
def delete_personalization_facts(
    request: Request,
    project_root: str = "",
    confirm: bool = False,
) -> dict[str, object]:
    """Delete every learned fact and the rendered rules text (audited)."""
    if not confirm:
        raise HTTPException(
            status_code=422,
            detail="personalization clear requires confirm=true (secondary confirmation)",
        )
    root = resolve_project_root(request, project_root)
    try:
        removed = clear_facts()
    except RulesStoreError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    AuditLog(root).record(
        "personalization.clear-facts", "*", summary={"removed": removed}
    )
    return {
        "status": "ok",
        "message": f"已清空 {removed} 条事实并删除 rules.md",
        "removed": removed,
        "target": "*",
    }


__all__ = ["router"]
