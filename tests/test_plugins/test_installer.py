"""Plugin installer: validation, atomic replacement and safe removal.

The installer is the only write path for plugins. These tests pin the guards
that keep a typo from replacing a working plugin, a failed copy from leaving a
half-written tree, and removal from touching anything that is not an installed
plugin directory.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iterate_harness.plugins.installer import install_plugin_from_path, uninstall_plugin
from iterate_harness.plugins.loader import get_user_plugins_dir


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    return config


def _plugin(root: Path, name: str = "fixture", **overrides: object) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    payload = {"name": name, "version": "1.0.0", **overrides}
    (root / "plugin.json").write_text(json.dumps(payload), encoding="utf-8")
    skill = root / "skills" / "deploy" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("# Deploy\n", encoding="utf-8")
    return root


def test_install_copies_plugin_into_user_directory(config_dir: Path, tmp_path: Path) -> None:
    source = _plugin(tmp_path / "checkout" / "fixture-main", name="fixture")

    installed = install_plugin_from_path(source)

    assert installed == get_user_plugins_dir() / "fixture-main"
    assert (installed / "plugin.json").is_file()
    assert (installed / "skills" / "deploy" / "SKILL.md").is_file()
    # No staging or backup leftovers.
    assert sorted(path.name for path in get_user_plugins_dir().iterdir()) == ["fixture-main"]


def test_install_rejects_non_directory(config_dir: Path, tmp_path: Path) -> None:
    source = tmp_path / "plugin.json"
    source.write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError, match="not a directory"):
        install_plugin_from_path(source)
    assert not (config_dir / "plugins").exists()


def test_install_rejects_directory_without_manifest(config_dir: Path, tmp_path: Path) -> None:
    source = tmp_path / "not-a-plugin"
    source.mkdir()
    (source / "README.md").write_text("hello", encoding="utf-8")

    with pytest.raises(ValueError, match="not a valid plugin"):
        install_plugin_from_path(source)


def test_install_rejects_invalid_manifest(config_dir: Path, tmp_path: Path) -> None:
    source = tmp_path / "broken"
    source.mkdir()
    (source / "plugin.json").write_text("{ bad", encoding="utf-8")

    with pytest.raises(ValueError, match="not a valid plugin"):
        install_plugin_from_path(source)
    assert not (get_user_plugins_dir() / "broken").exists()


def test_install_rejects_invalid_manifest_name(config_dir: Path, tmp_path: Path) -> None:
    source = _plugin(tmp_path / "evil", name="../escape")

    with pytest.raises(ValueError, match="invalid name"):
        install_plugin_from_path(source)


def test_install_refuses_existing_destination_without_force(config_dir: Path, tmp_path: Path) -> None:
    first = _plugin(tmp_path / "first" / "fixture", name="fixture")
    install_plugin_from_path(first)

    second = _plugin(tmp_path / "second" / "fixture", name="fixture", version="2.0.0")
    with pytest.raises(FileExistsError, match="--force"):
        install_plugin_from_path(second)

    manifest = json.loads(
        (get_user_plugins_dir() / "fixture" / "plugin.json").read_text(encoding="utf-8")
    )
    assert manifest["version"] == "1.0.0"


def test_install_force_replaces_whole_tree(config_dir: Path, tmp_path: Path) -> None:
    first = _plugin(tmp_path / "first" / "fixture", name="fixture", version="1.0.0")
    (first / "stale.txt").write_text("old", encoding="utf-8")
    install_plugin_from_path(first)

    second = _plugin(tmp_path / "second" / "fixture", name="fixture", version="2.0.0")
    installed = install_plugin_from_path(second, overwrite=True)

    manifest = json.loads((installed / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "2.0.0"
    # Replacement is a swap, not a merge: files removed from the source vanish.
    assert not (installed / "stale.txt").exists()
    assert sorted(path.name for path in get_user_plugins_dir().iterdir()) == ["fixture"]


def test_install_refuses_to_install_onto_itself(config_dir: Path, tmp_path: Path) -> None:
    source = _plugin(get_user_plugins_dir() / "fixture", name="fixture")

    with pytest.raises(ValueError, match="already the install destination"):
        install_plugin_from_path(source)


def test_install_refuses_symlink_destination(config_dir: Path, tmp_path: Path) -> None:
    get_user_plugins_dir()
    outside = _plugin(tmp_path / "outside", name="fixture")
    (get_user_plugins_dir() / "fixture").symlink_to(outside, target_is_directory=True)
    source = _plugin(tmp_path / "source" / "fixture", name="fixture")

    with pytest.raises(ValueError, match="symlink"):
        install_plugin_from_path(source)
    # The symlink target is untouched.
    assert (outside / "plugin.json").is_file()


def test_uninstall_by_directory_name(config_dir: Path, tmp_path: Path) -> None:
    source = _plugin(tmp_path / "fixture-main", name="fixture")
    installed = install_plugin_from_path(source)

    assert uninstall_plugin("fixture-main") is True
    assert not installed.exists()


def test_uninstall_by_manifest_name(config_dir: Path, tmp_path: Path) -> None:
    source = _plugin(tmp_path / "checkout" / "fixture-main", name="fixture")
    installed = install_plugin_from_path(source)

    assert uninstall_plugin("fixture") is True
    assert not installed.exists()


def test_uninstall_unknown_returns_false(config_dir: Path) -> None:
    assert uninstall_plugin("absent") is False


def test_uninstall_refuses_plain_directory(config_dir: Path) -> None:
    plain = get_user_plugins_dir() / "notes"
    plain.mkdir()
    (plain / "todo.txt").write_text("keep me", encoding="utf-8")

    with pytest.raises(ValueError, match="not a plugin"):
        uninstall_plugin("notes")
    assert plain.exists()


def test_uninstall_refuses_path_traversal(config_dir: Path, tmp_path: Path) -> None:
    outside = _plugin(tmp_path / "outside", name="outside")

    with pytest.raises(ValueError, match="invalid plugin name"):
        uninstall_plugin("../outside")
    assert outside.exists()


def test_uninstall_refuses_ambiguous_manifest_name(config_dir: Path, tmp_path: Path) -> None:
    first = _plugin(tmp_path / "first" / "one", name="same")
    second = _plugin(tmp_path / "second" / "two", name="same")
    install_plugin_from_path(first)
    install_plugin_from_path(second)

    with pytest.raises(ValueError, match="multiple installed plugins"):
        uninstall_plugin("same")
    assert (get_user_plugins_dir() / "one").exists()
    assert (get_user_plugins_dir() / "two").exists()
