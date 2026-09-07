from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml


SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True, slots=True)
class SkillDefinition:
    name: str
    description: str
    loader: Callable[[], str]
    path: Path | None = None


class SkillCatalog:
    def __init__(self, skills: tuple[SkillDefinition, ...] = ()):
        self._skills: dict[str, SkillDefinition] = {}
        for skill in skills:
            self.register(skill)

    @classmethod
    def discover(cls, root: str | Path | None = None) -> "SkillCatalog":
        directory = Path(root) if root is not None else _default_root()
        if not directory.is_dir():
            return cls()
        skills = []
        for skill_path in sorted(directory.glob("*/SKILL.md")):
            content = skill_path.read_text(encoding="utf-8-sig")
            metadata = _frontmatter(content, skill_path)
            name = str(metadata.get("name") or "").strip()
            description = str(metadata.get("description") or "").strip()
            if skill_path.parent.name != name:
                raise ValueError(f"Skill 目录名与 name 不一致: {skill_path}")
            skills.append(SkillDefinition(
                name,
                description,
                lambda path=skill_path: path.read_text(encoding="utf-8-sig"),
                skill_path,
            ))
        return cls(tuple(skills))

    def register(self, skill: SkillDefinition) -> None:
        if not SKILL_NAME.fullmatch(skill.name):
            raise ValueError(f"invalid skill name: {skill.name}")
        if not skill.description:
            raise ValueError(f"skill description must not be empty: {skill.name}")
        if skill.name in self._skills:
            raise ValueError(f"duplicate skill: {skill.name}")
        self._skills[skill.name] = skill

    def index(self) -> tuple[dict[str, str], ...]:
        return tuple(
            {"name": item.name, "description": item.description}
            for item in self._skills.values()
        )

    def get(self, name: str) -> SkillDefinition:
        try:
            return self._skills[name]
        except KeyError as exc:
            raise ValueError(f"unknown skill: {name}") from exc

    def names(self) -> tuple[str, ...]:
        return tuple(self._skills)

    def load(self, name: str) -> str:
        skill = self.get(name)
        return str(skill.loader())


def _default_root() -> Path:
    return Path(__file__).resolve().parents[3] / "skills"


def _frontmatter(content: str, path: Path) -> dict:
    lines = content.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        raise ValueError(f"Skill 缺少 YAML frontmatter: {path}")
    try:
        end = next(index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---")
    except StopIteration as exc:
        raise ValueError(f"Skill frontmatter 未闭合: {path}") from exc
    metadata = yaml.safe_load("\n".join(lines[1:end]))
    if not isinstance(metadata, dict):
        raise ValueError(f"Skill frontmatter 必须是对象: {path}")
    return metadata
