"""Tests for the iterate checkpoint module (failure recovery)."""

from __future__ import annotations

import json
import os
from pathlib import Path

from iterate_harness.iterate.checkpoint import (
    checkpoint_path,
    clear_checkpoint,
    load_checkpoint,
    save_checkpoint,
)


def test_save_checkpoint_writes_atomic(tmp_path: Path):
    ckpt = save_checkpoint(
        tmp_path,
        round=3,
        new_findings=2,
        total_findings=7,
        per_dimension={"code_review": 4, "security": 3},
        converged=False,
        input_tokens=5000,
        output_tokens=12000,
        cost_usd=0.45,
        mode="dry-run",
    )
    assert ckpt.exists()
    assert ckpt.suffix == ".json"
    assert ckpt.parent.name == ".iterate"

    loaded = json.loads(ckpt.read_text(encoding="utf-8"))
    assert loaded["round"] == 3
    assert loaded["total_findings"] == 7
    assert loaded["per_dimension"]["code_review"] == 4
    assert loaded["converged"] is False
    assert loaded["cost_usd"] == 0.45
    assert loaded["mode"] == "dry-run"


def test_save_checkpoint_overwrites_previous(tmp_path: Path):
    save_checkpoint(tmp_path, round=1, new_findings=1, total_findings=2, per_dimension={}, converged=False, input_tokens=0, output_tokens=0, cost_usd=0.0, mode="dry-run")
    save_checkpoint(tmp_path, round=2, new_findings=1, total_findings=3, per_dimension={}, converged=False, input_tokens=0, output_tokens=0, cost_usd=0.0, mode="dry-run")

    loaded = load_checkpoint(tmp_path)
    assert loaded is not None
    assert loaded["round"] == 2
    assert loaded["total_findings"] == 3


def test_save_checkpoint_tmp_file_cleaned_on_success(tmp_path: Path):
    """No .json.tmp remnants after a successful save."""
    ckpt = save_checkpoint(tmp_path, round=1, new_findings=0, total_findings=0, per_dimension={}, converged=False, input_tokens=0, output_tokens=0, cost_usd=0.0, mode="dry-run")
    for f in ckpt.parent.iterdir():
        assert f.suffix != ".tmp"


def test_load_checkpoint_missing(tmp_path: Path):
    assert load_checkpoint(tmp_path) is None


def test_load_checkpoint_malformed(tmp_path: Path):
    path = checkpoint_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not valid json\n", encoding="utf-8")
    assert load_checkpoint(tmp_path) is None


def test_load_checkpoint_empty(tmp_path: Path):
    path = checkpoint_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    assert load_checkpoint(tmp_path) is None


def test_clear_checkpoint_removes_file(tmp_path: Path):
    save_checkpoint(tmp_path, round=1, new_findings=0, total_findings=0, per_dimension={}, converged=False, input_tokens=0, output_tokens=0, cost_usd=0.0, mode="dry-run")
    assert checkpoint_path(tmp_path).exists()
    clear_checkpoint(tmp_path)
    assert not checkpoint_path(tmp_path).exists()


def test_clear_checkpoint_does_not_error_when_missing(tmp_path: Path):
    clear_checkpoint(tmp_path)  # should not raise


def test_save_checkpoint_survives_unwritable_dir(tmp_path: Path):
    """Checkpoint must never raise when the dir is not writable."""
    readonly = tmp_path / "readonly"
    readonly.mkdir(parents=True)
    os.chmod(readonly, 0o555)
    try:
        save_checkpoint(readonly, round=1, new_findings=0, total_findings=0, per_dimension={}, converged=False, input_tokens=0, output_tokens=0, cost_usd=0.0, mode="dry-run")
        # Should not raise
    finally:
        os.chmod(readonly, 0o755)


def test_save_checkpoint_returns_none_when_write_fails(tmp_path: Path, monkeypatch):
    """A failed write returns None (contract: caller must not abort on it)."""

    def boom(*args, **kwargs):
        raise OSError("write denied")

    monkeypatch.setattr("iterate_harness.iterate.checkpoint.os.replace", boom)
    ckpt = save_checkpoint(
        tmp_path,
        round=1,
        new_findings=0,
        total_findings=0,
        per_dimension={},
        converged=False,
        input_tokens=0,
        output_tokens=0,
        cost_usd=0.0,
        mode="dry-run",
    )
    assert ckpt is None

def test_resolve_checkpoint_path_does_not_create_iterate_dir(tmp_path: Path):
    from iterate_harness.iterate.checkpoint import resolve_checkpoint_path

    path = resolve_checkpoint_path(tmp_path)
    assert path == tmp_path / ".iterate" / "checkpoint.json"
    assert not (tmp_path / ".iterate").exists()


def test_load_checkpoint_tolerates_non_utf8_directory_and_non_object(tmp_path: Path):
    target = tmp_path / ".iterate" / "checkpoint.json"
    target.parent.mkdir(parents=True)

    # Truncated multibyte UTF-8 sequence: used to raise UnicodeDecodeError.
    target.write_bytes(b'{"round": 1, "mode": "\xe4\xb8')
    assert load_checkpoint(tmp_path) is None

    # A JSON array / scalar is not a checkpoint object.
    target.write_text("[1, 2, 3]", encoding="utf-8")
    assert load_checkpoint(tmp_path) is None
    target.write_text("null", encoding="utf-8")
    assert load_checkpoint(tmp_path) is None

    # A directory at the checkpoint path is treated as missing, not raised.
    target.unlink()
    target.mkdir()
    try:
        assert load_checkpoint(tmp_path) is None
    finally:
        target.rmdir()


def test_summarize_last_run_survives_non_utf8_checkpoint(tmp_path: Path):
    from iterate_harness.iterate.last_state import summarize_last_run

    log_dir = tmp_path / ".iterate"
    log_dir.mkdir(parents=True)
    (log_dir / "checkpoint.json").write_bytes(b"\xff\xfe not utf8")
    entry = {"timestamp": "t0", "round": 1, "type": "review_result", "data": {"findings": []}}
    (log_dir / "decision-log.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")
    # Must not raise; a corrupt checkpoint simply contributes no state.
    summarize_last_run(str(tmp_path))
