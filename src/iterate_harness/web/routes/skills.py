"""Read-only skills workbench routes (design §17.3).

The engine loads skills from four layers (bundled, user, extra dirs and
plugins) and a later layer silently wins every key it claims. Before this
module the console could only show the capability inventory's flat list; it
could not say which definition is *effective*, what happened to an overridden
one, or which SKILL.md is malformed. Both routes are strictly read-only: no
skill is executed, no model is called and no directory is created.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ...skills.inventory import (
    build_skill_inventory,
    read_skill,
    suggest_skill_names,
)
from ..roots import resolve_project_root
from ..schemas import SkillDetailView, SkillsView

router = APIRouter(tags=["skills"])


@router.get("/skills", response_model=SkillsView)
def get_skills(
    request: Request,
    project_root: str = "",
    query: str = "",
    source: str = "",
) -> SkillsView:
    """Return the effective skill inventory, shadowed rows and findings."""
    root = resolve_project_root(request, project_root)
    return SkillsView(**build_skill_inventory(root, query=query, source=source))


@router.get("/skills/detail", response_model=SkillDetailView)
def get_skill_detail(
    request: Request,
    name: str = Query(..., min_length=1, max_length=200),
    project_root: str = "",
    include_shadowed: bool = True,
) -> SkillDetailView:
    """Return one resolved skill with its full SKILL.md content.

    Unknown names answer 404 with close matches so a typo in the console can
    be corrected instead of guessed at.
    """
    root = resolve_project_root(request, project_root)
    detail = read_skill(root, name, include_shadowed=include_shadowed)
    if detail is None:
        suggestions = suggest_skill_names(root, name)
        suffix = f"; did you mean: {', '.join(suggestions)}" if suggestions else ""
        raise HTTPException(status_code=404, detail=f"skill not found: {name}{suffix}")
    return SkillDetailView(**detail)


__all__ = ["router"]
