"""Skill loading from bundled and user directories."""

from __future__ import annotations

import logging

from pathlib import Path
from typing import Iterable

from iterate_harness.config.paths import get_config_dir
from iterate_harness.config.settings import Settings
from iterate_harness.config.settings import load_settings
from iterate_harness.skills._frontmatter import (
    optional_frontmatter_str,
    parse_bool_frontmatter,
    parse_skill_frontmatter,
    parse_skill_metadata,
)
from iterate_harness.skills.bundled import get_bundled_skills
from iterate_harness.skills.registry import SkillRegistry
from iterate_harness.skills.types import SkillDefinition, SkillMetadata

logger = logging.getLogger(__name__)


def get_user_skills_dir() -> Path:
    """Return the user skills directory."""
    path = get_config_dir() / "skills"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_skill_registry(
    cwd: str | Path | None = None,
    *,
    extra_skill_dirs: Iterable[str | Path] | None = None,
    extra_plugin_roots: Iterable[str | Path] | None = None,
    settings: Settings | None = None,
) -> SkillRegistry:
    """Load bundled and user-defined skills."""
    registry = SkillRegistry()
    for skill in get_bundled_skills():
        registry.register(skill)
    for skill in load_user_skills():
        registry.register(skill)
    for skill in load_skills_from_dirs(extra_skill_dirs):
        registry.register(skill)
    if cwd is not None:
        from iterate_harness.plugins.loader import load_plugins

        resolved_settings = settings or load_settings()
        for plugin in load_plugins(resolved_settings, cwd, extra_roots=extra_plugin_roots):
            if not plugin.enabled:
                continue
            for skill in plugin.skills:
                registry.register(skill)
    return registry


def load_user_skills() -> list[SkillDefinition]:
    """Load markdown skills from the user config directory.

    Reading never creates the directory: setting up a first skill creates it,
    but ``ih capabilities`` / ``ih skills`` / a runtime construction must not
    write to the user's config just to answer a read-only question.
    """
    return load_skills_from_dirs([get_config_dir() / "skills"], source="user")


def load_skills_from_dirs(
    directories: Iterable[str | Path] | None,
    *,
    source: str = "user",
) -> list[SkillDefinition]:
    """Load markdown skills from one or more directories.

    Supported layout:
    - ``<root>/<skill-dir>/SKILL.md``
    """
    skills: list[SkillDefinition] = []
    if not directories:
        return skills
    seen: set[Path] = set()
    for directory in directories:
        root = Path(directory).expanduser().resolve()
        # Loading skills is a read. A missing extra directory used to be
        # created as a side effect, which meant ``ih capabilities`` (and every
        # runtime construction) silently wrote into the project before the
        # operator had opted into anything. ``get_user_skills_dir`` is the one
        # place that deliberately creates its directory on demand.
        if not root.is_dir():
            continue
        candidates: list[Path] = []
        try:
            children = sorted(root.iterdir())
        except OSError:
            logger.warning("Skipping unreadable skill directory: %s", root, exc_info=True)
            continue
        for child in children:
            if child.is_dir():
                skill_path = child / "SKILL.md"
                if skill_path.exists():
                    candidates.append(skill_path)
        for path in candidates:
            if path in seen:
                continue
            seen.add(path)
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                # A single binary/garbled SKILL.md used to abort the whole
                # discovery pass with UnicodeDecodeError, so *every* skill in
                # the run disappeared because one file was not text. Skip it
                # and keep the rest.
                logger.warning("Skipping unreadable skill definition: %s", path, exc_info=True)
                continue
            default_name = path.parent.name
            metadata = _parse_skill_metadata(default_name, content)
            name = metadata["name"]
            description = metadata["description"]
            display_name = name if name != default_name else None
            skills.append(
                SkillDefinition(
                    name=name,
                    description=description,
                    content=content,
                    source=source,
                    path=str(path),
                    base_dir=str(path.parent),
                    command_name=default_name,
                    display_name=display_name,
                    user_invocable=metadata["user_invocable"],
                    disable_model_invocation=metadata["disable_model_invocation"],
                    model=metadata["model"],
                    argument_hint=metadata["argument_hint"],
                )
            )
    return skills


def _parse_skill_markdown(default_name: str, content: str) -> tuple[str, str]:
    """Parse name and description from a skill markdown file with YAML frontmatter support."""
    return parse_skill_frontmatter(default_name, content, fallback_template="Skill: {name}")


def _parse_skill_metadata(default_name: str, content: str) -> SkillMetadata:
    parsed = parse_skill_metadata(default_name, content, fallback_template="Skill: {name}")
    frontmatter = parsed.get("frontmatter")
    if not isinstance(frontmatter, dict):
        frontmatter = {}
    return {
        "name": str(parsed["name"]),
        "description": str(parsed["description"]),
        "user_invocable": parse_bool_frontmatter(frontmatter.get("user-invocable"), default=True),
        "disable_model_invocation": parse_bool_frontmatter(
            frontmatter.get("disable-model-invocation"),
            default=False,
        ),
        "model": optional_frontmatter_str(frontmatter.get("model")),
        "argument_hint": optional_frontmatter_str(frontmatter.get("argument-hint")),
    }
