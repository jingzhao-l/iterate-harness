"""Shared YAML frontmatter parsing for SKILL.md files."""

from __future__ import annotations

import logging
from typing import Any

import yaml  # type: ignore[import-untyped]  # PyYAML ships no stubs in this env

logger = logging.getLogger(__name__)


def parse_bool_frontmatter(value: Any, *, default: bool) -> bool:
    """Parse permissive YAML frontmatter booleans."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


def optional_frontmatter_str(value: Any) -> str | None:
    """Return a stripped string value, or ``None`` when absent/blank."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def split_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    """Split a leading YAML frontmatter block from *content*.

    Handles the two encoding shapes that used to make every frontmatter field
    disappear and fall back to ``"name: foo"``-style pseudo-descriptions:

    * a UTF-8 BOM (Notepad and several editors write one), which made the first
      line ``"\ufeff---"`` instead of ``"---"``;
    * CRLF line endings (a Windows checkout or an editor that preserves them),
      which made the closing marker ``"\r\n---\r\n"`` invisible to a parser
      looking for ``"\n---\n"``.

    Returns ``(frontmatter, body)``. When no parseable frontmatter is present
    the original content is returned unchanged, so callers can still fall back
    to the body/heading heuristics.
    """
    normalized = content[1:] if content.startswith("\ufeff") else content
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        return {}, content
    end_index = normalized.find("\n---\n", 4)
    if end_index == -1:
        return {}, content
    raw = normalized[4:end_index]
    body = normalized[end_index + len("\n---\n") :]
    try:
        metadata = yaml.safe_load(raw)
    except yaml.YAMLError:
        logger.debug("Failed to parse YAML frontmatter")
        return {}, content
    if not isinstance(metadata, dict):
        return {}, content
    return metadata, body


def parse_skill_metadata(
    default_name: str,
    content: str,
    *,
    fallback_template: str = "Skill: {name}",
) -> dict[str, Any]:
    """Extract metadata from a SKILL.md file.

    Parses YAML frontmatter (``---`` delimited) via ``yaml.safe_load`` so that
    folded block scalars (``>``), literal block scalars (``|``), quoted values,
    and other standard YAML constructs are handled correctly. Falls back to
    ``# heading`` + first body paragraph when no usable frontmatter is present,
    and finally to ``fallback_template`` when no description can be derived.
    """
    name = default_name
    description = ""
    frontmatter, _body = split_frontmatter(content)
    if frontmatter:
        val = frontmatter.get("name")
        if isinstance(val, str) and val.strip():
            name = val.strip()
        val = frontmatter.get("description")
        if isinstance(val, str) and val.strip():
            description = val.strip()

    lines = content.splitlines()
    if not description:
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("# "):
                if not name or name == default_name:
                    name = stripped[2:].strip() or default_name
                continue
            if stripped and not stripped.startswith("---") and not stripped.startswith("#"):
                description = stripped[:200]
                break

    if not description:
        description = fallback_template.format(name=name)
    return {"name": name, "description": description, "frontmatter": frontmatter}


def parse_skill_frontmatter(
    default_name: str,
    content: str,
    *,
    fallback_template: str = "Skill: {name}",
) -> tuple[str, str]:
    """Extract ``name`` and ``description`` from a SKILL.md file."""
    metadata = parse_skill_metadata(
        default_name,
        content,
        fallback_template=fallback_template,
    )
    return str(metadata["name"]), str(metadata["description"])
