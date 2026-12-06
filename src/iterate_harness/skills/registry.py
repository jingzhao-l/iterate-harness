"""Skill registry."""

from __future__ import annotations

from iterate_harness.skills.types import SkillDefinition


def _keys(skill: SkillDefinition) -> tuple[str, ...]:
    """Every lookup key a registration claims (same order as :meth:`register`)."""
    return tuple(
        key
        for key in (skill.name, skill.command_name, skill.display_name, *skill.aliases)
        if key
    )


class SkillRegistry:
    """Store loaded skills by name."""

    def __init__(self) -> None:
        self._skills: dict[str, SkillDefinition] = {}
        #: Every definition ever registered, in registration order. Kept apart
        #: from ``_skills`` because a later layer may take over *all* of an
        #: earlier skill's keys; that earlier skill is then unreachable, while a
        #: partially shadowed one (a still-specific alias) remains reachable.
        self._definitions: list[SkillDefinition] = []

    def register(self, skill: SkillDefinition) -> None:
        """Register one skill and let it win every key it claims."""
        for key in _keys(skill):
            self._skills[key] = skill
        # A loader may hand the same immutable definition to us twice (bundled
        # + plugin roots that point at the same directory, for example). Keep
        # the list unique by object identity rather than by name, so two real
        # same-named skills still show up as a conflict.
        if not any(existing is skill for existing in self._definitions):
            self._definitions.append(skill)

    def get(self, name: str) -> SkillDefinition | None:
        """Return a skill by name."""
        return self._skills.get(name)

    def list_skills(self) -> list[SkillDefinition]:
        """Return reachable skills sorted by command name.

        A skill is reachable when it still owns at least one of the keys it
        registered with. Before this filter a user skill named ``review`` left
        the bundled ``review`` in the list even though every one of its keys had
        been taken over: ``/skills``, the model's skill catalogue and the
        capability inventory advertised a skill the engine could no longer
        invoke by any name. Partially shadowed skills (their display name or a
        specific alias still resolves to them) stay listed.
        """
        unique: dict[tuple[str, str | None], SkillDefinition] = {}
        for skill in self._definitions:
            if not any(self._skills.get(key) is skill for key in _keys(skill)):
                continue
            unique[(skill.source, skill.path or skill.name)] = skill
        return sorted(unique.values(), key=lambda skill: skill.command_name or skill.name)
