"""Appearance & input workbench routes (design §17.3 P23).

Read-only inventory plus the four writes an operator needs from the console:
switch theme, switch output style, toggle voice, and bind/unbind a keystroke.
Every write requires ``confirm=true`` and is audited. Theme/style/key writes
target the machine-global config, while the audit entry lands in the project
the operator is viewing (the project root still passes the console allow-list
before any request is served).
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from ...appearance.inventory import build_appearance_inventory
from ...appearance.store import (
    AppearanceStoreError,
    set_output_style,
    set_theme,
    set_voice_enabled,
)
from ...keybindings.store import (
    KeybindingsStoreError,
    remove_binding,
    set_binding,
)
from ..roots import resolve_project_root
from ..schemas import AppearanceView, OperationResult
from ..security import AuditLog

router = APIRouter(tags=["appearance"])

#: Defensive bound for names/keystrokes accepted from the query string.
MAX_VALUE = 128


def _require_confirm(confirm: bool, operation: str) -> None:
    if not confirm:
        raise HTTPException(
            status_code=422,
            detail=f"{operation} requires confirm=true (secondary confirmation)",
        )


@router.get("/appearance", response_model=AppearanceView)
def get_appearance(
    request: Request,
    project_root: str = "",
) -> AppearanceView:
    """Read the appearance & input inventory (read-only)."""
    root = resolve_project_root(request, project_root)
    inventory = build_appearance_inventory()
    return AppearanceView(project_root=str(root), **inventory)


@router.post("/appearance/theme", response_model=OperationResult)
def update_theme(
    request: Request,
    value: str = Query(..., min_length=1, max_length=MAX_VALUE),
    project_root: str = "",
    confirm: bool = False,
) -> OperationResult:
    """Switch the active theme (validated against builtin + custom themes)."""
    _require_confirm(confirm, "appearance theme update")
    root = resolve_project_root(request, project_root)
    try:
        chosen = set_theme(value)
    except AppearanceStoreError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    AuditLog(root).record("appearance.set-theme", chosen)
    return OperationResult(
        status="ok", message=f"已切换主题：{chosen}", target=chosen
    )


@router.post("/appearance/output-style", response_model=OperationResult)
def update_output_style(
    request: Request,
    value: str = Query(..., min_length=1, max_length=MAX_VALUE),
    project_root: str = "",
    confirm: bool = False,
) -> OperationResult:
    """Switch the active output style."""
    _require_confirm(confirm, "appearance output-style update")
    root = resolve_project_root(request, project_root)
    try:
        chosen = set_output_style(value)
    except AppearanceStoreError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    AuditLog(root).record("appearance.set-output-style", chosen)
    return OperationResult(
        status="ok", message=f"已切换输出样式：{chosen}", target=chosen
    )


@router.post("/appearance/voice", response_model=OperationResult)
def update_voice(
    request: Request,
    enabled: bool = Query(...),
    project_root: str = "",
    confirm: bool = False,
) -> OperationResult:
    """Enable or disable persisted voice mode."""
    _require_confirm(confirm, "appearance voice update")
    root = resolve_project_root(request, project_root)
    state = set_voice_enabled(enabled)
    AuditLog(root).record(
        "appearance.set-voice", "on" if state else "off"
    )
    return OperationResult(
        status="ok",
        message=f"语音模式已{'开启' if state else '关闭'}",
        target="on" if state else "off",
    )


@router.put("/appearance/keybinding", response_model=OperationResult)
def upsert_keybinding(
    request: Request,
    key: str = Query(..., min_length=1, max_length=MAX_VALUE),
    action: str = Query(..., min_length=1, max_length=MAX_VALUE),
    project_root: str = "",
    confirm: bool = False,
) -> OperationResult:
    """Bind one keystroke to an action (validated before writing)."""
    _require_confirm(confirm, "appearance keybinding update")
    root = resolve_project_root(request, project_root)
    try:
        canonical, chosen = set_binding(key, action)
    except KeybindingsStoreError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    AuditLog(root).record("appearance.bind-key", canonical, summary={"action": chosen})
    return OperationResult(
        status="ok",
        message=f"已绑定 {canonical} → {chosen}",
        target=canonical,
    )


@router.delete("/appearance/keybinding", response_model=OperationResult)
def delete_keybinding(
    request: Request,
    key: str = Query(..., min_length=1, max_length=MAX_VALUE),
    project_root: str = "",
    confirm: bool = False,
) -> OperationResult:
    """Remove a user keybinding override (restores the default/disabled key)."""
    _require_confirm(confirm, "appearance keybinding removal")
    root = resolve_project_root(request, project_root)
    try:
        removed = remove_binding(key)
    except (KeybindingsStoreError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"keybinding not found: {key}")
    AuditLog(root).record("appearance.unbind-key", key)
    return OperationResult(
        status="ok", message=f"已移除按键绑定：{key}", target=key
    )


__all__ = ["router"]
