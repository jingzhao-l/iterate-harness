"""Read-only plugin workbench routes + plugin removal (design §17.3 P22).

Before this module the console could only show a plugin count on the
Capabilities page. It could not explain why a plugin was ignored
(``allow_project_plugins`` off), why it vanished (invalid ``plugin.json``),
what it contributes, or which plugin skill is shadowing a bundled one. The GET
routes answer those with the same inventory the CLI uses. The one write is
removal of a user-installed plugin: it requires ``confirm=true``, refuses
project/extra plugins and anything that is not a plugin directory, and writes a
``plugins.remove`` audit entry.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from ...plugins.inventory import (
    build_plugin_inventory,
    get_plugin,
    suggest_plugin_names,
)
from ...plugins.installer import uninstall_plugin
from ..roots import resolve_project_root
from ..schemas import PluginsView
from ..security import AuditLog

router = APIRouter(tags=["plugins"])

#: Defensive bound; plugin names are directory-sized identifiers.
MAX_NAME = 200


@router.get("/plugins", response_model=PluginsView)
def get_plugins(
    request: Request,
    project_root: str = "",
    query: str = "",
    source: str = "",
) -> PluginsView:
    """Return the effective plugin inventory, blockers and contribution counts."""
    root = resolve_project_root(request, project_root)
    return PluginsView(**build_plugin_inventory(project_root=root, query=query, source=source))


@router.get("/plugins/detail", response_model=dict[str, Any])
def get_plugin_detail(
    request: Request,
    name: str = Query(..., min_length=1, max_length=MAX_NAME),
    project_root: str = "",
) -> dict[str, Any]:
    """Return one plugin row by manifest name or directory name.

    Unknown names answer 404 with close matches, so a typo in the console can
    be corrected instead of guessed at.
    """
    root = resolve_project_root(request, project_root)
    detail = get_plugin(project_root=root, name=name)
    if detail is None:
        suggestions = suggest_plugin_names(project_root=root, name=name)
        suffix = f"; did you mean: {', '.join(suggestions)}" if suggestions else ""
        raise HTTPException(status_code=404, detail=f"plugin not found: {name}{suffix}")
    return detail


@router.delete("/plugins")
def remove_plugin(
    request: Request,
    name: str = Query(..., min_length=1, max_length=MAX_NAME),
    project_root: str = "",
    confirm: bool = False,
) -> dict[str, object]:
    """Remove one user-installed plugin directory.

    Only plugins installed under the user plugin root are removable from the
    console; project plugins are the workspace's own files and must be deleted
    there. Removal is audited and cannot touch a directory without a manifest.
    """
    if not confirm:
        raise HTTPException(
            status_code=422,
            detail="plugin removal requires confirm=true (secondary confirmation)",
        )
    root = resolve_project_root(request, project_root)
    detail = get_plugin(project_root=root, name=name)
    if detail is None:
        suggestions = suggest_plugin_names(project_root=root, name=name)
        suffix = f"; did you mean: {', '.join(suggestions)}" if suggestions else ""
        raise HTTPException(status_code=404, detail=f"plugin not found: {name}{suffix}")
    if not detail.get("installed"):
        raise HTTPException(
            status_code=409,
            detail=(
                f"plugin {name!r} is not installed in the user plugin directory "
                f"({detail.get('path')}); remove the directory from its project instead"
            ),
        )
    directory = str(detail.get("directory") or name)
    try:
        removed = uninstall_plugin(directory)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"failed to remove plugin {name}: {exc}") from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"plugin not found on disk: {name}")
    AuditLog(root).record("plugins.remove", directory if directory != name else name)
    return {
        "status": "ok",
        "message": f"已删除用户插件 {detail.get('name') or name}（{detail.get('path')}）",
        "target": str(detail.get("name") or name),
    }


__all__ = ["router"]
