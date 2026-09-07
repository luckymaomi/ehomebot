import json
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.agent.service import AIService
from ai.contracts import ProviderResponse, ToolCall
from ai.models.catalog import ModelCatalog, ModelDefinition
from ai.providers.fake import FakeAIProvider
from ai.tools.registry import ToolDefinition, ToolRegistry
from core.contracts import Actor, CanonicalMessage, ConversationKey
from core.errors import AIError


def _catalog(*, context_window=128000, max_output_tokens=4096):
    definition = ModelDefinition(
        "fake",
        "fake",
        "fake-model",
        "https://example.invalid/chat/completions",
        context_window=context_window,
        max_output_tokens=max_output_tokens,
    )
    return ModelCatalog({"fake": definition}, "fake")


def _message(text="请处理", *, message_id="m1", conversation=None):
    key = conversation or ConversationKey("personal", "p1")
    return CanonicalMessage(
        message_id,
        key,
        Actor("u1", "用户"),
        "inbound",
        "remote",
        text,
    )


class _EventSink:
    def __init__(self):
        self.events = []

    def publish(self, event):
        self.events.append(event)


class AgentLoopTests(unittest.TestCase):
    def test_current_user_is_persisted_once_and_tool_protocol_is_replayed(self):
        registry = ToolRegistry((ToolDefinition(
            "lookup",
            "读取证据",
            {"type": "object", "properties": {}, "additionalProperties": False},
            lambda _arguments, _context: json.dumps({"fact": "已确认"}, ensure_ascii=False),
            read_only=True,
        ),))
        provider = FakeAIProvider(responses=(
            ProviderResponse("", "fake-model", "fake", (ToolCall("call-1", "lookup", "{}"),)),
            ProviderResponse("处理完成", "fake-model", "fake"),
        ))
        ai = AIService(_catalog(), {"fake": provider}, tools=registry)
        self.addCleanup(ai.close)

        result = ai.generate(_message())

        self.assertEqual(result.text, "处理完成")
        self.assertEqual(len(provider.requests), 2)
        first_messages = provider.requests[0].messages
        self.assertEqual([(item.role, item.content) for item in first_messages], [("user", "请处理")])
        replay = provider.requests[1].messages
        self.assertEqual([item.role for item in replay], ["user", "assistant", "tool"])
        self.assertEqual(replay[1].tool_calls[0].call_id, "call-1")
        self.assertEqual(replay[2].tool_call_id, "call-1")
        self.assertEqual(sum(item.role == "user" for item in replay), 1)
        self.assertTrue(all(request.tool_choice == "auto" for request in provider.requests))

    def test_completed_tool_evidence_survives_a_later_provider_failure(self):
        class Provider:
            name = "fake"

            def __init__(self):
                self.calls = 0

            def complete(self, _request, *, timeout=None):
                self.calls += 1
                if self.calls == 1:
                    return ProviderResponse("", tool_calls=(ToolCall("c1", "lookup", "{}"),))
                raise AIError("provider_timeout", "超时", retryable=True)

            def health_check(self, *, timeout=None):
                return None

        registry = ToolRegistry((ToolDefinition(
            "lookup", "读取", {"type": "object"}, lambda _args, _ctx: "工具证据", read_only=True
        ),))
        provider = Provider()
        ai = AIService(_catalog(), {"fake": provider}, tools=registry)
        self.addCleanup(ai.close)
        message = _message()

        with self.assertRaises(AIError):
            ai.generate(message)

        transcript = ai.transcript.load(message.conversation)
        self.assertEqual([item.role for item in transcript], ["user", "assistant", "tool"])
        self.assertEqual(transcript[-1].content, "工具证据")

    def test_tool_failure_is_persisted_and_visible_to_the_next_model_round(self):
        provider = FakeAIProvider(responses=(
            ProviderResponse("", tool_calls=(ToolCall("c1", "missing", "{}"),)),
            ProviderResponse("已说明失败"),
        ))
        sink = _EventSink()
        ai = AIService(_catalog(), {"fake": provider}, tools=ToolRegistry())
        self.addCleanup(ai.close)

        result = ai.generate(_message(), event_sink=sink)

        self.assertEqual(result.text, "已说明失败")
        tool_message = provider.requests[1].messages[-1]
        self.assertEqual(tool_message.role, "tool")
        self.assertFalse(json.loads(tool_message.content)["ok"])
        failures = [event for event in sink.events if event.kind == "tool_failed"]
        self.assertEqual([(item.tool_name, item.ok) for item in failures], [("missing", False)])

    def test_model_wait_finished_reports_real_elapsed_seconds(self):
        sink = _EventSink()
        ai = AIService(_catalog(), {"fake": FakeAIProvider("完成")})
        self.addCleanup(ai.close)

        ai.generate(_message(), event_sink=sink)

        completed = [event for event in sink.events if event.kind == "model_wait_finished" and event.ok]
        self.assertEqual(len(completed), 1)
        self.assertGreaterEqual(float(completed[0].data["elapsed_seconds"]), 0.0)

    def test_consecutive_read_only_tools_run_in_parallel_and_actions_are_barriers(self):
        guard = threading.Lock()
        active_reads = 0
        peak_reads = 0
        action_observations = []

        def read_tool(arguments, _context):
            nonlocal active_reads, peak_reads
            with guard:
                active_reads += 1
                peak_reads = max(peak_reads, active_reads)
            time.sleep(0.05)
            with guard:
                active_reads -= 1
            return str(arguments["value"])

        def action_tool(_arguments, _context):
            with guard:
                action_observations.append(active_reads)
            return "written"

        registry = ToolRegistry((
            ToolDefinition("read", "读取", {"type": "object"}, read_tool, read_only=True),
            ToolDefinition("write", "写入", {"type": "object"}, action_tool),
        ))
        provider = FakeAIProvider(responses=(
            ProviderResponse("", tool_calls=(
                ToolCall("r1", "read", '{"value":1}'),
                ToolCall("r2", "read", '{"value":2}'),
                ToolCall("w1", "write", "{}"),
                ToolCall("r3", "read", '{"value":3}'),
            )),
            ProviderResponse("完成"),
        ))
        ai = AIService(_catalog(), {"fake": provider}, tools=registry)
        self.addCleanup(ai.close)

        ai.generate(_message())

        self.assertEqual(peak_reads, 2)
        self.assertEqual(action_observations, [0])
        replay_ids = [item.tool_call_id for item in provider.requests[1].messages if item.role == "tool"]
        self.assertEqual(set(replay_ids[:2]), {"r1", "r2"})
        self.assertEqual(replay_ids[2:], ["w1", "r3"])

    def test_identical_tool_evidence_stops_a_no_progress_loop(self):
        registry = ToolRegistry((ToolDefinition(
            "lookup", "读取", {"type": "object"}, lambda _args, _ctx: "same", read_only=True
        ),))
        provider = FakeAIProvider(responses=(
            ProviderResponse("", tool_calls=(ToolCall("c1", "lookup", "{}"),)),
            ProviderResponse("", tool_calls=(ToolCall("c2", "lookup", "{}"),)),
        ))
        ai = AIService(_catalog(), {"fake": provider}, tools=registry)
        self.addCleanup(ai.close)

        with self.assertRaises(AIError) as raised:
            ai.generate(_message())
        self.assertEqual(raised.exception.code, "tool_loop_no_progress")


if __name__ == "__main__":
    unittest.main()
