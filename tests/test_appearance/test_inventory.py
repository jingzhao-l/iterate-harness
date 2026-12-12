"""Appearance & input inventory: read-only, actionable, shared by CLI/WebUI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iterate_harness.appearance.inventory import (
    appearance_to_markdown,
    build_appearance_inventory,
    render_appearance_summary,
)
from iterate_harness.appearance.store import (
    AppearanceStoreError,
    set_output_style,
    set_theme,
    set_voice_enabled,
)


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config))
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
    return config


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_inventory_is_read_only_and_reports_defaults(
    isolated_config: Path,
) -> None:
    inventory = build_appearance_inventory()
    assert inventory["exists"] is False
    assert inventory["active"] == {
        "theme": "default",
        "output_style": "default",
        "voice_mode": False,
    }
    assert inventory["summary"]["themes"] == 5
    assert inventory["summary"]["problems"] == 0
    assert not isolated_config.exists()


def test_inventory_reports_broken_custom_files(isolated_config: Path) -> None:
    _write(isolated_config / "themes" / "broken.json", "{ nope")
    _write(
        isolated_config / "themes" / "bad-name.json",
        json.dumps({"name": "actually-other"}),
    )
    _write(isolated_config / "output_styles" / "empty.md", "   \n")
    _write(isolated_config / "keybindings.json", json.dumps({"ctrl+nope": "quit"}))

    inventory = build_appearance_inventory()
    kinds = {(problem["section"], problem["kind"]) for problem in inventory["problems"]}
    assert ("themes", "theme_json") in kinds
    assert ("themes", "theme_name_mismatch") in kinds
    assert ("output_styles", "style_empty") in kinds
    assert ("keybindings", "keybinding_key") in kinds
    assert all(problem["remedy"] for problem in inventory["problems"])


def test_active_missing_theme_and_style_are_problems(isolated_config: Path) -> None:
    _write(
        isolated_config / "settings.json",
        json.dumps({"theme": "gone", "output_style": "gone"}),
    )
    inventory = build_appearance_inventory()
    kinds = {problem["kind"] for problem in inventory["problems"]}
    assert {"active_theme_missing", "active_style_missing"}.issubset(kinds)
    assert inventory["themes"]["active_valid"] is False
    assert inventory["output_styles"]["active_valid"] is False


def test_enabled_but_unavailable_voice_is_a_problem(
    isolated_config: Path,
) -> None:
    _write(isolated_config / "settings.json", json.dumps({"voice_mode": True}))
    inventory = build_appearance_inventory()
    assert inventory["voice"]["enabled"] is True
    assert inventory["voice"]["available"] is False
    assert any(
        problem["section"] == "voice" and problem["kind"] == "voice_unavailable"
        for problem in inventory["problems"]
    )


def test_invalid_settings_json_does_not_crash_or_quarantine(
    isolated_config: Path,
) -> None:
    _write(isolated_config / "settings.json", "{ broken")
    inventory = build_appearance_inventory()
    assert inventory["active"]["theme"] == "default"
    assert any(problem["kind"] == "settings_json" for problem in inventory["problems"])
    # A read-only inspector must not create a backup copy next to the file.
    assert not list(isolated_config.glob("settings.json.invalid-*"))


def test_renderers_expose_active_state_and_problems(isolated_config: Path) -> None:
    _write(isolated_config / "settings.json", json.dumps({"theme": "dark"}))
    _write(isolated_config / "themes" / "mine.json", json.dumps({"name": "mine"}))
    inventory = build_appearance_inventory()
    text = render_appearance_summary(inventory)
    markdown = appearance_to_markdown(inventory)
    assert "当前主题: dark" in text
    assert "mine" in text
    assert "| dark | builtin | 是 |" in markdown
    assert "## 按键" in markdown


def test_store_validates_names_and_persists(isolated_config: Path) -> None:
    with pytest.raises(AppearanceStoreError, match="未知主题"):
        set_theme("nope")
    with pytest.raises(AppearanceStoreError, match="未知输出样式"):
        set_output_style("nope")

    assert set_theme("cyberpunk") == "cyberpunk"
    assert set_output_style("compact") == "compact"
    assert set_voice_enabled(True) is True

    inventory = build_appearance_inventory()
    assert inventory["active"] == {
        "theme": "cyberpunk",
        "output_style": "compact",
        "voice_mode": True,
    }
