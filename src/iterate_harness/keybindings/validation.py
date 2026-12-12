"""Keybinding validation and per-UI application.

``keybindings.json`` used to be parsed and copied into the UI state without
ever being checked or applied: a misspelled action or an impossible key was
accepted silently and did nothing. This module validates a mapping against the
action catalogue and converts it into the Textual keymap (the React terminal
parses the same resolved mapping directly).
"""

from __future__ import annotations

from .default_bindings import ACTIONS, DEFAULT_KEYBINDINGS, RESERVED_KEYS

#: Modifier aliases normalized to the short spelling Textual and the React
#: parser both understand.
_MODIFIERS: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "option": "alt",
    "opt": "alt",
    "shift": "shift",
    "meta": "meta",
    "cmd": "meta",
    "command": "meta",
    "super": "meta",
    "win": "meta",
}

_MODIFIER_ORDER = ("ctrl", "alt", "shift", "meta")

_NAMED_KEYS = {
    "enter",
    "return",
    "escape",
    "esc",
    "tab",
    "space",
    "backspace",
    "delete",
    "insert",
    "home",
    "end",
    "pageup",
    "pagedown",
    "up",
    "down",
    "left",
    "right",
}

#: Placeholder keys for actions the user unbound. Textual's keymap can only
#: replace a binding's key, not delete it; a unique, unreachable chord keeps an
#: old default from firing after it was moved to another action.
_DISABLED_KEYS = tuple(f"ctrl+alt+shift+f{number}" for number in range(24, 18, -1))


def normalize_key(key: str) -> str:
    """Normalize a keystroke to lower-case ``modifier+...`` form."""
    return key.strip().lower().replace(" ", "")


def canonical_key(key: str) -> str:
    """Return a canonical spelling, or raise ``ValueError`` when invalid."""
    normalized = normalize_key(key)
    if not normalized:
        raise ValueError("按键不能为空")
    parts = normalized.split("+")
    if any(part == "" for part in parts):
        raise ValueError(f"按键格式不合法：{key!r}")
    modifiers: list[str] = []
    for part in parts[:-1]:
        modifier = _MODIFIERS.get(part)
        if modifier is None:
            raise ValueError(f"未知修饰键 {part!r}（支持 ctrl/alt/shift/meta）")
        if modifier in modifiers:
            raise ValueError(f"修饰键重复：{part!r}")
        modifiers.append(modifier)
    base = parts[-1]
    if len(base) > 1 and base not in _NAMED_KEYS and not (
        base.startswith("f") and base[1:].isdigit() and 1 <= int(base[1:]) <= 24
    ):
        raise ValueError(f"未知按键名 {base!r}")
    ordered = [modifier for modifier in _MODIFIER_ORDER if modifier in modifiers]
    return "+".join([*ordered, base])


def validate_key(key: str) -> str | None:
    """Return an error message for *key*, or ``None`` when it is valid."""
    try:
        canonical_key(key)
    except ValueError as exc:
        return str(exc)
    return None


def validate_action(action: str) -> str | None:
    """Return an error message for *action*, or ``None`` when it is known."""
    if action not in ACTIONS:
        available = ", ".join(sorted(ACTIONS))
        return f"未知动作 {action!r}；可用动作：{available}"
    return None


def validate_overrides(overrides: dict[str, str]) -> list[dict[str, str]]:
    """Validate user overrides, returning JSON-ready problem rows."""
    problems: list[dict[str, str]] = []
    for key, action in overrides.items():
        key_error = validate_key(key)
        if key_error:
            problems.append(
                {
                    "kind": "keybinding_key",
                    "target": key,
                    "detail": key_error,
                    "remedy": "把按键改成 `ctrl+<字母>`、`alt+<字母>` 或功能键，"
                    "例如 `ctrl+shift+p`。",
                }
            )
            continue
        action_error = validate_action(action)
        if action_error:
            problems.append(
                {
                    "kind": "keybinding_action",
                    "target": key,
                    "detail": action_error,
                    "remedy": "运行 `ih appearance list --json` 查看动作目录，"
                    "或 `ih appearance bind "
                    f"{key} <action>` 修正。",
                }
            )
        canonical = canonical_key(key)
        if canonical in RESERVED_KEYS:
            problems.append(
                {
                    "kind": "keybinding_reserved",
                    "target": canonical,
                    "detail": f"{canonical} 被界面保留：{RESERVED_KEYS[canonical]}",
                    "remedy": "为自定义动作换一个按键；保留键在 React 与 Textual "
                    "中都会先被安全逻辑消费。",
                }
            )
    return problems


def textual_keymap(bindings: dict[str, str]) -> dict[str, str]:
    """Convert resolved keybindings into ``App.set_keymap`` input.

    An action that had a default key but no longer has one is disabled with an
    unreachable chord: without that, Textual would keep the old ``BINDINGS``
    key and the action it was moved to would collide with it. Actions that
    never had a config default (``quit`` / ``refresh``) are left out so
    Textual's own class bindings (``ctrl+d`` / ``ctrl+r``) keep working.
    """
    grouped: dict[str, list[str]] = {}
    for key, action in bindings.items():
        entry = ACTIONS.get(action)
        if entry is None or entry.textual_binding is None:
            continue
        if validate_key(key) is not None:
            continue
        grouped.setdefault(entry.textual_binding, []).append(canonical_key(key))

    configured_actions = set(DEFAULT_KEYBINDINGS.values())
    keymap: dict[str, str] = {}
    disabled_index = 0
    for entry in ACTIONS.values():
        if entry.textual_binding is None:
            continue
        keys = grouped.get(entry.textual_binding, [])
        if keys:
            keymap[entry.textual_binding] = ",".join(dict.fromkeys(keys))
        elif entry.id in configured_actions:
            keymap[entry.textual_binding] = _DISABLED_KEYS[
                disabled_index % len(_DISABLED_KEYS)
            ]
            disabled_index += 1
    return keymap


def action_support(action: str) -> list[str]:
    """Return the UIs that honour *action* (``textual`` and/or ``react``)."""
    entry = ACTIONS.get(action)
    if entry is None:
        return []
    supported: list[str] = []
    if entry.textual_binding is not None:
        supported.append("textual")
    if entry.react_supported:
        supported.append("react")
    return supported


def default_bindings_for(action: str) -> list[str]:
    """Return the default keys bound to *action*."""
    return [key for key, value in DEFAULT_KEYBINDINGS.items() if value == action]


__all__ = [
    "action_support",
    "canonical_key",
    "default_bindings_for",
    "normalize_key",
    "textual_keymap",
    "validate_action",
    "validate_key",
    "validate_overrides",
]
