# EhomeBot Runtime 架构事实

## 消息模型

`MessageEvent` 用两个正交字段表达来源：

| direction | origin | 语义 | Runtime 行为 |
| --- | --- | --- | --- |
| `inbound` | `remote` | 联系人或群成员发给当前账号 | 白名单与群聊规则通过后进入关键词或 AI |
| `outbound` | `operator` | 当前账号从电脑端或手机端手动发送 | 白名单通过后精确匹配固定命令或内置娱乐关键词 |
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

每个会话持有独立锁、短期 Memory 和活动 Turn。`/stop` 在会话工作锁前设置取消信号；模型调用、工具调用、生成完成和入队前均检查信号，迟到结果进入 `cancelled` 状态。

## 账号与生命周期

应用先检测唯一的 `eIM.exe` 进程和版本，再独立确认窗口已经登录；登录成功后才从本地一致快照识别账号并绑定 `.ehomebot/accounts/<账号ID>/`。该目录保存 `profile.json`、`allowlist.toml` 和 `runtime.sqlite3`。未登录时不读取历史账号，也不创建消息会话。

应用只创建一个 `EimSession`。该宿主一次 attach/load，同一脚本完成 MSGNOTICE、SENDMSG 与客户端原线程 `command=61` 分派；入站源和出站发送器共享它。发送请求通过 `WM_NULL` 唤醒已捕获的客户端消息泵，并在完整消息泵返回边界执行；账号、路由和桌面消息 ID 状态只在启动时预热一次，运行中只由 SENDMSG 事件更新桌面消息 ID 高水位，手机同步 ID 单独用于去重和因果记录。全部能力就绪后进入在线状态。

远端 MSGNOTICE `sessionType=0/1` 映射为 `inbound + remote`。同账号手机私聊/群聊同步 `sessionType=3/4` 必须同时满足 `senderID`、`receiverID`、`senderRoleID` 都是当前账号；私聊取 `receiverRoleID` 为联系人会话，群聊取固定 `sessionID` 为群会话，再映射为 `outbound + operator`。该消息 ID 不写入桌面发送高水位，避免跨设备数值族阻塞 SENDMSG 序列。

退出登录、账号变化、客户端 PID 变化、Frida detach、脚本错误或终端停止只形成一个终止原因。应用先取消活动 Turn 并关闭入站源，等待已进入 Runtime 的任务与在途 ACK 收口，再关闭唯一会话和 Runtime 持久资源；尚未开始的 outbox 保留到下次恢复。

## 配置与能力

`.ehomebot/settings.toml` 保存历史窗口、提示词、消息文案和功能开关；`.ehomebot/models.toml` 单独保存当前供应商、端点、模型名和 API Key。仓库提供同结构且带中文注释的 `settings.toml.example`、`models.toml.example` 和 `allowlist.toml.example`；账号白名单由账号工作区单独持有。

生产会话范围只由账号工作区白名单控制，不按姓名硬编码。真实测试中的固定对象只用于约束现场写入，不构成产品权限。

白名单远端消息会额外生成一条 `EHOMEBOT 消息同步：` 纯文本通知，包含群聊会话（个人会话省略）、发送人、北京时间和正文，目标固定为当前登录账号的个人会话。同步沿用 Runtime 的 DeliveryQueue、常驻 EimSession 和原生 `command=61` 发送路径，来源键为 `mirror:<原会话>:<消息 ID>`；本人出站、自动出站和同步目标自身不再进入同步分支。

固定命令为 `/help`、`/status`、`/stop`、`/clear`、`总结 X天`、`总结 全部` 和 `定时任务 <自然语言>`。斜杠命令紧接命令名；有参数时只在命令名与参数之间留空格。历史总结通过 `history_query` Tool 获取当前会话的指定范围，输出一个详细、具体并保留关键细节的纯文本段落，最终回复复用统一投递链路。`history.recent_history_messages` 为零时，普通 AI 不携带历史或短期上下文；正值限制合并上下文总消息数。

娱乐能力由 `features` 按功能拆分。公共 `content.py` 只定义 Provider 和错误合同；`tiangou.py`、`countdown_day.py`、`kfc_thursday.py` 分别解析舔狗日记纯文本、倒数日 `data` 和疯狂星期四 `text`；`registry.py` 只维护精确别名、稳定 route、显示名称和 Provider。舔狗日记支持“舔狗日记”“舔狗”“舔我”，倒数日只支持“倒数日”，疯狂星期四支持“疯狂星期四”“疯狂星期4”“肯德基”“KFC”“kfc”。同一功能的别名共享一个 route 和 Provider，也不会通过自定义关键词配置改指向其他内容源。内容源异常形成对应功能的友好回复，不进入 AI。

当前公开 GET 内容源分别为 `https://api.pearapi.ai/api/jdyl/qinghua.php`、`https://api.pearapi.ai/api/countdownday/` 和 `https://api.pearapi.ai/api/kfc?type=json`。2026-09-05 实返确认倒数日为 `code=200` 和字符串数组 `data`，疯狂星期四为 `code=200` 和非空 `text`；解析同时接受接口文档声明的倒数日字符串 `data` 与 KFC `0/1` 成功码。接口不需要认证，不在设置中保存凭据。

`定时任务` 通过自然语言创建任务；查看和取消由 Runtime 直接生成纯文本结果。任务和唯一触发保存在当前账号的 `runtime.sqlite3`；任务所有者绑定命令发起人，本人电脑或同账号手机使用当前登录账号，远端命令使用远端发送人，不读取私聊对象或群名称。到期正文使用 `messages.scheduled_prefix` 和会话名称标识，默认格式为 `EHOMEBOT 定时任务（会话名称）：提醒内容`，前缀为空时只发送提醒内容，并使用稳定来源键进入 DeliveryQueue。普通 AI 回复的可选前缀由 `messages.ai_reply_prefix` 控制，只在最终投递边界添加，不写入上下文。`prompt.personality` 控制所有 AI purpose 的人格和输出约束，默认要求温和、专业、自然的纯文本；模型输出不做 Markdown 清洗。长回复优先按段落、句末和空白分段。模型只在创建日程时运行，到期判断和提醒投递不再次调用模型。

`ai/skills`、`ai/tools` 和 `CapabilityRegistry` 提供知识库、更多工具与后续 Agent 能力的扩展接口；当前 Agent Loop 保持有界执行。

## 真实边界验证

2026-09-05 在受控私聊测试会话完成本人状态命令验证。统一监听器将首条 SENDMSG 映射为 `outbound + operator`，Runtime 生成状态回复并通过 DeliveryQueue 投递；回复对应的 SENDMSG 被出站关联映射为 `outbound + automation`，终端显示 `[自动发送]`，且未再次进入 Runtime。命令和自动回复分别取得唯一 `SendMsgAck result:0`，验证结束后客户端保持在线响应。

同日在该会话完成 SiliconFlow 全链路验收：4 次 `history_query` 覆盖 3/30/100 天和全部历史，`schedule_create` 创建一分钟提醒，到期消息经持久 outbox 发送为 `sent`；帮助、本人普通消息、舔狗日记、状态、清理和空闲停止同时通过。关联窗口调整后，165 字自动消息的 SENDMSG 回显被识别为 `outbound + automation` 并取得 ACK。

常驻传输验收连续发送两条真实消息，全程 `attach=1`、`load=1`，每条分别在 `0.266s` 和 `0.219s` 内取得唯一 builder、唯一 `SendMsgAck result:0` 及 `outbound + automation` 回显；停止后客户端继续正常响应。

同日手机同步采集分别覆盖私聊和群聊的文字、图片、语音、视频，各四条样本均与 SQLite/WAL 记录按消息 ID 一一对账。私聊原始类型为 `3` 并落库为个人类型 `0`，群聊原始类型为 `4` 并落库为群类型 `1`；两类视频原始类型 `4` 均落库为视频类型 `3`。生产适配器使用虚构 fixture 验证会话映射、身份拒绝、本人普通消息忽略、命令触发、自动回复不回环和高水位先于 Runtime 分派。
