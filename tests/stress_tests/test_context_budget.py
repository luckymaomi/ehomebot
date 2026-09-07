import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.context.runtime import ContextRuntime
from ai.contracts import AgentMessage, SystemLayers
from ai.models.catalog import ModelDefinition
from ai.prompt.assembly import block


class ContextStressTests(unittest.TestCase):
    def test_large_transcript_is_bounded_and_keeps_the_current_user(self):
        messages = []
        for index in range(1500):
            messages.append(AgentMessage("user", f"问题 {index}：" + "数据" * 300))
            messages.append(AgentMessage("assistant", f"回答 {index}：" + "结论" * 120))
        messages.append(AgentMessage("user", "当前任务必须保留"))
        model = ModelDefinition(
            "fake",
            "fake",
            "model",
            "https://example.invalid",
            context_window=128000,
            max_output_tokens=8192,
        )

        result = ContextRuntime().build(
            model=model,
            layers=SystemLayers(static_rules=(block("规则", "规则"),)),
            transcript=tuple(messages),
            tools=(),
        )

        self.assertTrue(result.compressed)
        self.assertLessEqual(result.estimated_tokens, model.context_window - model.max_output_tokens)
        self.assertEqual(result.request.messages[-1], AgentMessage("user", "当前任务必须保留"))
        self.assertTrue(result.earlier_summary)


if __name__ == "__main__":
    unittest.main()
