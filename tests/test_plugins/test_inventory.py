"""Plugin workbench: discovery, blockers, contributions, shadows and filters.

Before ``ih plugins`` a plugin that failed to load, sat in a project directory
while ``allow_project_plugins`` was false, or silently shadowed a bundled skill
was invisible outside a debug log. These tests pin the inventory the CLI,
``ih doctor`` and the WebUI share, including the read-only guarantee: merely
building it never creates a plugin directory.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iterate_harness.config.settings import Settings
from iterate_harness.plugins.inventory import (
    build_plugin_inventory,
    get_plugin,
    render_plugin_inventory,
    suggest_plugin_names,
)
from iterate_harness.plugins.loader import discover_plugin_paths, resolve_user_plugins_dir


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    return config


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _manifest(root: Path, **overrides: object) -> Path:
    payload = {
        "name": "fixture",
        "version": "1.2.3",
        "description": "Fixture plugin",
        **overrides,
    }
    root.mkdir(parents=True, exist_ok=True)
    path = root / "plugin.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _skill(root: Path, directory: str, body: str = "# Skill\n") -> Path:
    target = root / "skills" / directory / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    return target


def _install_user_plugin(config_dir: Path, name: str = "fixture", **overrides: object) -> Path:
    directory = config_dir / "plugins" / name
    _manifest(directory, name=overrides.pop("manifest_name", name), **overrides)
    _skill(directory, "deploy", "# Deploy\nDeploy safely\n")
    return directory


def _project_plugin(project: Path, name: str = "project-plugin") -> Path:
    directory = project / ".iterate-harness" / "plugins" / name
    _manifest(directory, name=name)
    _skill(directory, "ship")
    return directory


def test_inventory_reports_enabled_user_plugin_and_contributions(config_dir: Path) -> None:
    plugin = _install_user_plugin(config_dir)
    (plugin / "commands" / "ops").mkdir(parents=True)
    (plugin / "commands" / "ops" / "restart.md").write_text(
        "---\ndescription: Restart the service\n---\n\nRestart it.\n", encoding="utf-8"
    )
    (plugin / "hooks.json").write_text(
        json.dumps({"session_start": [{"type": "command", "command": "printf start"}]}),
        encoding="utf-8",
    )
    (plugin / "mcp.json").write_text(
        json.dumps({"mcpServers": {"demo": {"type": "stdio", "command": "python"}}}),
        encoding="utf-8",
    )

    inventory = build_plugin_inventory(Settings(), config_dir.parent)

    [row] = inventory["plugins"]
    assert row["name"] == "fixture"
    assert row["directory"] == "fixture"
    assert row["source"] == "user"
    assert row["installed"] is True
    assert row["enabled"] is True
    assert row["enabled_reason"] == "按 manifest.enabled_by_default 启用"
    assert row["load_error"] == ""
    assert row["counts"]["skills"] == 1
    assert row["counts"]["commands"] == 1
    assert row["counts"]["hooks"] == 1
    assert row["counts"]["mcp_servers"] == 1
    assert row["problems"] == []
    assert inventory["summary"] == {
        "discovered": 1,
        "loaded": 1,
        "enabled": 1,
        "disabled": 0,
        "invalid": 0,
        "installed": 1,
        "skills": 1,
        "commands": 1,
        "agents": 0,
        "tools": 0,
        "hooks": 1,
        "mcp_servers": 1,
        "problems": 0,
        "warnings": 0,
    }
    # The user plugin root is the canonical search path and it exists now.
    user_path = inventory["search_paths"][0]
    assert user_path["source"] == "user"
    assert user_path["exists"] is True
    assert user_path["active"] is True


def test_project_plugin_blocked_by_default_is_visible(config_dir: Path, project: Path) -> None:
    _project_plugin(project)

    inventory = build_plugin_inventory(Settings(allow_project_plugins=False), project)

    [row] = inventory["plugins"]
    assert row["source"] == "project"
    assert row["enabled"] is False
    assert row["source_label"] == "项目（被设置禁用）"
    assert row["installed"] is False
    kinds = [problem["kind"] for problem in row["problems"]]
    assert "project_plugins_blocked" in kinds
    blocked = next(p for p in row["problems"] if p["kind"] == "project_plugins_blocked")
    assert blocked["severity"] == "warning"
    assert blocked["remedy"]
    assert inventory["allow_project_plugins"] is False
    assert inventory["search_paths"][1]["active"] is False
    assert "allow_project_plugins=false" in inventory["search_paths"][1]["note"]
    assert any("allow_project_plugins=false" in note for note in inventory["notes"])
    # A blocked plugin is a warning, not a hard error: `validate` without
    # --strict must still pass for a trusted user-level plugin set.
    assert inventory["problems"] == []
    assert inventory["summary"]["warnings"] >= 1


def test_project_plugin_loads_when_allowed(config_dir: Path, project: Path) -> None:
    _project_plugin(project)

    inventory = build_plugin_inventory(Settings(allow_project_plugins=True), project)

    [row] = inventory["plugins"]
    assert row["enabled"] is True
    assert row["source_label"] == "项目"
    assert row["problems"] == []
    assert inventory["summary"]["skills"] == 1


def test_invalid_manifest_is_reported_instead_of_silent(config_dir: Path) -> None:
    directory = config_dir / "plugins" / "broken"
    directory.mkdir(parents=True)
    (directory / "plugin.json").write_text("{ this is not json", encoding="utf-8")

    inventory = build_plugin_inventory(Settings(), config_dir.parent)

    [row] = inventory["plugins"]
    assert row["name"] == "broken"
    assert row["enabled"] is False
    assert row["load_error"]
    assert inventory["summary"]["invalid"] == 1
    [problem] = inventory["problems"]
    assert problem["kind"] == "invalid_manifest"
    assert problem["severity"] == "error"
    assert problem["path"].endswith("plugin.json")
    assert problem["remedy"]


def test_missing_name_manifest_is_invalid(config_dir: Path) -> None:
    directory = config_dir / "plugins" / "nameless"
    directory.mkdir(parents=True)
    (directory / "plugin.json").write_text(json.dumps({"version": "1.0.0"}), encoding="utf-8")

    inventory = build_plugin_inventory(Settings(), config_dir.parent)

    [row] = inventory["plugins"]
    assert row["load_error"]
    assert "name" in row["load_error"]
    assert inventory["problems"][0]["kind"] == "invalid_manifest"


def test_orphan_looking_plugin_is_a_warning_not_a_row(config_dir: Path, project: Path) -> None:
    orphan = project / ".iterate-harness" / "plugins" / "copied-too-deep"
    orphan.mkdir(parents=True)
    (orphan / "SKILL.md").write_text("# I look like a plugin\n", encoding="utf-8")

    inventory = build_plugin_inventory(Settings(allow_project_plugins=True), project)

    assert inventory["plugins"] == []
    [warning] = inventory["warnings"]
    assert warning["kind"] == "missing_manifest"
    assert warning["severity"] == "warning"
    assert "copied-too-deep" in warning["target"]
    assert any("缺少 plugin.json" in note for note in inventory["notes"])


def test_hidden_directory_without_manifest_is_ignored(config_dir: Path, project: Path) -> None:
    hidden = project / ".iterate-harness" / "plugins" / ".git"
    hidden.mkdir(parents=True)
    (hidden / "SKILL.md").write_text("# not a plugin\n", encoding="utf-8")

    inventory = build_plugin_inventory(Settings(allow_project_plugins=True), project)

    assert inventory["plugins"] == []
    assert inventory["warnings"] == []


def test_disabled_plugin_keeps_contributions_but_is_not_counted(config_dir: Path) -> None:
    _install_user_plugin(config_dir)

    inventory = build_plugin_inventory(
        Settings(enabled_plugins={"fixture": False}), config_dir.parent
    )

    [row] = inventory["plugins"]
    assert row["enabled"] is False
    assert row["enabled_reason"] == "由 settings.enabled_plugins 显式停用"
    assert row["counts"]["skills"] == 1
    assert inventory["summary"]["disabled"] == 1
    assert inventory["summary"]["skills"] == 0


def test_duplicate_manifest_names_warn_on_both_rows(config_dir: Path) -> None:
    _install_user_plugin(config_dir, "one", manifest_name="same")
    _install_user_plugin(config_dir, "two", manifest_name="same")

    inventory = build_plugin_inventory(Settings(), config_dir.parent)

    assert {row["name"] for row in inventory["plugins"]} == {"same"}
    for row in inventory["plugins"]:
        assert any(problem["kind"] == "duplicate_name" for problem in row["problems"])
    duplicates = [w for w in inventory["warnings"] if w["kind"] == "duplicate_name"]
    # The same warning object is attached to both rows; the top-level list is
    # deduplicated so a doctor/report reader sees it once.
    assert len(duplicates) == 1
    assert len(duplicates[0]["detail"]) > 0


def test_shadowed_bundled_skill_is_reported(config_dir: Path) -> None:
    plugin = _install_user_plugin(config_dir)
    _skill(plugin, "review", "---\ndescription: my review\n---\n\nOverride\n")

    inventory = build_plugin_inventory(Settings(), config_dir.parent)

    [row] = inventory["plugins"]
    [shadow] = row["shadowed_skills"]
    assert shadow["key"] == "review"
    assert shadow["kind"] == "bundled"
    assert "内置技能 review" in shadow["detail"]
    assert any(w["kind"] == "shadowed_skill" for w in inventory["warnings"])


def test_unreadable_skill_is_reported_and_good_skill_survives(config_dir: Path) -> None:
    plugin = _install_user_plugin(config_dir)
    broken = plugin / "skills" / "broken" / "SKILL.md"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"\xff\xfe\x00garbage")

    inventory = build_plugin_inventory(Settings(), config_dir.parent)

    [row] = inventory["plugins"]
    assert row["counts"]["skills"] == 1
    [problem] = [p for p in row["problems"] if p["kind"] == "unreadable_skill"]
    assert "UTF-8" in problem["detail"]
    assert problem["path"].endswith("broken/SKILL.md") or "broken" in problem["path"]


def test_invalid_hooks_and_mcp_json_are_reported(config_dir: Path) -> None:
    plugin = _install_user_plugin(config_dir)
    (plugin / "hooks.json").write_text("{ bad", encoding="utf-8")
    (plugin / "mcp.json").write_text("[not json", encoding="utf-8")

    inventory = build_plugin_inventory(Settings(), config_dir.parent)

    kinds = {problem["kind"] for problem in inventory["problems"]}
    assert kinds == {"invalid_hooks_json", "invalid_mcp_json"}


def test_enabled_plugin_without_any_contribution_warns(config_dir: Path) -> None:
    directory = config_dir / "plugins" / "empty"
    _manifest(directory, name="empty")

    inventory = build_plugin_inventory(Settings(), config_dir.parent)

    [row] = inventory["plugins"]
    assert row["enabled"] is True
    assert any(problem["kind"] == "no_contributions" for problem in row["problems"])
    assert any(w["kind"] == "no_contributions" for w in inventory["warnings"])


def test_query_and_source_filters_narrow_rows_but_keep_summary(config_dir: Path, project: Path) -> None:
    _install_user_plugin(config_dir, "alpha", manifest_name="alpha")
    _install_user_plugin(config_dir, "beta", manifest_name="beta")
    _project_plugin(project)

    settings = Settings(allow_project_plugins=True)
    inventory = build_plugin_inventory(settings, project, query="alpha", source="user")

    assert [row["name"] for row in inventory["plugins"]] == ["alpha"]
    assert inventory["summary"]["discovered"] == 3
    assert inventory["query"] == "alpha"
    assert inventory["source"] == "user"


def test_query_matches_contribution_names(config_dir: Path) -> None:
    _install_user_plugin(config_dir)

    inventory = build_plugin_inventory(Settings(), config_dir.parent, query="deploy")

    assert [row["name"] for row in inventory["plugins"]] == ["fixture"]


def test_source_invalid_selects_only_broken_manifests(config_dir: Path) -> None:
    _install_user_plugin(config_dir)
    broken = config_dir / "plugins" / "broken"
    broken.mkdir(parents=True)
    (broken / "plugin.json").write_text("{ bad", encoding="utf-8")

    inventory = build_plugin_inventory(Settings(), config_dir.parent, source="invalid")

    assert [row["name"] for row in inventory["plugins"]] == ["broken"]


def test_extra_roots_are_scanned_and_labelled(config_dir: Path, tmp_path: Path) -> None:
    extra = tmp_path / "shared-plugins"
    _manifest(extra / "shared", name="shared")
    _skill(extra / "shared", "shared-skill")

    inventory = build_plugin_inventory(
        Settings(), tmp_path, extra_roots=[extra]
    )

    [row] = inventory["plugins"]
    assert row["source"] == "extra"
    assert row["source_label"] == "额外目录"
    assert inventory["search_paths"][-1]["source"] == "extra"
    assert inventory["search_paths"][-1]["exists"] is True


def test_unreadable_project_plugin_root_is_a_problem(config_dir: Path, project: Path) -> None:
    plugins_root = project / ".iterate-harness" / "plugins"
    plugins_root.parent.mkdir(parents=True)
    plugins_root.write_text("not a directory", encoding="utf-8")

    inventory = build_plugin_inventory(Settings(allow_project_plugins=True), project)

    [problem] = inventory["problems"]
    assert problem["kind"] == "root_not_directory"
    assert inventory["plugins"] == []


def test_building_inventory_does_not_create_plugin_directories(config_dir: Path, project: Path) -> None:
    inventory = build_plugin_inventory(Settings(allow_project_plugins=False), project)

    assert inventory["plugins"] == []
    assert not resolve_user_plugins_dir().exists()
    assert not (project / ".iterate-harness" / "plugins").exists()
    # The read-only discovery path used by the runtime has the same guarantee.
    assert discover_plugin_paths(project) == []
    assert not resolve_user_plugins_dir().exists()
    assert not (project / ".iterate-harness" / "plugins").exists()


def test_no_plugins_produces_actionable_note(config_dir: Path, project: Path) -> None:
    inventory = build_plugin_inventory(Settings(), project)

    assert inventory["summary"]["discovered"] == 0
    assert any("ih plugins install" in note for note in inventory["notes"])


def test_get_plugin_accepts_directory_name_and_suggestions(config_dir: Path) -> None:
    directory = _install_user_plugin(config_dir, "install-dir", manifest_name="fixture")

    assert directory.name == "install-dir"
    assert get_plugin(Settings(), config_dir.parent, "fixture")["name"] == "fixture"
    assert get_plugin(Settings(), config_dir.parent, "install-dir")["name"] == "fixture"
    assert get_plugin(Settings(), config_dir.parent, "absent") is None

    assert "fixture" in suggest_plugin_names(Settings(), config_dir.parent, "fixtur")


def test_render_inventory_shows_summary_problems_and_limit(config_dir: Path) -> None:
    _install_user_plugin(config_dir, "one", manifest_name="one")
    broken = config_dir / "plugins" / "broken"
    broken.mkdir(parents=True)
    (broken / "plugin.json").write_text("{ bad", encoding="utf-8")

    inventory = build_plugin_inventory(Settings(), config_dir.parent)
    rendered = render_plugin_inventory(inventory)

    assert "Plugins —" in rendered
    assert "搜索路径:" in rendered
    assert "[invalid_manifest]" in rendered
    assert "修复:" in rendered

    limited = render_plugin_inventory(inventory, limit=1)
    assert "其余 1 个插件已省略" in limited
