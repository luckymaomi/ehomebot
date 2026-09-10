from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from ai.context.runtime import ContextRuntime
from ai.context.transcript import TranscriptStore
from ai.contracts import AgentMessage, AgentResult, SystemLayers
from core.contracts import ConversationKey, RuntimeEvent, RuntimeEventSink
from core.errors import AIError, user_facing_ai_error


@dataclass(frozen=True, slots=True)
class AgentTurn:
    turn_id: str
    conversation: ConversationKey


class AgentRuntime:
    def __init__(
        self,
        transcript: TranscriptStore,
        context: ContextRuntime,
        *,
        turn_timeout_seconds: float = 300.0,
    ):
        self.transcript = transcript
        self.context = context
        self.turn_timeout_seconds = max(1.0, float(turn_timeout_seconds))

    def run(
        self,
        *,
        provider,
        model,
        conversation: ConversationKey,
        user_text: str,
        layers: SystemLayers,
        tools,
        tool_registry,
        tool_defaults: dict[str, object] | None = None,
        cancel_event=None,
        event_sink: RuntimeEventSink | None = None,
        turn_id: str,
        message_id: str = "",
    ) -> AgentResult:
        text = str(user_text).strip()
        if not text:
            raise AIError("empty_user_message", "用户消息为空", retryable=False)
        self.transcript.append(conversation, AgentMessage("user", text))
        deadline = time.monotonic() + self.turn_timeout_seconds
        settled_tools: list[AgentMessage] = []
        previous_batch: tuple[tuple[str, str, str], ...] | None = None

        while True:
            _raise_if_cancelled(cancel_event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AIError("turn_timeout", "Agent 回合超过总时间预算", retryable=True)
            transcript = self.transcript.load(conversation)
            context = self.context.build(
                model=model,
                layers=layers,
                transcript=transcript,
                tools=tools,
            )
            wait_started_at = time.monotonic()
            _publish(
                event_sink,
                RuntimeEvent(
                    "model_wait_started",
                    conversation=conversation,
                    message_id=message_id,
                    turn_id=turn_id,
                    state="running",
                    data={
                        "estimated_tokens": context.estimated_tokens,
                        "compressed": context.compressed,
                    },
                ),
            )
            try:
                response = provider.complete(
                    context.request,
                    timeout=min(float(model.timeout), remaining),
                )
            except Exception as exc:
                _publish(
                    event_sink,
                    RuntimeEvent(
                        "model_wait_finished",
                        conversation=conversation,
                        message_id=message_id,
                        turn_id=turn_id,
                        state="failed",
                        ok=False,
                        detail=user_facing_ai_error(exc) if isinstance(exc, AIError) else "AI服务暂时不可用",
                        data={"elapsed_seconds": time.monotonic() - wait_started_at},
                    ),
                )
                raise
            _publish(
                event_sink,
                RuntimeEvent(
                    "model_wait_finished",
                    conversation=conversation,
                    message_id=message_id,
                    turn_id=turn_id,
                    state="completed",
                    ok=True,
                    data={"elapsed_seconds": time.monotonic() - wait_started_at},
                ),
            )
            _raise_if_cancelled(cancel_event)

            known_call_ids = {
                call.call_id
                for message in transcript
                if message.role == "assistant"
                for call in message.tool_calls
            }
            batch_ids = [call.call_id for call in response.tool_calls]
            if len(set(batch_ids)) != len(batch_ids) or any(call_id in known_call_ids for call_id in batch_ids):
                raise AIError("duplicate_tool_call_id", "Provider 返回了重复的 tool call ID", retryable=False)

            assistant = AgentMessage(
                "assistant",
                response.content.strip(),
                response.tool_calls,
                reasoning_content=response.reasoning_content,
                provider_metadata=response.provider_metadata,
            )
            self.transcript.append(conversation, assistant)
            if not response.tool_calls:
                return AgentResult(
                    assistant.content,
                    response.model or model.model,
                    response.provider or provider.name,
                    tuple(settled_tools),
                    response.usage,
                )

            batch = self._execute_tool_batch(
                response.tool_calls,
                tool_registry=tool_registry,
                conversation=conversation,
                defaults=tool_defaults,
                cancel_event=cancel_event,
                event_sink=event_sink,
                turn_id=turn_id,
                message_id=message_id,
            )
            settled_tools.extend(message for _, _, message in batch)
            signature = tuple(
                (call.name, call.arguments, message.content)
                for call, _, message in batch
            )
            if signature == previous_batch:
                raise AIError(
                    "tool_loop_no_progress",
                    "Agent 连续取得完全相同的工具证据，回合已停止",
                    retryable=False,
                )
            previous_batch = signature

    def _execute_tool_batch(
        self,
        calls,
        *,
        tool_registry,
        conversation,
        defaults,
        cancel_event,
        event_sink,
        turn_id,
        message_id,
    ):
        settled = []
        index = 0
        while index < len(calls):
            _raise_if_cancelled(cancel_event)
            call = calls[index]
            if not _is_read_only(tool_registry, call.name):
                output, ok = self._execute_one(
                    call,
                    tool_registry=tool_registry,
                    conversation=conversation,
                    defaults=defaults,
                    event_sink=event_sink,
                    turn_id=turn_id,
                    message_id=message_id,
                )
                message = self._persist_tool_result(
                    call,
                    output,
                    ok,
                    conversation=conversation,
                    event_sink=event_sink,
                    turn_id=turn_id,
                    message_id=message_id,
                )
                settled.append((call, ok, message))
                index += 1
                continue

            end = index + 1
            while end < len(calls) and _is_read_only(tool_registry, calls[end].name):
                end += 1
            segment = calls[index:end]
            completed = []
            with ThreadPoolExecutor(max_workers=len(segment), thread_name_prefix="ehomebot-tool") as executor:
                futures = {
                    executor.submit(
                        self._execute_one,
                        item,
                        tool_registry=tool_registry,
                        conversation=conversation,
                        defaults=defaults,
                        event_sink=event_sink,
                        turn_id=turn_id,
                        message_id=message_id,
                    ): item
                    for item in segment
                }
                for future in as_completed(futures):
                    item = futures[future]
                    output, ok = future.result()
                    message = self._persist_tool_result(
                        item,
                        output,
                        ok,
                        conversation=conversation,
                        event_sink=event_sink,
                        turn_id=turn_id,
                        message_id=message_id,
                    )
                    completed.append((item, ok, message))
            _raise_if_cancelled(cancel_event)
            order = {item.call_id: position for position, item in enumerate(segment)}
            settled.extend(sorted(completed, key=lambda item: order[item[0].call_id]))
            index = end
        return tuple(settled)

    @staticmethod
    def _execute_one(
        call,
        *,
        tool_registry,
        conversation,
        defaults,
        event_sink,
        turn_id,
        message_id,
    ):
        _publish(
            event_sink,
            RuntimeEvent(
                "tool_started",
                conversation=conversation,
                message_id=message_id,
                turn_id=turn_id,
                tool_name=call.name,
                tool_call_id=call.call_id,
                state="running",
                data={"arguments": call.arguments},
            ),
        )
        try:
            result = tool_registry.execute(
                call.name,
                call.arguments,
                conversation=conversation,
                defaults=defaults,
            )
            return result.content, True
        except Exception as exc:
            return (
                json.dumps(
                    {"ok": False, "tool": call.name, "error": str(exc)},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                False,
            )

    def _persist_tool_result(
        self,
        call,
        output,
        ok,
        *,
        conversation,
        event_sink,
        turn_id,
        message_id,
    ):
        tool_message = AgentMessage(
            "tool",
            str(output),
            tool_call_id=call.call_id,
            tool_name=call.name,
        )
        self.transcript.append(conversation, tool_message)
        _publish(
            event_sink,
            RuntimeEvent(
                "tool_finished" if ok else "tool_failed",
                conversation=conversation,
                message_id=message_id,
                turn_id=turn_id,
                tool_name=call.name,
                tool_call_id=call.call_id,
                state="completed" if ok else "failed",
                ok=ok,
                detail="" if ok else tool_message.content,
            ),
        )
        return tool_message


def _raise_if_cancelled(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AIError("cancelled", "当前回复已停止", retryable=False)


def _is_read_only(tool_registry, name: str) -> bool:
    try:
        return tool_registry.is_read_only(name)
    except ValueError:
        return False


def _publish(event_sink: RuntimeEventSink | None, event: RuntimeEvent) -> None:
    if event_sink is None:
        return
    try:
        event_sink.publish(event)
    except Exception:
        pass
