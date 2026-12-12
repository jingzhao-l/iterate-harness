"""Load and diagnose keybindings from config.

The runtime loader stays tolerant (a hand-edited file can never crash a
session) but now returns diagnostics: a malformed file, an unknown action and
an invalid key are visible in ``ih appearance`` / ``ih doctor`` instead of
silently leaving the default map in place.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from iterate_harness.config.paths import get_config_dir, resolve_config_dir
from iterate_harness.keybindings.parser import parse_keybindings
from iterate_harness.keybindings.resolver import resolve_keybindings
from iterate_harness.keybindings.validation import validate_overrides

log = logging.getLogger(__name__)


def keybindings_path() -> Path:
    """Return the user keybindings path **without creating its directory**."""
    return resolve_config_dir() / "keybindings.json"


def get_keybindings_path() -> Path:
    """Return (and create) the keybindings path for writers."""
    return get_config_dir() / "keybindings.json"


def _problem(kind: str, target: str, detail: str, remedy: str) -> dict[str, str]:
    return {"kind": kind, "target": target, "detail": detail, "remedy": remedy}


def scan_keybindings() -> dict[str, Any]:
    """Read and validate ``keybindings.json`` without mutating anything.

    Returns a JSON-ready scan shared by the CLI, WebUI and doctor. ``bindings``
    is always a usable resolved map (defaults on any failure); ``overrides`` is
    the raw user map, useful for editing the file back without losing entries.
    """
    path = keybindings_path()
    overrides: dict[str, str] = {}
    problems: list[dict[str, str]] = []
    malformed = False

    if path.exists() or path.is_symlink():
        if not path.is_file():
            malformed = True
            problems.append(
                _problem(
                    "keybindings_file",
                    str(path),
                    f"按键配置文件不是普通文件：{path}",
                    f"先把 {path} 移走（例如 `mv {path} {path}.bak`），"
                    "再运行 `ih appearance list`；内置默认按键不受影响。",
                )
            )
        else:
            try:
                text = path.read_text(encoding="utf-8")
                overrides = parse_keybindings(text)
            except (OSError, UnicodeDecodeError) as exc:
                malformed = True
                problems.append(
                    _problem(
                        "keybindings_io",
                        str(path),
                        f"无法读取按键配置：{exc}",
                        f"确认 {path} 是 UTF-8 文本且可读，然后重试。",
                    )
                )
            except (ValueError, json.JSONDecodeError) as exc:
                malformed = True
                problems.append(
                    _problem(
                        "keybindings_json",
                        str(path),
                        f"按键配置不是合法的 JSON 对象：{exc}",
                        f"修复 {path}：它应形如 "
                        '`{"ctrl+shift+p": "quit"}`，然后运行 '
                        "`ih appearance validate`。",
                    )
                )

    problems.extend(validate_overrides(overrides))
    bindings = resolve_keybindings(overrides)
    return {
        "path": str(path),
        "exists": path.exists(),
        "overrides": dict(overrides),
        "bindings": bindings,
        "problems": problems,
        "malformed": malformed,
    }


def load_keybindings() -> dict[str, str]:
    """Load and merge keybindings, falling back to defaults on bad input."""
    scan = scan_keybindings()
    if scan["malformed"]:
        log.warning("Ignoring malformed keybindings at %s", scan["path"])
    return dict(scan["bindings"])


__all__ = [
    "get_keybindings_path",
    "keybindings_path",
    "load_keybindings",
    "scan_keybindings",
]
