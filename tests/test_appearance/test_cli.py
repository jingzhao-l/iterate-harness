"""CLI tests for ``ih appearance`` (themes / styles / keys / voice)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from iterate_harness.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    return config


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_list_json_is_renderable_and_read_only(isolated_config: Path) -> None:
    result = runner.invoke(app, ["appearance", "list", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["summary"]["themes"] == 5
    assert payload["active"]["theme"] == "default"
    assert payload["problems"] == []
    # The CLI bootstrap may create the config directory itself, but a read
    # must not create settings, keybindings or theme files.
    assert not (isolated_config / "settings.json").exists()
    assert not (isolated_config / "keybindings.json").exists()
    assert not (isolated_config / "themes").exists()


def test_set_theme_and_voice_persist(isolated_config: Path) -> None:
    result = runner.invoke(app, ["appearance", "set", "theme", "dark"])
    assert result.exit_code == 0, result.output
    assert "dark" in result.output
    settings = json.loads((isolated_config / "settings.json").read_text(encoding="utf-8"))
    assert settings["theme"] == "dark"

    result = runner.invoke(app, ["appearance", "set", "voice", "on"])
    assert result.exit_code == 0, result.output
    settings = json.loads((isolated_config / "settings.json").read_text(encoding="utf-8"))
    assert settings["voice_mode"] is True


def test_set_rejects_unknown_theme_and_section(isolated_config: Path) -> None:
    result = runner.invoke(app, ["appearance", "set", "theme", "not-a-theme"])
    assert result.exit_code == 1
    assert "无法更新外观设置" in result.output

    result = runner.invoke(app, ["appearance", "set", "nonsense", "x"])
    assert result.exit_code != 0


def test_bind_and_unbind_roundtrip(isolated_config: Path) -> None:
    result = runner.invoke(app, ["appearance", "bind", "ctrl+shift+p", "quit"])
    assert result.exit_code == 0, result.output
    stored = json.loads((isolated_config / "keybindings.json").read_text(encoding="utf-8"))
    assert stored == {"ctrl+shift+p": "quit"}

    result = runner.invoke(app, ["appearance", "unbind", "ctrl+shift+p"])
    assert result.exit_code == 0, result.output
    stored = json.loads((isolated_config / "keybindings.json").read_text(encoding="utf-8"))
    assert stored == {}

    result = runner.invoke(app, ["appearance", "unbind", "ctrl+shift+p"])
    assert result.exit_code == 1


def test_bind_rejects_unknown_action(isolated_config: Path) -> None:
    result = runner.invoke(app, ["appearance", "bind", "ctrl+shift+p", "explode"])
    assert result.exit_code == 1
    assert "无法绑定按键" in result.output
    assert not (isolated_config / "keybindings.json").exists()


def test_validate_reports_problems_and_exits_nonzero(isolated_config: Path) -> None:
    clean = runner.invoke(app, ["appearance", "validate"])
    assert clean.exit_code == 0
    assert "没有发现问题" in clean.output

    _write(isolated_config / "themes" / "broken.json", "{ nope")
    broken = runner.invoke(app, ["appearance", "validate"])
    assert broken.exit_code == 1
    assert "theme_json" in broken.output

    as_json = runner.invoke(app, ["appearance", "validate", "--json"])
    assert as_json.exit_code == 1
    problems = json.loads(as_json.output)
    assert problems[0]["section"] == "themes"


def test_export_markdown_and_file(isolated_config: Path, tmp_path: Path) -> None:
    result = runner.invoke(app, ["appearance", "export", "--format", "md"])
    assert result.exit_code == 0, result.output
    assert "外观与输入" in result.output

    target = tmp_path / "appearance.md"
    result = runner.invoke(
        app,
        ["appearance", "export", "--format", "markdown", "--output", str(target)],
    )
    assert result.exit_code == 0, result.output
    assert target.read_text(encoding="utf-8").startswith("#")
