"""Local-rules store + personalization workbench inventory.

Pins the recovery path for the store that is injected into every system
prompt: corrupt JSON must degrade (not raise), reads must not create the
directory, removal must regenerate ``rules.md``, and clear must also recover a
corrupt file. The inventory is the one model the CLI and WebUI share.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from iterate_harness.personalization import inventory as inventory_module
from iterate_harness.personalization import rules as rules_module
from iterate_harness.personalization.rules import (
    RulesStoreError,
    clear_facts,
    load_facts,
    load_facts_with_problem,
    load_local_rules,
    merge_facts,
    remove_fact,
    save_facts,
    save_local_rules,
)
from iterate_harness.personalization.session_hook import update_rules_from_session


@pytest.fixture(autouse=True)
def isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    store = tmp_path / "local_rules"
    monkeypatch.setattr(rules_module, "_RULES_DIR", store)
    monkeypatch.setattr(rules_module, "_RULES_FILE", store / "rules.md")
    monkeypatch.setattr(rules_module, "_FACTS_FILE", store / "facts.json")
    # Inventory imports the path helpers from rules, which read the module
    # globals above at call time; nothing else to patch.
    return store


def _fact(key: str, value: str, *, fact_type: str = "ip_address", confidence: float = 0.7) -> dict[str, object]:
    return {
        "key": key,
        "type": fact_type,
        "label": "服务器地址",
        "value": value,
        "confidence": confidence,
    }


def test_read_does_not_create_the_store(tmp_path: Path) -> None:
    store = tmp_path / "never-used"
    rules_module._RULES_DIR = store
    rules_module._RULES_FILE = store / "rules.md"
    rules_module._FACTS_FILE = store / "facts.json"

    assert load_facts() == {"facts": [], "last_updated": None}
    assert load_local_rules() == ""
    assert not store.exists()

    view = inventory_module.build_personalization_inventory()
    assert view["exists"] is False
    assert view["facts"] == []
    assert view["problems"] == []
    assert not store.exists()


def test_save_and_load_round_trip(isolated_store: Path) -> None:
    save_facts({"facts": [_fact("ip_address:10.0.0.1", "10.0.0.1")]})
    loaded = load_facts()
    facts = loaded["facts"]
    assert isinstance(facts, list) and len(facts) == 1
    assert facts[0]["key"] == "ip_address:10.0.0.1"
    assert loaded["last_updated"]

    save_local_rules("# Local Environment Rules\n\n- `10.0.0.1`")
    assert "10.0.0.1" in load_local_rules()


def test_corrupt_json_is_reported_not_raised(isolated_store: Path) -> None:
    isolated_store.mkdir(parents=True)
    (isolated_store / "facts.json").write_text("{not json", encoding="utf-8")

    data, problem = load_facts_with_problem()
    assert data == {"facts": [], "last_updated": None}
    assert problem is not None and "corrupt facts JSON" in problem

    view = inventory_module.build_personalization_inventory()
    kinds = [item["kind"] for item in view["problems"]]
    assert "facts_json" in kinds
    assert view["problems"][0]["remedy"]


def test_malformed_rows_are_skipped_and_deduplicated(isolated_store: Path) -> None:
    isolated_store.mkdir(parents=True)
    (isolated_store / "facts.json").write_text(
        json.dumps(
            {
                "facts": [
                    _fact("ip_address:10.0.0.1", "10.0.0.1"),
                    {"key": "", "value": "no-key"},
                    {"key": "x:y"},
                    "not-a-dict",
                    _fact("ip_address:10.0.0.1", "10.0.0.1", confidence=0.9),
                ]
            }
        ),
        encoding="utf-8",
    )
    data, problem = load_facts_with_problem()
    facts = data["facts"]
    assert isinstance(facts, list) and len(facts) == 1
    assert facts[0]["confidence"] == 0.9
    assert problem is not None and "skipped" in problem


def test_malformed_rows_are_not_reported_as_corrupt_json(isolated_store: Path) -> None:
    """A bad row must not tell the operator to delete every recoverable fact."""
    isolated_store.mkdir(parents=True)
    (isolated_store / "facts.json").write_text(
        json.dumps(
            {
                "facts": [
                    _fact("ip_address:10.0.0.1", "10.0.0.1"),
                    {"value": "row-without-a-key"},
                ]
            }
        ),
        encoding="utf-8",
    )

    view = inventory_module.build_personalization_inventory()
    kinds = [item["kind"] for item in view["problems"]]
    assert "facts_rows" in kinds
    assert "facts_json" not in kinds
    problem = next(item for item in view["problems"] if item["kind"] == "facts_rows")
    assert "skipped 1 malformed" in problem["detail"]
    assert "保留其余事实" in problem["remedy"]
    # The valid row is still visible and removable.
    assert [fact["key"] for fact in view["facts"]] == ["ip_address:10.0.0.1"]


def test_non_regular_facts_path_raises_typed_error_without_deleting_it(
    isolated_store: Path,
) -> None:
    """A directory named facts.json is a repair task, not a traceback."""
    (isolated_store / "facts.json").mkdir(parents=True)

    with pytest.raises(RulesStoreError) as excinfo:
        clear_facts()
    assert "not a regular file" in str(excinfo.value)
    assert "mv " in str(excinfo.value)
    assert (isolated_store / "facts.json").is_dir()

    with pytest.raises(RulesStoreError):
        remove_fact("ip_address:10.0.0.1")
    assert (isolated_store / "facts.json").is_dir()


def test_non_regular_rules_path_blocks_removal_before_any_write(
    isolated_store: Path,
) -> None:
    save_facts({"facts": [_fact("ip_address:10.0.0.1", "10.0.0.1")]})
    (isolated_store / "rules.md").mkdir()

    with pytest.raises(RulesStoreError) as excinfo:
        remove_fact("ip_address:10.0.0.1")
    assert "rules file" in str(excinfo.value)
    # The facts file is untouched: validation happens before the write.
    remaining = load_facts()["facts"]
    assert isinstance(remaining, list)
    assert [fact["key"] for fact in remaining] == ["ip_address:10.0.0.1"]
    assert (isolated_store / "rules.md").is_dir()


def test_session_hook_tolerates_a_non_regular_store(isolated_store: Path) -> None:
    """Store collisions must never break session teardown."""
    (isolated_store / "facts.json").mkdir(parents=True)

    class Message:
        def __init__(self, text: str) -> None:
            self.content = [{"text": text}]

    assert update_rules_from_session([Message("ssh deploy@10.1.2.3")]) == 0
    assert (isolated_store / "facts.json").is_dir()


def test_merge_facts_keeps_the_higher_confidence_value() -> None:
    existing = {"facts": [_fact("k", "old", confidence=0.4)]}
    merged = merge_facts(existing, [_fact("k", "new", confidence=0.8)])
    facts = merged["facts"]
    assert isinstance(facts, list)
    assert facts[0]["value"] == "new"


def test_remove_fact_regenerates_rules_and_unknown_is_false(isolated_store: Path) -> None:
    save_facts(
        {
            "facts": [
                _fact("ip_address:10.0.0.1", "10.0.0.1"),
                _fact("data_path:/data/x", "/data/x", fact_type="data_path"),
            ]
        }
    )
    # Regenerate rules once so there is something to compare against.
    update_rules_from_session([])  # no-op: keeps the store untouched
    save_local_rules("# Local Environment Rules\n\n- `10.0.0.1`\n- `/data/x`")

    assert remove_fact("ip_address:10.0.0.1") is True
    remaining = load_facts()["facts"]
    assert isinstance(remaining, list)
    assert [fact["key"] for fact in remaining] == ["data_path:/data/x"]
    assert "10.0.0.1" not in load_local_rules()
    assert "/data/x" in load_local_rules()

    assert remove_fact("ip_address:10.0.0.1") is False


def test_removing_the_last_fact_removes_the_rules_file(isolated_store: Path) -> None:
    save_facts({"facts": [_fact("ip_address:10.0.0.1", "10.0.0.1")]})
    save_local_rules("# Local Environment Rules\n\n- `10.0.0.1`")
    assert remove_fact("ip_address:10.0.0.1") is True
    assert not (isolated_store / "rules.md").exists()
    assert load_local_rules() == ""


def test_clear_facts_removes_both_files_and_recovers_corruption(isolated_store: Path) -> None:
    isolated_store.mkdir(parents=True)
    (isolated_store / "facts.json").write_text("{broken", encoding="utf-8")
    (isolated_store / "rules.md").write_text("stale", encoding="utf-8")

    assert clear_facts() == 0
    assert not (isolated_store / "facts.json").exists()
    assert not (isolated_store / "rules.md").exists()


def test_clear_facts_returns_the_removed_count(isolated_store: Path) -> None:
    save_facts({"facts": [_fact("a:1", "1"), _fact("b:2", "2")]})
    save_local_rules("rules")
    assert clear_facts() == 2


def test_inventory_reports_stale_rules(isolated_store: Path) -> None:
    save_facts({"facts": [_fact("ip_address:10.0.0.1", "10.0.0.1")]})
    save_local_rules("hand-edited text that does not match the facts")
    view = inventory_module.build_personalization_inventory()
    kinds = [item["kind"] for item in view["problems"]]
    assert "rules_stale" in kinds


def test_inventory_counts_types_and_injection(isolated_store: Path) -> None:
    save_facts(
        {
            "facts": [
                _fact("ip_address:10.0.0.1", "10.0.0.1"),
                _fact("data_path:/data/x", "/data/x", fact_type="data_path"),
                _fact("data_path:/data/y", "/data/y", fact_type="data_path"),
            ]
        }
    )
    save_local_rules("# Local Environment Rules\n\n- `10.0.0.1`")
    view = inventory_module.build_personalization_inventory()
    assert view["summary"]["count"] == 3
    assert view["summary"]["types"] == 2
    assert view["injected"] is True
    assert view["by_type"][0]["type"] == "data_path"
    assert view["by_type"][0]["count"] == 2
    assert "10.0.0.1" in view["rules"]


def test_markdown_export_escapes_pipes_and_keeps_the_rules_block(isolated_store: Path) -> None:
    save_facts({"facts": [_fact("k", "a|b")]})
    save_local_rules("# Rules\n\n- `a|b`")
    view = inventory_module.build_personalization_inventory()
    markdown = inventory_module.personalization_to_markdown(view)
    assert "a\\|b" in markdown
    assert "```markdown" in markdown


def test_render_summary_surfaces_problems_and_keys(isolated_store: Path) -> None:
    isolated_store.mkdir(parents=True)
    (isolated_store / "facts.json").write_text("{bad", encoding="utf-8")
    view = inventory_module.build_personalization_inventory()
    text = inventory_module.render_personalization_summary(view, show_rules=True)
    assert "需要处理的问题" in text
    assert "修复:" in text


def test_session_hook_extracts_and_persists(isolated_store: Path) -> None:
    class Message:
        def __init__(self, text: str) -> None:
            self.content = [{"text": text}]

    added = update_rules_from_session(
        [Message("ssh deploy@10.1.2.3 and conda activate ml-env")]
    )
    assert added >= 1
    facts = load_facts()["facts"]
    assert isinstance(facts, list)
    assert any(fact["type"] == "ssh_host" for fact in facts)
    assert "10.1.2.3" in load_local_rules()
