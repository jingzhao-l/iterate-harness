"""Unit tests for the keybindings subsystem.

Covers the JSON parser (happy path + validation errors), the default-map
resolver (merge semantics), and the config-file loader (missing / valid /
invalid files), all against an isolated ``ITERATE_CONFIG_DIR``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iterate_harness.keybindings.default_bindings import ACTIONS, DEFAULT_KEYBINDINGS
from iterate_harness.keybindings.loader import (
    get_keybindings_path,
    keybindings_path,
    load_keybindings,
    scan_keybindings,
)
from iterate_harness.keybindings.parser import parse_keybindings
from iterate_harness.keybindings.resolver import resolve_keybindings
from iterate_harness.keybindings.store import (
    KeybindingsStoreError,
    remove_binding,
    set_binding,
)
from iterate_harness.keybindings.validation import (
    canonical_key,
    textual_keymap,
    validate_action,
    validate_key,
    validate_overrides,
)


@pytest.fixture(autouse=True)
def _isolated_config_dir(tmp_path: Path, monkeypatch):
    """Point the config dir at a temp dir so loader tests never touch ~."""
    monkeypatch.setenv("ITERATE_CONFIG_DIR", str(tmp_path))


# ---------------------------------------------------------------------------
# default_bindings
# ---------------------------------------------------------------------------


def test_default_bindings_contain_expected_map():
    assert DEFAULT_KEYBINDINGS == {
        "ctrl+l": "clear",
        "ctrl+k": "toggle_vim",
        "ctrl+v": "toggle_voice",
        "ctrl+t": "tasks",
    }


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------


def test_parse_valid_object():
    assert parse_keybindings('{"ctrl+x": "quit"}') == {"ctrl+x": "quit"}


def test_parse_empty_object():
    assert parse_keybindings("{}") == {}


def test_parse_preserves_multiple_entries():
    assert parse_keybindings('{"a": "1", "b": "2"}') == {"a": "1", "b": "2"}


def test_parse_rejects_non_object():
    with pytest.raises(ValueError, match="must be a JSON object"):
        parse_keybindings("[1, 2]")


def test_parse_rejects_non_string_value():
    with pytest.raises(ValueError, match="keys and values must be strings"):
        parse_keybindings('{"ctrl+x": 42}')


def test_parse_rejects_invalid_json():
    with pytest.raises(json.JSONDecodeError):
        parse_keybindings("not json at all")


# ---------------------------------------------------------------------------
# resolver
# ---------------------------------------------------------------------------


def test_resolve_returns_defaults_without_overrides():
    assert resolve_keybindings() == DEFAULT_KEYBINDINGS


def test_resolve_empty_overrides_returns_defaults():
    assert resolve_keybindings({}) == DEFAULT_KEYBINDINGS


def test_resolve_merges_overrides_over_defaults():
    resolved = resolve_keybindings({"ctrl+l": "other"})
    assert resolved["ctrl+l"] == "other"
    # Unrelated defaults survive the merge.
    assert resolved["ctrl+t"] == "tasks"


def test_resolve_does_not_mutate_shared_defaults():
    overrides = {"ctrl+l": "other"}
    resolve_keybindings(overrides)
    assert DEFAULT_KEYBINDINGS["ctrl+l"] == "clear"


# ---------------------------------------------------------------------------
# loader
# ---------------------------------------------------------------------------


def test_get_keybindings_path_uses_config_dir(tmp_path: Path):
    assert get_keybindings_path() == tmp_path / "keybindings.json"


def test_load_returns_defaults_when_no_file():
    assert load_keybindings() == DEFAULT_KEYBINDINGS


def test_load_merges_user_overrides(tmp_path: Path):
    (tmp_path / "keybindings.json").write_text(
        json.dumps({"ctrl+l": "quit"}),
        encoding="utf-8",
    )
    resolved = load_keybindings()
    assert resolved["ctrl+l"] == "quit"
    assert resolved["ctrl+t"] == "tasks"


def test_load_falls_back_on_invalid_file(tmp_path: Path):
    """A hand-edited keybindings.json must not crash runtime construction."""
    (tmp_path / "keybindings.json").write_text("[broken", encoding="utf-8")
    resolved = load_keybindings()
    assert resolved  # resolved defaults, no exception


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------


def test_canonical_key_normalizes_aliases_and_modifier_order():
    assert canonical_key("Control+Shift+P") == "ctrl+shift+p"
    assert canonical_key("shift+ctrl+p") == "ctrl+shift+p"
    assert canonical_key("cmd+enter") == "meta+enter"


def test_invalid_keys_and_actions_are_reported():
    assert validate_key("") is not None
    assert validate_key("ctrl+nope") is not None
    assert validate_key("ctrl+ctrl+p") is not None
    assert validate_action("nope") is not None
    assert validate_action("quit") is None


def test_validate_overrides_flags_unknown_action_and_reserved_key():
    problems = validate_overrides({"ctrl+x": "nope", "ctrl+c": "quit"})
    kinds = {problem["kind"] for problem in problems}
    assert kinds == {"keybinding_action", "keybinding_reserved"}


def test_textual_keymap_applies_real_binding_ids():
    keymap = textual_keymap({"ctrl+shift+p": "quit", "ctrl+l": "clear"})
    assert keymap["quit_session"] == "ctrl+shift+p"
    assert keymap["clear_conversation"] == "ctrl+l"
    # A default action moved away from its key must not keep its old chord.
    assert keymap["toggle_vim"] != "ctrl+k"
    assert "refresh_sidebars" not in keymap


def test_scan_reports_malformed_and_invalid_bindings(tmp_path: Path):
    (tmp_path / "keybindings.json").write_text(
        json.dumps({"ctrl+alt": "quit", "ctrl+x": "nope"}),
        encoding="utf-8",
    )
    scan = scan_keybindings()
    assert scan["exists"] is True
    assert {problem["kind"] for problem in scan["problems"]} == {
        "keybinding_key",
        "keybinding_action",
    }


def test_scan_is_read_only(tmp_path: Path):
    scan = scan_keybindings()
    assert scan["exists"] is False
    assert scan["bindings"] == DEFAULT_KEYBINDINGS
    assert not (tmp_path / "keybindings.json").exists()
    assert keybindings_path() == tmp_path / "keybindings.json"


# ---------------------------------------------------------------------------
# store
# ---------------------------------------------------------------------------


def test_store_writes_only_overrides_and_removes(tmp_path: Path):
    key, action = set_binding("ctrl+shift+p", "quit")
    assert (key, action) == ("ctrl+shift+p", "quit")
    stored = json.loads((tmp_path / "keybindings.json").read_text(encoding="utf-8"))
    assert stored == {"ctrl+shift+p": "quit"}

    assert remove_binding("ctrl+shift+p") is True
    assert json.loads((tmp_path / "keybindings.json").read_text(encoding="utf-8")) == {}
    assert remove_binding("ctrl+shift+p") is False


def test_store_refuses_invalid_binding(tmp_path: Path):
    with pytest.raises(KeybindingsStoreError):
        set_binding("ctrl+ctrl+p", "quit")
    with pytest.raises(KeybindingsStoreError):
        set_binding("ctrl+p", "nope")
    assert not (tmp_path / "keybindings.json").exists()


def test_every_default_action_is_in_the_catalogue():
    assert set(DEFAULT_KEYBINDINGS.values()).issubset(ACTIONS)
