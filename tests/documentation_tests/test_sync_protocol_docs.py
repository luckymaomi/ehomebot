import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.sync_protocol_docs import _discover_skill_sources


class SkillDocumentDiscoveryTests(unittest.TestCase):
    def test_discovers_every_skill_and_nested_markdown_reference_in_stable_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("zeta", "alpha"):
                skill = root / name
                skill.mkdir()
                (skill / "SKILL.md").write_text(f"# {name}\n", encoding="utf-8")
            nested = root / "alpha" / "references" / "nested"
            nested.mkdir(parents=True)
            (nested / "detail.md").write_text("# detail\n", encoding="utf-8")
            (root / "ignored").mkdir()
            sources = _discover_skill_sources(root)
            self.assertEqual(
                [path.relative_to(root).as_posix() for path in sources],
                ["alpha/SKILL.md", "alpha/references/nested/detail.md", "zeta/SKILL.md"],
            )

    def test_repository_discovery_includes_runtime_skill(self):
        sources = _discover_skill_sources(ROOT / ".agents" / "skills")
        relative = {path.relative_to(ROOT).as_posix() for path in sources}
        self.assertIn(".agents/skills/ehomebot-runtime/SKILL.md", relative)
        self.assertIn(".agents/skills/ehomebot-runtime/references/architecture.md", relative)


if __name__ == "__main__":
    unittest.main()
