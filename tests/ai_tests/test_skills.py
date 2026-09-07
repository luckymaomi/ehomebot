import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.skills.catalog import SkillCatalog, SkillDefinition
from ai.agent.service import AIService
from ai.contracts import ProviderResponse, ToolCall
from ai.models.catalog import ModelCatalog, ModelDefinition
from ai.providers.fake import FakeAIProvider
from ai.tools.general import definitions as general_definitions
from ai.tools.registry import ToolRegistry
from ai.tools.skill import definition as skill_definition
from core.contracts import Actor, CanonicalMessage, ConversationKey


class SkillTests(unittest.TestCase):
    def test_index_is_progressive_and_content_loads_on_demand(self):
        calls = []
        catalog = SkillCatalog((SkillDefinition("history", "查询历史", lambda: calls.append(True) or "完整技能内容"),))
        self.assertEqual(catalog.index(), ({"name": "history", "description": "查询历史"},))
        self.assertEqual(calls, [])
        self.assertEqual(catalog.load("history"), "完整技能内容")
        self.assertEqual(calls, [True])

    def test_disk_catalog_indexes_frontmatter_and_skill_load_returns_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "example-skill"
            path.mkdir()
            content = "---\nname: example-skill\ndescription: 按需查询示例资料。\n---\n\n# 工作说明\n\n使用 read。\n"
            (path / "SKILL.md").write_text(content, encoding="utf-8")
            catalog = SkillCatalog.discover(directory)
            registry = ToolRegistry((skill_definition(catalog),))
            result = registry.execute(
                "skill_load",
                '{"name":"example-skill"}',
                conversation=ConversationKey("personal", "p"),
            )
        self.assertEqual(catalog.index(), ({"name": "example-skill", "description": "按需查询示例资料。"},))
        self.assertEqual(json.loads(result.content)["content"], content)

    def test_repository_flight_manual_skill_is_discoverable(self):
        catalog = SkillCatalog.discover()
        self.assertIn("flight-manual", catalog.names())
        self.assertIn("fly-tech.md", catalog.load("flight-manual"))

    def test_flight_manual_uses_standard_frontmatter_and_routes_from_description(self):
        catalog = SkillCatalog.discover()
        definition = catalog.get("flight-manual")
        self.assertEqual(catalog.index()[0]["name"], "flight-manual")
        self.assertNotIn("when_to_load", catalog.index()[0])
        self.assertIn("飞行员", definition.description)
        self.assertIn("飞行训练", definition.description)
        self.assertIn("必须先加载本 Skill", catalog.load("flight-manual"))

    def test_agent_prompt_exposes_skill_index_without_skill_body(self):
        catalog = SkillCatalog.discover()
        registry = ToolRegistry((*general_definitions(), skill_definition(catalog)))
        provider = FakeAIProvider("已回答")
        definition = ModelDefinition("fake", "fake", "model", "https://example.invalid")
        ai = AIService(
            ModelCatalog({"fake": definition}, "fake"),
            {"fake": provider},
            tools=registry,
            skills=catalog,
        )
        self.addCleanup(ai.close)
        ai.generate(CanonicalMessage(
            "m1",
            ConversationKey("personal", "p"),
            Actor("u"),
            "inbound",
            "remote",
            "普通问题",
        ))
        system = provider.requests[0].system_layers.render()
        self.assertIn("flight-manual", system)
        self.assertIn("适用范围", system)
        self.assertNotIn("fly-tech.md", system)
        self.assertNotIn("when_to_load", system)
        self.assertIn("Engineering judgment", system)
        self.assertEqual(system.count("[Skill routing policy]"), 1)

    def test_agent_loads_flight_skill_then_reads_a_manual_with_general_read(self):
        catalog = SkillCatalog.discover()
        registry = ToolRegistry((*general_definitions(), skill_definition(catalog)))
        provider = FakeAIProvider(responses=(
            ProviderResponse("", tool_calls=(ToolCall("skill", "skill_load", '{"name":"flight-manual"}'),)),
            ProviderResponse("", tool_calls=(ToolCall(
                "manual",
                "read",
                '{"path":"skills/flight-manual/references/manual/fly-tech.md","offset":0,"limit":3}',
            ),)),
            ProviderResponse("已根据手册回答"),
        ))
        definition = ModelDefinition("fake", "fake", "model", "https://example.invalid")
        ai = AIService(
            ModelCatalog({"fake": definition}, "fake"),
            {"fake": provider},
            tools=registry,
            skills=catalog,
        )
        self.addCleanup(ai.close)

        result = ai.generate(
            CanonicalMessage(
                "m1",
                ConversationKey("personal", "p"),
                Actor("u"),
                "inbound",
                "remote",
                "请查询飞行技术手册",
            ),
            tool_defaults={"cwd": Path(__file__).resolve().parents[2]},
        )

        self.assertEqual(result.text, "已根据手册回答")
        tool_names = [
            message.tool_name
            for message in provider.requests[-1].messages
            if message.role == "tool"
        ]
        self.assertEqual(tool_names, ["skill_load", "read"])


if __name__ == "__main__":
    unittest.main()
