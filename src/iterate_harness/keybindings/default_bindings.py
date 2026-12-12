"""Default keybinding map and the actions a binding may target.

The map is keyed by normalized keystroke (``ctrl+l``) with a stable action id
as the value. Action ids are shared by the Textual app, the React terminal and
the ``ih appearance`` workbench, so a file that says ``"ctrl+x": "quit"`` has
one meaning everywhere it is supported.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KeybindingAction:
    """One bindable action and how each UI implements it."""

    id: str
    label: str
    description: str
    #: Textual ``Binding`` id (``App.set_keymap`` replaces its key).
    textual_binding: str | None = None
    #: Slash command the React terminal submits for this action.
    react_command: str | None = None
    #: Whether the React terminal can honour the action.
    react_supported: bool = False


ACTIONS: dict[str, KeybindingAction] = {
    action.id: action
    for action in (
        KeybindingAction(
            id="clear",
            label="清空会话",
            description="Clear the current transcript",
            textual_binding="clear_conversation",
            react_command="/clear",
            react_supported=True,
        ),
        KeybindingAction(
            id="refresh",
            label="刷新面板",
            description="Re-read sidebars from the runtime",
            textual_binding="refresh_sidebars",
        ),
        KeybindingAction(
            id="toggle_vim",
            label="切换 Vim 模式",
            description="Toggle Vim input mode",
            textual_binding="toggle_vim",
            react_command="/vim toggle",
            react_supported=True,
        ),
        KeybindingAction(
            id="toggle_voice",
            label="切换语音模式",
            description="Toggle persisted voice mode",
            textual_binding="toggle_voice",
            react_command="/voice toggle",
            react_supported=True,
        ),
        KeybindingAction(
            id="tasks",
            label="任务面板",
            description="Show background tasks",
            textual_binding="toggle_tasks",
            react_command="/tasks",
            react_supported=True,
        ),
        KeybindingAction(
            id="quit",
            label="退出会话",
            description="Exit the interactive session",
            textual_binding="quit_session",
            react_supported=True,
        ),
    )
}

#: Keys a UI consumes for safety/exit before custom bindings are considered.
#: Rebinding them is accepted (other UIs may differ) but reported as a warning
#: so the user is not surprised when Ctrl+C still interrupts.
RESERVED_KEYS: dict[str, str] = {
    "ctrl+c": "中断当前回合 / 退出（React 与 Textual 都保留）",
}

DEFAULT_KEYBINDINGS: dict[str, str] = {
    "ctrl+l": "clear",
    "ctrl+k": "toggle_vim",
    "ctrl+v": "toggle_voice",
    "ctrl+t": "tasks",
}


def supported_actions() -> list[KeybindingAction]:
    """Return the action catalogue in declaration order."""
    return list(ACTIONS.values())


__all__ = [
    "ACTIONS",
    "DEFAULT_KEYBINDINGS",
    "RESERVED_KEYS",
    "KeybindingAction",
    "supported_actions",
]
