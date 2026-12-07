"""Structured iterate personalization data (9 categories, per-project).

Python port of the iterate skill's ``PersonalizationData`` model. Unlike the
upstream IterateHarness personalization framework (10 flat regex facts, global
storage — design §11.3.2 finding #12), iterate personalization is:

- **structured**: 7 structured categories + 2 free-text categories
- **project-scoped**: stored under ``~/.iterate-harness/iterate/<cwd-sha>/``
- **config-bridged**: the ``known_intentional`` list is ALSO surfaced to
  ``iterate.config.yaml`` semantics (personalization overrides are merged by
  the user, not silently).

Storage is JSON (atomic write via temp file + rename); corrupt files are
replaced by defaults on load rather than crashing the harness.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml  # type: ignore[import-untyped]  # PyYAML ships no stubs in this env

from iterate_harness.utils.fs import atomic_write_text

from .types import KnownIntentional

log = logging.getLogger(__name__)

PERSONALIZATION_FILENAME = "personalization.json"

#: Config file name for the project-level iterate.config.yaml.
CONFIG_FILENAME = "iterate.config.yaml"

#: The 9 category keys (7 structured + 2 free text).
STRUCTURED_CATEGORIES = (
    "known_intentional",
    "code_style_preferences",
    "naming_conventions",
    "preferred_libraries",
    "validation_preferences",
    "risk_tolerances",
    "review_focus_areas",
)
FREE_TEXT_CATEGORIES = ("project_quirks", "communication_preferences")


@dataclass
class PersonalizationData:
    """All 9 categories of iterate personalization for one project."""

    # Structured categories.
    known_intentional: list[KnownIntentional] = field(default_factory=list)
    code_style_preferences: dict[str, str] = field(default_factory=dict)
    naming_conventions: dict[str, str] = field(default_factory=dict)
    preferred_libraries: dict[str, str] = field(default_factory=dict)
    validation_preferences: dict[str, str] = field(default_factory=dict)
    risk_tolerances: dict[str, str] = field(default_factory=dict)
    review_focus_areas: list[str] = field(default_factory=list)
    # Free-text categories.
    project_quirks: str = ""
    communication_preferences: str = ""

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["known_intentional"] = [
            {
                "file": k.file,
                "dimension": k.dimension,
                "reason": k.reason,
                "line": k.line,
            }
            for k in self.known_intentional
        ]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, object] | None) -> PersonalizationData:
        if not isinstance(data, dict):
            return cls()
        known_raw = data.get("known_intentional")
        known = [
            KnownIntentional(
                file=str(item.get("file", "")),
                dimension=str(item.get("dimension", "")),
                reason=str(item.get("reason", "")),
                # bool is a subclass of int; YAML `line: true` must not be
                # accepted as a "line 1" anchor.
                line=_int_line(item.get("line")),
            )
            for item in (known_raw if isinstance(known_raw, list) else [])
            if isinstance(item, dict)
        ]
        focus_raw = data.get("review_focus_areas")
        focus = (
            [x for x in focus_raw if isinstance(x, str) and x.strip()]
            if isinstance(focus_raw, list)
            else []
        )

        def _mapping(key: str) -> dict[str, str]:
            raw = data.get(key)
            if not isinstance(raw, dict):
                return {}
            return {str(k): str(v) for k, v in raw.items() if str(k).strip()}

        return cls(
            known_intentional=known,
            code_style_preferences=_mapping("code_style_preferences"),
            naming_conventions=_mapping("naming_conventions"),
            preferred_libraries=_mapping("preferred_libraries"),
            validation_preferences=_mapping("validation_preferences"),
            risk_tolerances=_mapping("risk_tolerances"),
            review_focus_areas=focus,
            project_quirks=str(data.get("project_quirks") or ""),
            communication_preferences=str(data.get("communication_preferences") or ""),
        )


def _int_line(value: object) -> int | None:
    """Coerce a known-intentional ``line`` field to an int, or ``None``.

    ``bool`` is a subclass of ``int`` in Python, so ``line: true`` (common in
    YAML configs) must NOT be accepted as a "line 1" anchor — it would silently
    change which lines the review filter treats as known-intentional.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _default_base_dir() -> Path:
    """Harness-level ``iterate.data_dir`` setting, else the historical default."""
    from .settings import personalization_base_dir  # noqa: PLC0415 - avoids an import cycle

    configured = personalization_base_dir()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".iterate-harness" / "iterate"


def resolve_storage_dir(base_dir: str | Path | None, project_root: str | Path) -> Path:
    """Resolve the per-project storage directory WITHOUT creating it.

    Read paths (``load`` / the personalization workbench / ``ih capabilities``)
    must not leave a directory behind on a machine that never wrote
    personalization data. Callers that intend to write use :func:`storage_dir`
    or create the parent themselves.
    """
    root = Path(base_dir).expanduser() if base_dir else _default_base_dir()
    digest = hashlib.sha1(str(Path(project_root).resolve()).encode("utf-8")).hexdigest()[:12]
    return root / f"{Path(project_root).resolve().name}-{digest}"


def storage_dir(base_dir: str | Path | None, project_root: str | Path) -> Path:
    """Resolve the per-project storage directory and create it.

    An explicit ``base_dir`` wins; when it is unset the harness-level
    ``iterate.data_dir`` setting relocates every project's personalization
    data before the ``~/.iterate-harness/iterate`` default applies. Use
    :func:`resolve_storage_dir` for read-only callers.
    """
    directory = resolve_storage_dir(base_dir, project_root)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def save(base_dir: str | Path | None, project_root: str | Path, data: PersonalizationData) -> Path:
    """Persist personalization JSON atomically (temp file + rename)."""
    target = resolve_storage_dir(base_dir, project_root) / PERSONALIZATION_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    # Process-unique temp name (mkstemp) avoids concurrent writers clobbering
    # each other's fixed ".json.tmp"; os.replace keeps the swap atomic.
    fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=target.name, suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            json.dump(data.to_dict(), tmp, ensure_ascii=False, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def load(base_dir: str | Path | None, project_root: str | Path) -> PersonalizationData:
    """Load personalization for a project; corrupt data falls back to empty."""
    target = resolve_storage_dir(base_dir, project_root) / PERSONALIZATION_FILENAME
    if not target.exists():
        return PersonalizationData()
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.warning("corrupt personalization file %s — resetting to empty", target)
        return PersonalizationData()
    return PersonalizationData.from_dict(parsed if isinstance(parsed, dict) else None)


def known_intentional_of(base_dir: str | Path | None, project_root: str | Path) -> list[KnownIntentional]:
    """Convenience: just the known_intentional list for review filtering."""
    return load(base_dir, project_root).known_intentional


# ---------------------------------------------------------------------------
# Config bridge (#8: known_intentional "apply this round")
# ---------------------------------------------------------------------------

#: Marker written into iterate.config.yaml when the bridge auto-merges the
#: triage results, so a human can tell machine-added entries from their own.
CONFIG_BRIDGE_MARKER = "managed-by-iterate-triage"


def _known_key(entry: KnownIntentional) -> tuple[str, str, int | None]:
    """Stable dedupe key for a known_intentional entry."""
    return (entry.file, entry.dimension, entry.line)


def _known_to_dict(entry: KnownIntentional) -> dict[str, object]:
    """Serialize one known_intentional entry to its config shape."""
    out: dict[str, object] = {
        "file": entry.file,
        "dimension": entry.dimension,
        "reason": entry.reason,
    }
    if entry.line is not None:
        out["line"] = entry.line
    return out


def _parse_config_known(raw: object) -> list[KnownIntentional]:
    """Defensive parse of config ``personalization.known_intentional``."""
    entries: list[KnownIntentional] = []
    if not isinstance(raw, list):
        return entries
    for item in raw:
        if not isinstance(item, dict):
            continue
        line = _int_line(item.get("line"))
        entries.append(
            KnownIntentional(
                file=str(item.get("file", "")),
                dimension=str(item.get("dimension", "")),
                reason=str(item.get("reason", "")),
                line=line,
            )
        )
    return entries


def sync_known_intentional_to_config(
    project_root: str | Path,
    entries: list[KnownIntentional],
) -> dict[str, object]:
    """Merge new known_intentional entries into ``iterate.config.yaml``.

    The triage tool persists ignores to the per-project ``personalization.json``
    (:func:`save`), which the review loop already reads in real time — so the
    filter takes effect from the very next round. What is missing without this
    bridge is project visibility: entries stay in the harness's private JSON
    and never land in the checked-in ``iterate.config.yaml``. This function
    merges the given entries into ``personalization.known_intentional`` of the
    project config (deduped, preserving any hand-written entries), writes the
    file back atomically, and reports what changed.

    Never raises: a missing/unreadable config or a broken yaml leaves the
    file untouched and returns a report explaining why.

    Returns a report dict:
    ``{"added": [...], "already": n, "config": path-or-None, "reason": str?}``
    """
    report: dict[str, object] = {"added": [], "already": 0, "config": None}
    config_path = Path(project_root) / CONFIG_FILENAME
    if not entries:
        report["already"] = 0
        return report

    try:
        raw = config_path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw)
    except OSError:
        report["reason"] = "no iterate.config.yaml (create one to persist)"
        return report
    except Exception as exc:  # yaml.YAMLError and friends
        report["reason"] = f"config not readable: {exc}"
        return report
    if not isinstance(data, dict):
        report["reason"] = "config root is not a mapping"
        return report

    personalization = data.get("personalization")
    if personalization is None:
        personalization = {}
    if not isinstance(personalization, dict):
        report["reason"] = "config personalization is not a mapping"
        return report

    existing = _parse_config_known(personalization.get("known_intentional"))
    seen = {_known_key(k) for k in existing}
    added: list[KnownIntentional] = []
    for entry in entries:
        if _known_key(entry) in seen:
            continue
        existing.append(entry)
        seen.add(_known_key(entry))
        added.append(entry)

    if not added:
        report["already"] = len(existing)
        return report

    personalization["known_intentional"] = [_known_to_dict(k) for k in existing]
    data["personalization"] = personalization
    try:
        content = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        # ``config_path.with_suffix(".yaml.tmp")`` produced one *fixed* temp
        # name, so two concurrent writers raced on it and a crash mid-write
        # left ``iterate.config.yaml.tmp`` behind. The atomic writer uses a
        # unique sibling and ``os.replace``s it into place.
        atomic_write_text(config_path, content, encoding="utf-8")
    except Exception as exc:
        report["reason"] = f"failed to write config: {exc}"
        report["added"] = []
        return report

    report["added"] = [_known_to_dict(k) for k in added]
    report["already"] = len(existing) - len(added)
    report["config"] = str(config_path)
    return report


def remove_known_intentional_from_config(
    project_root: str | Path,
    entries: list[KnownIntentional],
    *,
    reason_prefix: str | None = None,
) -> dict[str, object]:
    """Remove matching ``known_intentional`` entries from ``iterate.config.yaml``.

    This is the undo half of :func:`sync_known_intentional_to_config`: a
    permanent triage ignore that was bridged into the checked-in config must
    be removed there too, or the engine keeps filtering the finding after the
    operator restored it.

    ``reason_prefix`` narrows removal to machine-added entries (the triage
    marker), so a hand-written entry with the same key is never deleted.
    Never raises: a missing/unreadable config leaves it untouched and returns
    a report explaining why.

    Returns ``{"removed": [...], "config": path-or-None, "reason": str?}``.
    """
    report: dict[str, object] = {"removed": [], "config": None}
    config_path = Path(project_root) / CONFIG_FILENAME
    keys = {_known_key(entry) for entry in entries}
    if not keys:
        return report

    try:
        raw = config_path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw)
    except OSError:
        report["reason"] = "no iterate.config.yaml (create one to persist)"
        return report
    except Exception as exc:  # yaml.YAMLError and friends
        report["reason"] = f"config not readable: {exc}"
        return report
    if not isinstance(data, dict):
        report["reason"] = "config root is not a mapping"
        return report

    section = data.get("personalization")
    if not isinstance(section, dict):
        report["reason"] = "config personalization is not a mapping"
        return report

    existing = _parse_config_known(section.get("known_intentional"))
    kept: list[KnownIntentional] = []
    removed: list[KnownIntentional] = []
    for entry in existing:
        if _known_key(entry) in keys and (
            reason_prefix is None or entry.reason.startswith(reason_prefix)
        ):
            removed.append(entry)
            continue
        kept.append(entry)

    if not removed:
        return report

    if kept:
        section["known_intentional"] = [_known_to_dict(k) for k in kept]
        data["personalization"] = section
    else:
        section.pop("known_intentional", None)
        if section:
            data["personalization"] = section
        else:
            data.pop("personalization", None)
    try:
        content = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        atomic_write_text(config_path, content, encoding="utf-8")
    except Exception as exc:
        report["reason"] = f"failed to write config: {exc}"
        return report

    report["removed"] = [_known_to_dict(k) for k in removed]
    report["config"] = str(config_path)
    return report
