import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.skills.catalog import SkillCatalog, SkillDefinition


class SkillTests(unittest.TestCase):
    def test_index_is_progressive_and_content_loads_on_demand(self):
        calls = []
        catalog = SkillCatalog((SkillDefinition("history", "查询历史", lambda: calls.append(True) or "完整技能内容"),))
        self.assertEqual(catalog.index(), ({"name": "history", "description": "查询历史"},))
        self.assertEqual(calls, [])
        self.assertEqual(catalog.load("history"), "完整技能内容")
        self.assertEqual(calls, [True])


if __name__ == "__main__":
    unittest.main()
