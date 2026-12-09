"""CLI tests for ``ih personalization`` (local environment-rules workbench).

Pins the script-friendly contract: list/export are read-only, both destructive
commands require ``--yes`` (exit 2 otherwise), an unknown fact exits 1 with a
suggestion, and the JSON export is valid JSON.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from iterate_harness import cli
from iterate_harness.personalization import rules as rules_module
from iterate_harness.personalization.rules import save_facts, save_local_rules


@pytest.fixture(autouse=True)
def isolated_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    store = tmp_path / "local_rules"
    monkeypatch.setattr(rules_module, "_RULES_DIR", store)
    monkeypatch.setattr(rules_module, "_RULES_FILE", store / "rules.md")
    monkeypatch.setattr(rules_module, "_FACTS_FILE", store / "facts.json")
    monkeypatch.chdir(tmp_path)
    return store


def _seed() -> None:
    save_facts(
        {
            "facts": [
                {
                    "key": "ip_address:10.0.0.1",
                    "type": "ip_address",
                    "label": "服务器地址",
                    "value": "10.0.0.1",
                    "confidence": 0.7,
                }
            ]
        }
    )
    save_local_rules("# Local Environment Rules\n\n- `10.0.0.1`")


def invoke(*args: str):
    return CliRunner().invoke(cli.app, ["personalization", *args])


def test_list_empty_store_is_successful(isolated_store: Path) -> None:
    result = invoke("list")
    assert result.exit_code == 0, result.output
    assert "尚未学习到任何环境事实" in result.output
    assert not isolated_store.exists()


def test_list_shows_fact_and_key(isolated_store: Path) -> None:
    _seed()
    result = invoke("list")
    assert result.exit_code == 0, result.output
    assert "ip_address" in result.output
    assert "10.0.0.1" in result.output
    assert "key: ip_address:10.0.0.1" in result.output


def test_list_json_is_machine_readable(isolated_store: Path) -> None:
    _seed()
    result = invoke("list", "--json")
    assert result.exit_code == 0
    payload = json.loads(result.output)
    assert payload["summary"]["count"] == 1
    assert payload["facts"][0]["key"] == "ip_address:10.0.0.1"


def test_show_found_and_not_found(isolated_store: Path) -> None:
    _seed()
    found = invoke("show", "ip_address:10.0.0.1")
    assert found.exit_code == 0
    assert "10.0.0.1" in found.output

    missing = invoke("show", "ip_address:10.9.9.9")
    assert missing.exit_code == 1
    assert "未找到" in missing.output


def test_remove_requires_yes(isolated_store: Path) -> None:
    _seed()
    result = invoke("remove", "ip_address:10.0.0.1")
    assert result.exit_code == 2
    assert "--yes" in result.output
    # Still present.
    assert json.loads(invoke("list", "--json").output)["summary"]["count"] == 1


def test_remove_unknown_exits_1(isolated_store: Path) -> None:
    _seed()
    result = invoke("remove", "nope", "--yes")
    assert result.exit_code == 1
    assert "未找到" in result.output


def test_remove_deletes_and_rebuilds_rules(isolated_store: Path) -> None:
    _seed()
    result = invoke("remove", "ip_address:10.0.0.1", "--yes")
    assert result.exit_code == 0, result.output
    assert json.loads(invoke("list", "--json").output)["summary"]["count"] == 0
    assert not (isolated_store / "rules.md").exists()


def test_clear_requires_yes_then_clears(isolated_store: Path) -> None:
    _seed()
    refused = invoke("clear")
    assert refused.exit_code == 2
    assert "--yes" in refused.output

    cleared = invoke("clear", "--yes")
    assert cleared.exit_code == 0, cleared.output
    assert "已清空 1 条事实" in cleared.output
    assert not (isolated_store / "facts.json").exists()


def test_non_regular_store_reports_a_remedy_not_a_traceback(
    isolated_store: Path,
) -> None:
    """A directory named facts.json must be explainable from the CLI."""
    (isolated_store / "facts.json").mkdir(parents=True)

    removed = invoke("remove", "ip_address:10.0.0.1", "--yes")
    assert removed.exit_code == 1
    assert "无法删除事实" in removed.output
    assert "not a regular file" in removed.output
    assert "Traceback" not in removed.output
    assert (isolated_store / "facts.json").is_dir()

    cleared = invoke("clear", "--yes")
    assert cleared.exit_code == 1
    assert "无法清空事实" in cleared.output
    assert "Traceback" not in cleared.output
    assert (isolated_store / "facts.json").is_dir()


def test_list_classifies_malformed_rows_without_calling_them_corrupt(
    isolated_store: Path,
) -> None:
    isolated_store.mkdir(parents=True)
    (isolated_store / "facts.json").write_text(
        json.dumps({"facts": [{"value": "no-key"}]}), encoding="utf-8"
    )
    result = invoke("list")
    assert result.exit_code == 0, result.output
    assert "[facts_rows]" in result.output
    assert "[facts_json]" not in result.output


def test_export_json_to_stdout(isolated_store: Path) -> None:
    _seed()
    result = invoke("export", "--format", "json")
    assert result.exit_code == 0
    assert json.loads(result.output)["summary"]["count"] == 1


def test_export_markdown_to_file(isolated_store: Path, tmp_path: Path) -> None:
    _seed()
    target = tmp_path / "out.md"
    result = invoke("export", "--format", "md", "--output", str(target))
    assert result.exit_code == 0, result.output
    assert target.exists()
    assert "| ip_address |" in target.read_text(encoding="utf-8")


def test_export_rejects_unknown_format(isolated_store: Path) -> None:
    result = invoke("export", "--format", "xml")
    assert result.exit_code != 0
