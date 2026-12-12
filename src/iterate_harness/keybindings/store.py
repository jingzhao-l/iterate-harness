"""Write-side helpers for ``keybindings.json``.

Only user overrides are stored, never the resolved defaults: rewriting the
whole map would pin today's defaults into the file and prevent future versions
from improving them. Writes are atomic and validation happens before touching
the file.
"""

from __future__ import annotations

import json
from pathlib import Path

from iterate_harness.keybindings.loader import get_keybindings_path, scan_keybindings
from iterate_harness.keybindings.validation import (
    canonical_key,
    validate_action,
    validate_key,
)
from iterate_harness.utils.fs import atomic_write_text


class KeybindingsStoreError(RuntimeError):
    """A keybinding write was refused because the target state is invalid."""


def load_overrides() -> dict[str, str]:
    """Return the raw user overrides (empty when absent or malformed)."""
    return dict(scan_keybindings()["overrides"])


def save_overrides(overrides: dict[str, str]) -> Path:
    """Validate and atomically persist *overrides*."""
    problems = [
        problem
        for problem in (
            {
                "kind": "keybinding_key",
                "target": key,
                "detail": validate_key(key) or "",
            }
            for key in overrides
        )
        if problem["detail"]
    ]
    problems.extend(
        {
            "kind": "keybinding_action",
            "target": key,
            "detail": validate_action(action) or "",
        }
        for key, action in overrides.items()
        if validate_action(action)
    )
    if problems:
        detail = "; ".join(f"{item['target']}: {item['detail']}" for item in problems)
        raise KeybindingsStoreError(detail)

    path = get_keybindings_path()
    normalized: dict[str, str] = {}
    for key, action in overrides.items():
        normalized[canonical_key(key)] = action
    atomic_write_text(path, json.dumps(normalized, ensure_ascii=False, indent=2) + "\n")
    return path


def set_binding(key: str, action: str) -> tuple[str, str]:
    """Bind one key to *action* and return the canonical ``(key, action)``."""
    key_error = validate_key(key)
    if key_error:
        raise KeybindingsStoreError(key_error)
    action_error = validate_action(action)
    if action_error:
        raise KeybindingsStoreError(action_error)
    canonical = canonical_key(key)
    overrides = load_overrides()
    overrides[canonical] = action
    save_overrides(overrides)
    return canonical, action


def remove_binding(key: str) -> bool:
    """Remove one user override; return whether anything was removed."""
    canonical = canonical_key(key)
    overrides = load_overrides()
    if canonical not in overrides:
        return False
    del overrides[canonical]
    save_overrides(overrides)
    return True


__all__ = [
    "KeybindingsStoreError",
    "load_overrides",
    "remove_binding",
    "save_overrides",
    "set_binding",
]
