from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class PromptBlock:
    """A named prompt unit with an explicit purpose and body."""

    name: str
    purpose: str
    content: str

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("prompt block name must not be empty")
        if not self.content.strip():
            raise ValueError(f"prompt block content must not be empty: {self.name}")

    def render(self) -> str:
        lines = [f"[{self.name}]"]
        if self.purpose.strip():
            lines.append(f"Purpose: {self.purpose.strip()}")
        lines.append(self.content.strip())
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class PromptAssembly:
    """Ordered prompt layers assembled from independently named blocks."""

    static: tuple[PromptBlock, ...] = ()
    persona: tuple[PromptBlock, ...] = ()
    runtime: tuple[PromptBlock, ...] = ()
    skills: tuple[PromptBlock, ...] = ()

    @property
    def blocks(self) -> tuple[PromptBlock, ...]:
        return (*self.static, *self.persona, *self.runtime, *self.skills)

    def render(self) -> str:
        layers = (
            ("Static operating layer", self.static),
            ("Persona layer", self.persona),
            ("Runtime facts layer", self.runtime),
            ("Skills layer", self.skills),
        )
        return "\n\n".join(
            f"[{title}]\n" + "\n\n".join(item.render() for item in blocks)
            for title, blocks in layers
            if blocks
        )

    def with_runtime(self, *blocks: PromptBlock) -> "PromptAssembly":
        return PromptAssembly(self.static, self.persona, (*self.runtime, *blocks), self.skills)

    def by_layer(self) -> Mapping[str, tuple[PromptBlock, ...]]:
        return {
            "static": self.static,
            "persona": self.persona,
            "runtime": self.runtime,
            "skills": self.skills,
        }


def block(name: str, content: str, *, purpose: str = "") -> PromptBlock:
    return PromptBlock(name=name, purpose=purpose, content=content)


class PromptBuilder:
    """Builds named prompt blocks without flattening layers prematurely."""

    def __init__(self) -> None:
        self._static: list[PromptBlock] = []
        self._persona: list[PromptBlock] = []
        self._runtime: list[PromptBlock] = []
        self._skills: list[PromptBlock] = []

    def add_static(self, name: str, content: str, *, purpose: str = "") -> "PromptBuilder":
        self._static.append(block(name, content, purpose=purpose))
        return self

    def add_persona(self, name: str, content: str, *, purpose: str = "") -> "PromptBuilder":
        self._persona.append(block(name, content, purpose=purpose))
        return self

    def add_runtime(self, name: str, content: str, *, purpose: str = "") -> "PromptBuilder":
        self._runtime.append(block(name, content, purpose=purpose))
        return self

    def add_skill_index(self, name: str, content: str, *, purpose: str = "") -> "PromptBuilder":
        self._skills.append(block(name, content, purpose=purpose))
        return self

    def build(self) -> PromptAssembly:
        return PromptAssembly(
            static=tuple(self._static),
            persona=tuple(self._persona),
            runtime=tuple(self._runtime),
            skills=tuple(self._skills),
        )
