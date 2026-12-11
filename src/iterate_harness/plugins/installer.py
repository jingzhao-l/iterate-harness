"""Plugin installation helpers (``ih plugins install|remove``).

Installing a plugin used to mean knowing that user plugins live under
``~/.iterate-harness/plugins`` and copying a directory there by hand. These
helpers are the one write path: they validate the source manifest first, copy
into a temporary sibling and swap it into place so an interrupted install can
never leave a half-written plugin behind, and refuse destructive edge cases
(installing a directory onto itself, overwriting a symlink or a non-directory,
removing something that is not a plugin).
"""

from __future__ import annotations

import os
import shutil
import tempfile
import uuid
from pathlib import Path

from iterate_harness.plugins.loader import (
    _find_manifest,
    get_user_plugins_dir,
    read_plugin_manifest,
    resolve_user_plugins_dir,
)


def _resolve_user_plugin_dir(name: str) -> Path:
    """Resolve a user plugin name to a direct child of the plugin directory."""
    if not name or name != Path(name).name or "\\" in name:
        raise ValueError("invalid plugin name")

    plugins_dir = resolve_user_plugins_dir().resolve()
    path = (plugins_dir / name).resolve()
    if path.parent != plugins_dir:
        raise ValueError("invalid plugin name")
    return path


def install_plugin_from_path(source: str | Path, *, overwrite: bool = False) -> Path:
    """Install a plugin directory into the user plugin directory.

    Args:
        source: Directory containing ``plugin.json`` (or
            ``.claude-plugin/plugin.json``).
        overwrite: Replace an already-installed plugin of the same directory
            name. Without it an existing destination is an error, so a typo in
            the source path cannot silently replace a working plugin.

    Raises:
        ValueError: The source is not a directory, has no valid manifest, or
            is already the install destination.
        FileExistsError: The destination exists and ``overwrite`` is false.
    """
    src = Path(source).expanduser().resolve()
    if not src.is_dir():
        raise ValueError(f"plugin source is not a directory: {src}")
    manifest, problem, _ = read_plugin_manifest(src)
    if manifest is None:
        raise ValueError(f"not a valid plugin directory ({src}): {problem}")
    name = manifest.name
    if not name or name != Path(name).name or name in {".", ".."} or "\\" in name:
        raise ValueError(f"plugin manifest declares an invalid name: {name!r}")

    plugins_dir = get_user_plugins_dir().resolve()
    dest = plugins_dir / src.name
    if src == dest:
        raise ValueError(
            f"source is already the install destination ({dest}); "
            "pass the original plugin checkout instead"
        )
    if dest.is_symlink():
        raise ValueError(f"refusing to replace a symlink at {dest}")
    if dest.exists() and not dest.is_dir():
        raise ValueError(f"refusing to replace non-directory plugin destination: {dest}")
    if dest.exists() and not overwrite:
        raise FileExistsError(
            f"plugin already installed at {dest}; pass --force to replace it"
        )

    # Copy into a temporary sibling, then swap. An interrupted copy therefore
    # leaves either the old plugin or the new one, never a partial tree.
    staging = Path(tempfile.mkdtemp(prefix=".install-", dir=plugins_dir))
    backup: Path | None = None
    try:
        shutil.copytree(src, staging / "plugin", symlinks=False, dirs_exist_ok=False)
        staged = staging / "plugin"
        if dest.exists():
            backup = plugins_dir / f".{dest.name}.backup-{uuid.uuid4().hex[:8]}"
            os.replace(dest, backup)
        os.replace(staged, dest)
    except BaseException:
        if backup is not None and backup.exists() and not dest.exists():
            os.replace(backup, dest)
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        if backup is not None and backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
    return dest


def uninstall_plugin(name: str) -> bool:
    """Remove a user-installed plugin by manifest name or directory name.

    Returns ``False`` when nothing is installed under that name. Only direct
    children of the user plugin directory that actually contain a manifest are
    removed, so a mistyped name can never delete an unrelated directory.
    """
    path = _resolve_user_plugin_dir(name) if name not in {"", ".", ".."} else None
    if path is None or not path.exists():
        path = _installed_plugin_by_manifest_name(name)
    if path is None or not path.exists():
        return False
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"refusing to remove non-directory plugin path: {path}")
    if _find_manifest(path) is None:
        raise ValueError(
            f"{path} is not a plugin (no plugin.json); move the directory yourself"
        )
    shutil.rmtree(path)
    return True


def _installed_plugin_by_manifest_name(name: str) -> Path | None:
    """Find one installed plugin directory by the name in its manifest.

    ``ih plugins remove fixture`` should work even when the copied directory is
    called ``fixture-main`` — the name an operator sees in ``ih plugins`` is the
    manifest name. Two directories claiming the same name are ambiguous, so the
    caller gets a ValueError instead of a silent arbitrary deletion.
    """
    if not name or name != Path(name).name or "\\" in name:
        return None
    plugins_dir = resolve_user_plugins_dir()
    if not plugins_dir.is_dir():
        return None
    matches: list[Path] = []
    for child in sorted(plugins_dir.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        manifest, _, _ = read_plugin_manifest(child)
        if manifest is not None and manifest.name == name:
            matches.append(child)
    if len(matches) > 1:
        raise ValueError(
            f"multiple installed plugins declare the name {name!r}: "
            + ", ".join(str(path) for path in matches)
            + "; remove one by its directory name instead"
        )
    return matches[0] if matches else None
