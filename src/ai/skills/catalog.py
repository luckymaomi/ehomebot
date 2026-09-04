from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True, slots=True)
class SkillDefinition:
    """Metadata and deferred content loader for one runtime skill."""

    name: str
    description: str
    loader: Callable[[], str] | None = None


class SkillCatalog:
    """Discovers skills and exposes their content only when explicitly loaded."""

    def __init__(self, skills: tuple[SkillDefinition, ...] = ()):
        self._skills: dict[str, SkillDefinition] = {}
        for skill in skills:
            self.register(skill)

    def register(self, skill: SkillDefinition) -> None:
        if not skill.name.strip():
            raise ValueError("skill name must not be empty")
        if skill.name in self._skills:
            raise ValueError(f"duplicate skill: {skill.name}")
        self._skills[skill.name] = skill

    def index(self) -> tuple[dict[str, str], ...]:
        return tuple(
            {"name": item.name, "description": item.description}
            for item in self._skills.values()
        )

    def names(self) -> tuple[str, ...]:
        return tuple(self._skills)

    def load(self, name: str) -> str:
        try:
            skill = self._skills[name]
        except KeyError as exc:
            raise ValueError(f"unknown skill: {name}") from exc
        if skill.loader is None:
            return skill.description
        return str(skill.loader())
