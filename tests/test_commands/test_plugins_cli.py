"""CLI surface for the plugin workbench (``ih plugins ...``).

Pins the exit codes CI depends on: ``validate`` fails on a broken manifest and
(with ``--strict``) on a warning, while normal listing stays informational.
Install/remove are exercised end-to-end against an isolated config directory.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from iterate_harness.cli import app


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    monkeypatch.setenv("ITERATE_DATA_DIR", str(tmp_path / "data"))
    return config


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    return root


def _plugin(root: Path, name: str = "fixture", **overrides: object) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    payload = {"name": name, "version": "1.0.0", **overrides}
    (root / "plugin.json").write_text(json.dumps(payload), encoding="utf-8")
    return root


def _install(config_dir: Path, name: str = "fixture") -> Path:
    return _plugin(config_dir / "plugins" / name, name=name)


def _run(*args: str, project: Path | None = None):
    argv = ["plugins", *args]
    if project is not None:
        argv.extend(["--project-root", str(project)])
    return CliRunner().invoke(app, argv, env={"NO_COLOR": "1", "COLUMNS": "200"})


def test_bare_plugins_prints_summary(config_dir: Path, project: Path) -> None:
    _install(config_dir)

    result = _run(project=project)

    assert result.exit_code == 0
    assert "Plugins —" in result.output
    assert "搜索路径:" in result.output
    assert "fixture" in result.output


def test_list_json_is_parseable_and_keeps_global_summary(
    config_dir: Path, project: Path
) -> None:
    _install(config_dir, "alpha")
    _install(config_dir, "beta")

    result = _run("list", "--json", "--query", "alpha", project=project)

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert [row["name"] for row in payload["plugins"]] == ["alpha"]
    assert payload["summary"]["discovered"] == 2


def test_validate_healthy_exits_zero(config_dir: Path, project: Path) -> None:
    _install(config_dir)

    result = _run("validate", project=project)

    assert result.exit_code == 0
    assert "OK: 1 enabled plugin(s), no problems" in result.output


def test_validate_invalid_manifest_exits_one(config_dir: Path, project: Path) -> None:
    broken = config_dir / "plugins" / "broken"
    broken.mkdir(parents=True)
    (broken / "plugin.json").write_text("{ bad", encoding="utf-8")

    result = _run("validate", "--json", project=project)

    assert result.exit_code == 1
    payload = json.loads(result.output)
    assert payload["ok"] is False
    assert payload["problems"][0]["kind"] == "invalid_manifest"


def test_validate_strict_fails_on_warning(config_dir: Path, project: Path) -> None:
    orphan = project / ".iterate-harness" / "plugins" / "orphan"
    orphan.mkdir(parents=True)
    (orphan / "SKILL.md").write_text("# orphan\n", encoding="utf-8")

    relaxed = _run("validate", project=project)
    strict = _run("validate", "--strict", project=project)

    assert relaxed.exit_code == 0
    assert "warning(s) ignored" in relaxed.output
    assert strict.exit_code == 1
    assert "[warning]" in strict.output


def test_show_plugin_and_unknown_suggestion(config_dir: Path, project: Path) -> None:
    _install(config_dir)

    found = _run("show", "fixture", project=project)
    missing = _run("show", "fixtur", project=project)

    assert found.exit_code == 0
    assert "enabled: True" in found.output
    assert "manifest:" in found.output
    assert missing.exit_code == 1
    assert "plugin not found: fixtur" in missing.output


def test_show_json_is_one_record(config_dir: Path, project: Path) -> None:
    _install(config_dir)

    result = _run("show", "fixture", "--json", project=project)

    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["name"] == "fixture"
    assert payload["directory"] == "fixture"


def test_install_list_remove_round_trip(config_dir: Path, tmp_path: Path, project: Path) -> None:
    source = _plugin(tmp_path / "checkout" / "fixture-main", name="fixture")

    installed = _run("install", str(source))
    assert installed.exit_code == 0
    assert "Installed plugin:" in installed.output
    assert (config_dir / "plugins" / "fixture-main" / "plugin.json").is_file()
    listed = _run("list", "--json", project=project)
    removed = _run("remove", "fixture", "--yes")
    after = _run("list", "--json", project=project)

    assert json.loads(listed.output)["summary"]["installed"] == 1
    assert removed.exit_code == 0
    assert "Removed plugin: fixture" in removed.output
    assert not (config_dir / "plugins" / "fixture-main").exists()
    assert json.loads(after.output)["summary"]["installed"] == 0


def test_install_twice_requires_force(config_dir: Path, tmp_path: Path) -> None:
    source = _plugin(tmp_path / "source" / "fixture", name="fixture")

    first = _run("install", str(source))
    second = _run("install", str(source))
    forced = _run("install", str(source), "--force")

    assert first.exit_code == 0
    assert second.exit_code == 1
    assert "--force" in second.output
    assert forced.exit_code == 0


def test_install_invalid_source_exits_one(config_dir: Path, tmp_path: Path) -> None:
    source = tmp_path / "not-a-plugin"
    source.mkdir()

    result = _run("install", str(source))

    assert result.exit_code == 1
    assert "not a valid plugin" in result.output


def test_remove_requires_yes_when_non_interactive(config_dir: Path) -> None:
    _install(config_dir)

    result = _run("remove", "fixture")

    assert result.exit_code == 1
    assert "requires --yes" in result.output
    assert (config_dir / "plugins" / "fixture").exists()


def test_remove_unknown_exits_one(config_dir: Path) -> None:
    result = _run("remove", "absent", "--yes")

    assert result.exit_code == 1
    assert "not installed: absent" in result.output
