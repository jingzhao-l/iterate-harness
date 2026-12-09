"""Local rules file management.

The harness extracts environment facts from past sessions (SSH hosts, data
paths, API endpoints, ...) and injects the rendered rules into every system
prompt. Until the personalization workbench existed, those files lived in an
undocumented directory under ``~/.iterate-harness/local_rules`` and the only
way to correct a wrong fact was to find and hand-edit the JSON.

This module is the single writer/reader for that store:

- reads never create the directory (a read-only ``ih personalization list``
  must not leave a trace on a machine that never used the feature);
- writes are atomic (temp file + ``os.replace``) so a crash cannot leave a
  half-written ``facts.json`` that the next session fails to parse;
- read-modify-write sequences are serialised with the shared file lock, so two
  sessions ending at the same time cannot clobber each other's facts;
- corrupt JSON is reported as a problem instead of raising — a hand-edited
  facts file must not break session teardown or the workbench.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from iterate_harness.utils.file_lock import exclusive_file_lock
from iterate_harness.utils.fs import atomic_write_text, is_regular_file

from .extractor import facts_to_rules_markdown

log = logging.getLogger(__name__)

_RULES_DIR = Path("~/.iterate-harness/local_rules").expanduser()
_RULES_FILE = _RULES_DIR / "rules.md"
_FACTS_FILE = _RULES_DIR / "facts.json"


class RulesStoreError(RuntimeError):
    """A rules/facts path exists but cannot be used as a regular file.

    The workbench is a repair tool, so it must explain a filesystem collision
    instead of leaking ``IsADirectoryError``/``FileExistsError`` or deleting a
    directory that happens to be named ``rules.md``. Callers map this to a
    copyable remedy (CLI exit 1, HTTP 409) rather than a traceback.
    """


def rules_path() -> Path:
    """Return the rules markdown path (resolved at call time for tests)."""
    return _RULES_FILE


def facts_path() -> Path:
    """Return the facts JSON path (resolved at call time for tests)."""
    return _FACTS_FILE


def lock_path() -> Path:
    """Sidecar lock guarding the facts read-modify-write sequence."""
    return _RULES_DIR / ".rules.lock"


def _ensure_dir() -> None:
    if _RULES_DIR.exists() and not _RULES_DIR.is_dir():
        raise RulesStoreError(
            f"rules directory exists but is not a directory: {_RULES_DIR}. "
            f"Move it aside and retry; the store will not delete it."
        )
    _RULES_DIR.mkdir(parents=True, exist_ok=True)


def _ensure_regular_target(path: Path, label: str) -> None:
    """Refuse to overwrite/delete a non-regular file (directory, FIFO, ...)."""
    if (path.exists() or path.is_symlink()) and not is_regular_file(path):
        raise RulesStoreError(
            f"{label} exists but is not a regular file: {path}. "
            f"Move it aside first (for example `mv {path} {path}.bak`), then retry; "
            f"refusing to delete or overwrite it."
        )


def _ensure_store_paths_safe() -> None:
    """Validate both store paths before a destructive operation.

    Checking first keeps ``remove_fact``/``clear_facts`` from deleting one path
    and then failing on the other, which would leave a half-repaired store.
    """
    if _RULES_DIR.exists() and not _RULES_DIR.is_dir():
        raise RulesStoreError(
            f"rules directory exists but is not a directory: {_RULES_DIR}. "
            f"Move it aside and retry; the store will not delete it."
        )
    _ensure_regular_target(_FACTS_FILE, "facts file")
    _ensure_regular_target(_RULES_FILE, "rules file")


def _remove_regular_file(path: Path, label: str) -> None:
    """Unlink a regular file if present; raise for anything else."""
    if not (path.exists() or path.is_symlink()):
        return
    _ensure_regular_target(path, label)
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def load_local_rules() -> str:
    """Load the local rules markdown, or empty string if none exist.

    A missing, unreadable, non-regular (FIFO/device) or undecodable file is
    treated as "no rules": this value is injected into every prompt, so a
    filesystem oddity must degrade to no injection rather than hang or crash
    the runtime.
    """
    path = _RULES_FILE
    if not is_regular_file(path):
        return ""
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        log.warning("cannot read local rules %s: %s", path, exc)
        return ""


def save_local_rules(content: str) -> Path:
    """Write local rules markdown atomically."""
    _ensure_regular_target(_RULES_FILE, "rules file")
    _ensure_dir()
    atomic_write_text(_RULES_FILE, content.strip() + "\n")
    return _RULES_FILE


def _normalize_fact(raw: object) -> dict[str, object] | None:
    """Return one normalized fact, or ``None`` when the row is unusable.

    The facts file is user-editable and may have been written by an older
    build, so every field is coerced defensively. ``key`` is the stable
    identity used by the workbench's remove action; a row without one cannot
    be addressed and is dropped.
    """
    if not isinstance(raw, dict):
        return None
    key = raw.get("key")
    if not isinstance(key, str) or not key.strip():
        return None
    value = raw.get("value")
    if not isinstance(value, str) or not value.strip():
        return None
    fact_type = raw.get("type")
    label = raw.get("label")
    confidence_raw = raw.get("confidence")
    confidence = 0.0
    if isinstance(confidence_raw, (int, float)) and not isinstance(confidence_raw, bool):
        confidence = float(confidence_raw)
    elif isinstance(confidence_raw, str):
        try:
            confidence = float(confidence_raw)
        except ValueError:
            confidence = 0.0
    return {
        "key": key.strip(),
        "type": fact_type.strip() if isinstance(fact_type, str) and fact_type.strip() else "unknown",
        "label": label.strip() if isinstance(label, str) and label.strip() else "Environment fact",
        "value": value.strip(),
        "confidence": confidence,
    }


def _empty_facts() -> dict[str, object]:
    return {"facts": [], "last_updated": None}


def load_facts_with_problem() -> tuple[dict[str, object], str | None]:
    """Load facts plus a human-readable problem, never raising.

    The caller gets a usable (possibly empty) store either way. A corrupt file
    yields ``{"facts": [], "last_updated": None}`` and a problem string that
    the workbench surfaces with a remedy; session teardown can keep going.
    """
    path = _FACTS_FILE
    if not (path.exists() or path.is_symlink()):
        return _empty_facts(), None
    if not is_regular_file(path):
        return _empty_facts(), f"facts file is not a regular file: {path}"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return _empty_facts(), f"cannot read facts file: {exc}"
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return (
            _empty_facts(),
            f"corrupt facts JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}",
        )
    if not isinstance(parsed, dict):
        return _empty_facts(), "facts file must contain a JSON object"

    raw_facts = parsed.get("facts", [])
    if raw_facts is None:
        raw_facts = []
    if not isinstance(raw_facts, list):
        return _empty_facts(), "'facts' must be a JSON array"

    by_key: dict[str, dict[str, object]] = {}
    skipped = 0
    for item in raw_facts:
        fact = _normalize_fact(item)
        if fact is None:
            skipped += 1
            continue
        # Last duplicate wins, matching merge_facts' higher-confidence policy
        # is handled there; here we only need stable identity.
        by_key[str(fact["key"])] = fact

    last_updated = parsed.get("last_updated")
    data: dict[str, object] = {
        "facts": list(by_key.values()),
        "last_updated": last_updated if isinstance(last_updated, str) else None,
    }
    problem = f"skipped {skipped} malformed fact row(s)" if skipped else None
    return data, problem


def load_facts() -> dict[str, object]:
    """Load extracted facts as a dict (corrupt files degrade to empty)."""
    data, problem = load_facts_with_problem()
    if problem:
        log.warning("personalization facts problem: %s", problem)
    return data


def _fact_confidence(fact: dict[str, object]) -> float:
    """Extract a numeric confidence value from a fact, defaulting to 0."""
    value = fact.get("confidence")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    return 0.0


def save_facts(facts: dict[str, object]) -> None:
    """Persist extracted facts atomically."""
    _ensure_regular_target(_FACTS_FILE, "facts file")
    _ensure_dir()
    payload = dict(facts)
    payload["last_updated"] = datetime.now(timezone.utc).isoformat()
    atomic_write_text(
        _FACTS_FILE,
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
    )


def merge_facts(existing: dict[str, object], new_facts: list[dict[str, object]]) -> dict[str, object]:
    """Merge new facts into existing, deduplicating by key."""
    by_key: dict[str, dict[str, object]] = {}
    existing_facts = existing.get("facts", [])
    if isinstance(existing_facts, list):
        for existing_fact in existing_facts:
            if isinstance(existing_fact, dict):
                key = existing_fact.get("key")
                if isinstance(key, str):
                    by_key[key] = existing_fact
    for fact in new_facts:
        key = fact.get("key")
        if not isinstance(key, str) or not key:
            continue
        previous = by_key.get(key)
        if previous is None:
            by_key[key] = fact
        else:
            new_confidence = _fact_confidence(fact)
            old_confidence = _fact_confidence(previous)
            if new_confidence >= old_confidence:
                by_key[key] = fact
    return {"facts": list(by_key.values())}


def _write_rules_for(facts: list[dict[str, object]]) -> None:
    """Regenerate rules.md from facts, or remove it when nothing remains."""
    if facts:
        save_local_rules(facts_to_rules_markdown(facts))
        return
    _remove_regular_file(_RULES_FILE, "rules file")


def remove_fact(key: str) -> bool:
    """Remove one fact by its stable key and regenerate the rules markdown.

    Returns ``False`` when the key is unknown (so the CLI/API can answer 404
    instead of pretending the removal succeeded). Raises
    :class:`RulesStoreError` when the store is occupied by a non-regular file,
    because silently returning "not found" would hide the real repair step.
    """
    _ensure_store_paths_safe()
    with exclusive_file_lock(lock_path()):
        data, _problem = load_facts_with_problem()
        raw_facts = data.get("facts")
        facts = raw_facts if isinstance(raw_facts, list) else []
        kept = [fact for fact in facts if fact.get("key") != key]
        if len(kept) == len(facts):
            return False
        data["facts"] = kept
        save_facts(data)
        _write_rules_for(kept)
        return True


def clear_facts() -> int:
    """Delete every extracted fact and the rendered rules; return the count.

    Also removes a corrupt facts file, which is the recovery path when the
    JSON cannot be parsed. A path occupied by a directory (or another
    non-regular file) is refused with :class:`RulesStoreError` before anything
    is deleted, so a repair attempt cannot destroy unrelated data.
    """
    _ensure_store_paths_safe()
    with exclusive_file_lock(lock_path()):
        data, _problem = load_facts_with_problem()
        raw_facts = data.get("facts")
        count = len(raw_facts) if isinstance(raw_facts, list) else 0
        _remove_regular_file(_FACTS_FILE, "facts file")
        _remove_regular_file(_RULES_FILE, "rules file")
        return count


__all__ = [
    "RulesStoreError",
    "clear_facts",
    "facts_path",
    "load_facts",
    "load_facts_with_problem",
    "load_local_rules",
    "lock_path",
    "merge_facts",
    "remove_fact",
    "rules_path",
    "save_facts",
    "save_local_rules",
]
