from __future__ import annotations

from iterate_harness.output_styles.loader import (
    load_output_styles,
    output_styles_dir,
    scan_output_styles,
)


def test_builtin_output_styles_include_compact(monkeypatch, tmp_path):
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path / "config"))

    styles = load_output_styles()
    builtin_names = {style.name for style in styles if style.source == "builtin"}

    assert {"default", "minimal", "compact"}.issubset(builtin_names)


def test_custom_output_style_is_loaded(monkeypatch, tmp_path):
    config_dir = tmp_path / "config"
    style_dir = config_dir / "output_styles"
    style_dir.mkdir(parents=True)
    (style_dir / "focus.md").write_text("Use focused output", encoding="utf-8")
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config_dir))

    styles = load_output_styles()
    custom = {style.name: style for style in styles if style.source == "user"}

    assert "focus" in custom
    assert custom["focus"].content == "Use focused output"


def test_custom_style_overrides_builtin_with_same_name(monkeypatch, tmp_path):
    config_dir = tmp_path / "config"
    style_dir = config_dir / "output_styles"
    style_dir.mkdir(parents=True)
    (style_dir / "compact.md").write_text("MY COMPACT", encoding="utf-8")
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config_dir))

    styles = load_output_styles()
    compact = [style for style in styles if style.name == "compact"]
    assert len(compact) == 1
    assert compact[0].source == "user"
    assert compact[0].content == "MY COMPACT"

    _, problems = scan_output_styles()
    assert any(problem["kind"] == "style_override" for problem in problems)


def test_scan_reports_unreadable_and_empty_files(monkeypatch, tmp_path):
    config_dir = tmp_path / "config"
    style_dir = config_dir / "output_styles"
    style_dir.mkdir(parents=True)
    (style_dir / "empty.md").write_text("  \n", encoding="utf-8")
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config_dir))

    _, problems = scan_output_styles()
    kinds = {problem["kind"] for problem in problems}
    assert "style_empty" in kinds


def test_scan_is_read_only(monkeypatch, tmp_path):
    config_dir = tmp_path / "config"
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(config_dir))
    styles, problems = scan_output_styles()
    assert {style.name for style in styles} == {"default", "minimal", "compact"}
    assert problems == []
    assert not config_dir.exists()
    assert output_styles_dir() == config_dir / "output_styles"
