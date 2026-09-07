import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.context.runtime import ContextRuntime
from ai.context.transcript import TranscriptStore
from ai.contracts import AgentMessage, SystemLayers, ToolCall
from ai.models.catalog import ModelDefinition
from ai.prompt.assembly import block
from core.errors import AIError
from core.contracts import ConversationKey


def _model(context_window=1000, max_output_tokens=100):
    return ModelDefinition("fake", "fake", "model", "https://example.invalid", context_window=context_window, max_output_tokens=max_output_tokens)


class ContextTests(unittest.TestCase):
    def test_sqlite_transcript_reopens_with_canonical_tool_metadata(self):
        key = ConversationKey("group", "g1")
        messages = (
            AgentMessage("user", "查询"),
            AgentMessage(
                "assistant",
                tool_calls=(ToolCall("c1", "read", '{"path":"a.txt"}', {"index": 0}),),
                reasoning_content="推理",
                provider_metadata={"reasoning_details": [{"type": "text"}]},
            ),
            AgentMessage("tool", "结果", tool_call_id="c1", tool_name="read"),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "runtime.sqlite3"
            store = TranscriptStore(path)
            for message in messages:
                store.append(key, message)
            store.close()
            reopened = TranscriptStore(path)
            self.assertEqual(reopened.load(key), messages)
            reopened.close()

    def test_system_layers_render_once_while_transcript_and_tools_remain_separate(self):
        layers = SystemLayers(
            (block("静态", "静态规则", purpose="规则"),),
            (block("人格", "人格", purpose="语气"),),
            (block("事实", "运行事实", purpose="现场"),),
            (block("技能", "技能索引", purpose="发现"),),
        )
        tools = ({"type": "function", "function": {"name": "read"}},)

        result = ContextRuntime().build(
            model=_model(),
            layers=layers,
            transcript=(AgentMessage("user", "当前问题"),),
            tools=tools,
        )

        rendered = result.request.system_layers.render()
        self.assertEqual(rendered.count("operating layer]"), 1)
        self.assertLess(rendered.index("[静态]"), rendered.index("[人格]"))
        self.assertLess(rendered.index("[人格]"), rendered.index("[事实]"))
        self.assertLess(rendered.index("[事实]"), rendered.index("[技能]"))
        self.assertEqual(result.request.messages, (AgentMessage("user", "当前问题"),))
        self.assertEqual(result.request.tools, tools)
        self.assertEqual(result.request.tool_choice, "auto")

    def test_compression_keeps_current_user_and_a_complete_recent_tool_batch(self):
        transcript = (
            AgentMessage("user", "早期事实：项目代号是北斗。" + "背景材料" * 160),
            AgentMessage("assistant", "已记住"),
            AgentMessage("user", "查询证据"),
            AgentMessage("assistant", tool_calls=(ToolCall("c1", "read", "{}"),)),
            AgentMessage("tool", "证据内容", tool_call_id="c1", tool_name="read"),
            AgentMessage("assistant", "证据已读取"),
            AgentMessage("user", "当前问题"),
        )

        result = ContextRuntime(max_input_tokens=160).build(
            model=_model(),
            layers=SystemLayers(static_rules=(block("规则", "规则"),)),
            transcript=transcript,
            tools=({"type": "function", "function": {"name": "read", "parameters": {"type": "object"}}},),
        )

        self.assertTrue(result.compressed)
        self.assertEqual(result.request.messages[-1], AgentMessage("user", "当前问题"))
        visible_roles = [item.role for item in result.request.messages]
        if "tool" in visible_roles:
            tool_index = visible_roles.index("tool")
            self.assertEqual(result.request.messages[tool_index - 1].role, "assistant")
            self.assertTrue(result.request.messages[tool_index - 1].tool_calls)
        self.assertIn("项目代号是北斗", result.earlier_summary)
        self.assertNotRegex(result.earlier_summary, r"^[0-9a-f]{32,}$")

    def test_current_user_that_cannot_fit_fails_without_truncation(self):
        runtime = ContextRuntime(max_input_tokens=20)
        with self.assertRaises(AIError) as raised:
            runtime.build(
                model=_model(),
                layers=SystemLayers(),
                transcript=(AgentMessage("user", "当前任务" * 100),),
                tools=(),
            )
        self.assertEqual(raised.exception.code, "context_too_large")


if __name__ == "__main__":
    unittest.main()
