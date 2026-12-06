"""Skills workbench: shadowing, encodings, read-only loading and CLI.

These tests pin the four defects the workbench was built to expose:

* a UTF-8 BOM or CRLF line endings silently erased every frontmatter field;
* read-only commands created ``.iterate-harness/plugins`` in the project;
* ``SkillRegistry.list_skills`` advertised definitions that no key reached;
* one unreadable plugin SKILL.md aborted the whole plugin's content.

They also pin the resolution rules the CLI and WebUI share, so the two
surfaces cannot disagree about which definition is effective.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from iterate_harness.cli import app as cli_app
from iterate_harness.config.settings import Settings
from iterate_harness.plugins.loader import get_user_plugins_dir, load_plugins
from iterate_harness.skills._frontmatter import parse_skill_metadata, split_frontmatter
from iterate_harness.skills.inventory import (
    build_skill_inventory,
    read_skill,
    suggest_skill_names,
)
from iterate_harness.skills.loader import (
    load_skills_from_dirs,
    load_user_skills,
)
from iterate_harness.skills.registry import SkillRegistry
from iterate_harness.skills.types import SkillDefinition


def _skill(
    name: str,
    command: str,
    *,
    source: str = "bundled",
    path: str | None = None,
    aliases: tuple[str, ...] = (),
    display: str | None = None,
) -> SkillDefinition:
    return SkillDefinition(
        name=name,
        description=f"{name} description",
        content=f"# {name}\n",
        source=source,
        path=path or f"/{source}/{command}/SKILL.md",
        base_dir=path,
        command_name=command,
        display_name=display,
        aliases=aliases,
    )


def _write_skill(root: Path, name: str, body: str, *, encoding: str = "utf-8") -> Path:
    target = root / name / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding=encoding)
    return target


# ---- frontmatter encodings ----


def test_split_frontmatter_handles_bom_and_crlf() -> None:
    content = (
        "\ufeff---\r\n"
        "name: Windows Skill\r\n"
        "description: Written by an editor that keeps CRLF\r\n"
        "---\r\n"
        "\r\n"
        "# Body\r\n"
    )
    metadata, body = split_frontmatter(content)
    assert metadata == {
        "name": "Windows Skill",
        "description": "Written by an editor that keeps CRLF",
    }
    assert body.lstrip().startswith("# Body")


def test_parse_skill_metadata_does_not_leak_frontmatter_into_description() -> None:
    content = "\ufeff---\r\nname: foo\r\ndescription: real description\r\n---\r\n\r\nBody\r\n"
    parsed = parse_skill_metadata("fallback", content)
    assert parsed["name"] == "foo"
    assert parsed["description"] == "real description"


def test_user_loader_parses_bom_crlf_skill(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    _write_skill(
        config / "skills",
        "windows",
        "\ufeff---\r\nname: Windows Skill\r\ndescription: CRLF safe\r\n---\r\n\r\nBody\r\n",
    )
    [skill] = load_user_skills()
    assert skill.name == "Windows Skill"
    assert skill.description == "CRLF safe"
    assert skill.command_name == "windows"


# ---- read-only loading (no directory side effects) ----


def test_load_skills_from_dirs_does_not_create_missing_dir(tmp_path: Path) -> None:
    missing = tmp_path / "skills"
    assert load_skills_from_dirs([missing]) == []
    assert not missing.exists()


def test_load_user_skills_does_not_create_skills_dir(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    assert load_user_skills() == []
    assert not (config / "skills").exists()


def test_load_plugins_does_not_create_project_plugin_dir(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    project = tmp_path / "repo"
    project.mkdir()
    load_plugins(Settings(), project)
    assert not (project / ".iterate-harness").exists()


def test_unreadable_plugin_skill_does_not_hide_the_rest(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    plugin_dir = get_user_plugins_dir() / "mixed"
    (plugin_dir / "skills" / "good").mkdir(parents=True)
    (plugin_dir / "skills" / "bad").mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps({"name": "mixed", "version": "1.0.0", "description": "mixed"}),
        encoding="utf-8",
    )
    (plugin_dir / "skills" / "good" / "SKILL.md").write_text(
        "---\nname: Good\ndescription: still loads\n---\n",
        encoding="utf-8",
    )
    (plugin_dir / "skills" / "bad" / "SKILL.md").write_bytes(b"\xff\xfe\x00broken")

    project = tmp_path / "repo"
    project.mkdir()
    [plugin] = [p for p in load_plugins(Settings(), project) if p.manifest.name == "mixed"]
    assert [skill.name for skill in plugin.skills] == ["Good"]


# ---- registry shadowing ----


def test_registry_hides_fully_shadowed_skill() -> None:
    bundled = _skill("review", "review")
    override = _skill("Review", "review", source="user", display="Review")
    registry = SkillRegistry()
    registry.register(bundled)
    registry.register(override)
    assert registry.list_skills() == [override]
    assert registry.get("review") is override
    assert registry.get("Review") is override


def test_registry_keeps_partially_shadowed_skill_reachable_by_alias() -> None:
    bundled = _skill("review", "review", aliases=("code-review",))
    override = _skill("Review", "review", source="user", display="Review")
    registry = SkillRegistry()
    registry.register(bundled)
    registry.register(override)
    # `code-review` still reaches the bundled definition, so it is not dead.
    assert set(registry.list_skills()) == {bundled, override}
    assert registry.get("code-review") is bundled


# ---- inventory ----


def test_inventory_reports_shadowing_and_conflicts(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    _write_skill(
        config / "skills",
        "review",
        "---\nname: Review\ndescription: My override\n---\n\nBody\n",
    )
    project = tmp_path / "repo"
    project.mkdir()

    inventory = build_skill_inventory(project)
    assert inventory["summary"]["available"] == inventory["summary"]["effective"] + 1
    assert inventory["summary"]["shadowed"] == 1
    names = [row["name"] for row in inventory["skills"]]
    assert "Review" in names
    assert "review" not in names
    [shadowed] = inventory["shadowed"]
    assert shadowed["shadowed_by"]["name"] == "Review"
    assert any(conflict["key"] == "review" for conflict in inventory["conflicts"])

    detail = read_skill(project, "review")
    assert detail is not None
    assert detail["effective"] is True
    assert detail["name"] == "Review"
    assert "My override" in detail["content"]

    assert "review" in suggest_skill_names(project, "reviw")


def test_inventory_reports_broken_frontmatter_and_unreadable_files(
    tmp_path: Path, monkeypatch
) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    _write_skill(config / "skills", "broken", "---\nname: [unterminated\n---\n")
    (config / "skills" / "binary").mkdir(parents=True)
    (config / "skills" / "binary" / "SKILL.md").write_bytes(b"\xff\xfe\x00")
    project = tmp_path / "repo"
    project.mkdir()

    inventory = build_skill_inventory(project)
    kinds = {(problem["name"], problem["kind"]) for problem in inventory["problems"]}
    assert ("broken", "frontmatter") in kinds
    assert ("binary", "unreadable") in kinds
    # The YAML-broken skill still loads under its directory name (the loader
    # falls back to body heuristics), while the binary file is skipped. The
    # report must name both: the fallback is precisely why a skill can "load"
    # yet behave nothing like its author intended.
    assert inventory["summary"]["effective"] == 10
    assert "broken" in {row["command_name"] for row in inventory["skills"]}


def test_inventory_content_is_bounded(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    _write_skill(config / "skills", "huge", "---\nname: Huge\ndescription: big\n---\n" + "x" * 500)
    project = tmp_path / "repo"
    project.mkdir()
    detail = read_skill(project, "huge")
    assert detail is not None
    assert detail["content"]
    assert detail["content_chars"] >= 500
    assert "content_truncated" in detail


def test_inventory_search_matches_body_text(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    _write_skill(
        config / "skills",
        "needle",
        "---\nname: Needle\ndescription: unrelated summary\n---\n\nthe secret word is xylophone\n",
    )
    project = tmp_path / "repo"
    project.mkdir()
    inventory = build_skill_inventory(project, query="xylophone")
    assert [row["name"] for row in inventory["skills"]] == ["Needle"]


# ---- CLI ----


def test_cli_skills_lists_and_json_round_trips(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    project = tmp_path / "repo"
    project.mkdir()
    plain = CliRunner().invoke(cli_app, ["skills", "--project-root", str(project)])
    assert plain.exit_code == 0
    assert "effective:" in plain.output
    assert "review" in plain.output

    as_json = CliRunner().invoke(
        cli_app, ["skills", "list", "--project-root", str(project), "--json"]
    )
    assert as_json.exit_code == 0
    payload = json.loads(as_json.output)
    assert payload["summary"]["effective"] == 9
    assert payload["summary"]["by_source"]["bundled"] == 9


def test_cli_skills_show_prints_content_and_suggests_typos(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    project = tmp_path / "repo"
    project.mkdir()
    shown = CliRunner().invoke(
        cli_app, ["skills", "show", "review", "--project-root", str(project), "--raw"]
    )
    assert shown.exit_code == 0
    assert shown.output.startswith("# review")

    missing = CliRunner().invoke(
        cli_app, ["skills", "show", "reviw", "--project-root", str(project)]
    )
    assert missing.exit_code == 1
    assert "Did you mean" in missing.output


def test_cli_skills_validate_fails_on_broken_file(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    _write_skill(config / "skills", "broken", "---\nname: [unterminated\n---\n")
    project = tmp_path / "repo"
    project.mkdir()
    healthy = CliRunner().invoke(
        cli_app, ["skills", "validate", "--project-root", str(project), "--json"]
    )
    assert healthy.exit_code == 1
    payload = json.loads(healthy.output)
    assert payload["ok"] is False
    assert any(problem["name"] == "broken" for problem in payload["problems"])


def test_skills_validate_is_clean_without_broken_files(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))
    project = tmp_path / "repo"
    project.mkdir()
    result = CliRunner().invoke(
        cli_app, ["skills", "validate", "--project-root", str(project), "--strict"]
    )
    assert result.exit_code == 0
    assert "OK" in result.output


# ---- YAML is not accidentally required by plugin loader only ----


def test_plugin_frontmatter_uses_shared_parser(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    plugin_dir = get_user_plugins_dir() / "bom-plugin"
    skill_dir = plugin_dir / "skills" / "windows"
    skill_dir.mkdir(parents=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps({"name": "bom-plugin", "version": "1.0.0", "description": "bom"}),
        encoding="utf-8",
    )
    (skill_dir / "SKILL.md").write_bytes(
        "\ufeff---\r\nname: Plugin Windows\r\ndescription: CRLF plugin\r\n---\r\n".encode("utf-8")
    )
    project = tmp_path / "repo"
    project.mkdir()
    [plugin] = [p for p in load_plugins(Settings(), project) if p.manifest.name == "bom-plugin"]
    [skill] = plugin.skills
    assert skill.name == "Plugin Windows"
    assert skill.description == "CRLF plugin"


def test_yaml_available_for_inventory_validation() -> None:
    # The inventory uses yaml.safe_load directly; guard against the import
    # disappearing while the parser is refactored.
    assert yaml.safe_load("a: 1") == {"a": 1}
