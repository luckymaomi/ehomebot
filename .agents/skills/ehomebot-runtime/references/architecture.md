# EhomeBot Runtime 架构事实

## 消息模型

`MessageEvent` 用两个正交字段表达来源：

| direction | origin | 语义 | Runtime 行为 |
| --- | --- | --- | --- |
| `inbound` | `remote` | 联系人或群成员发给当前账号 | 白名单与群聊规则通过后进入关键词或 AI |
| `outbound` | `operator` | 当前账号在客户端手动发送 | 精确匹配固定命令或“舔狗日记” |
| `outbound` | `automation` | DeliveryQueue 驱动的机器人投递 | 记录终端事件与 ACK |

个人会话键为 `personal:<联系人ID>`，群会话键为 `group:<群会话ID>`。消息 ID 与会话键共同构成入站幂等键。

## 处理链路

```text
EimMessageSource
-> MessageEvent
-> BotRuntime
-> PolicyEngine / KeywordRouter
-> ContextManager / HistoryProvider
-> AIService / AgentLoop / ToolRegistry
-> DeliveryQueue
-> EimOutboundSender
-> SendMsgAck result:0
```

每个会话持有独立锁、短期 Memory 和活动 Turn。`/ stop` 在会话工作锁前设置取消信号；模型调用、工具调用、生成完成和入队前均检查信号，迟到结果进入 `cancelled` 状态。

## 账号与生命周期

应用先等待唯一且已登录的 `eIM.exe`，再从本地一致快照识别账号并绑定 `.ehomebot/accounts/<账号ID>/`。该目录保存 `profile.json`、`allowlist.json` 和 `runtime.sqlite3`。

监听器完成 MSGNOTICE 与 SENDMSG 两个 Hook 后进入在线状态。退出登录、账号变化、客户端 PID 变化或监听进程结束时，当前应用实例停止并关闭活动 Turn、监听器和 outbox。

## 配置与能力

`.ehomebot/settings.json` 保存运行参数、投递参数、历史窗口、模型、提示词和功能开关；账号白名单由账号工作区单独持有。模板位于 `.ehomebot/templates/`。

固定命令为 `/ help`、`/ status`、`/ stop`、`/ clear`、`/ 总结X天`、`/ 总结 全部` 和 `/ work <自然语言>`，斜杠与命令之间必须保留空格。`舔狗日记` 使用确定性 HTTP Provider。历史总结通过 `history_query` Tool 获取当前会话的指定范围，最终回复复用统一投递链路。

`/ work` 通过 `schedule_create`、`schedule_list` 和 `schedule_delete` 管理当前会话。任务和唯一触发保存在当前账号的 `runtime.sqlite3`；触发使用稳定来源键进入 DeliveryQueue。模型只在管理日程时运行，到期判断和提醒投递不再次调用模型。

`ai/skills`、`ai/tools` 和 `CapabilityRegistry` 提供知识库、更多工具与后续 Agent 能力的扩展接口；当前 Agent Loop 保持有界执行。

## 真实边界验证

2026-09-05 在已授权私聊“刘玉琨”完成本人状态命令验证。统一监听器将首条 SENDMSG 映射为 `outbound + operator`，Runtime 生成状态回复并通过 DeliveryQueue 投递；回复对应的 SENDMSG 被出站关联映射为 `outbound + automation`，终端显示 `[自动发送]`，且未再次进入 Runtime。命令和自动回复分别取得唯一 `SendMsgAck result:0`，验证结束后客户端保持在线响应。

同日在该会话完成 SiliconFlow 全链路验收：4 次 `history_query` 覆盖 3/30/100 天和全部历史，`schedule_create` 创建一分钟提醒，到期消息经持久 outbox 发送为 `sent`；帮助、本人普通消息、舔狗日记、状态、清理和空闲停止同时通过。关联窗口调整后，165 字自动消息的 SENDMSG 回显被识别为 `outbound + automation` 并取得 ACK。
