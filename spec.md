# ehome2api 当前产品事实

## 产品定位

`ehome2api` 在 owner 授权的 Windows 本机环境中，提取南航 E 家个人聊天和群聊历史，并通过 EhomeBot Runtime 编排授权消息收发、上下文、AI 和总结。历史读取、筛选、导出和总结由 Runtime 的 HistoryFeature 提供；机器人启动入口为根目录 `python main.py`。当前支持的客户端版本为 `eIMSetupWindows_8.16.020`；owner 确认当前云端最多可查询 180 天历史。

根目录静态站点只展示产品首屏，适用于 GitHub Pages 的 `master / (root)` 分支部署，不提供历史查询能力，也不建立第二个产品入口。首屏右上角提供“下载导入模板”和“导出API文档”；前者下载 `downloads/conversation-import-template.xlsx`，后者按顺序合并 `eim-history-export`、`eim-protocol-send` 和 `eim-realtime-inbound` 三个 Skill 及其 Markdown references。`scripts/templates/protocol-metadata.toml` 提供首页元数据模板。`index.html` 和 `docs/eim-api.md` 由 `scripts/sync_protocol_docs.py` 确定性生成，不直接维护。

## CLI 流程

1. 启动一次健康检查，启动 `mitmdump.exe` 现场捕获并持续等待 E 家启动、登录、重新登录或切换账号。
2. 用户在任意聊天向上加载一次历史；捕获到有效历史响应后，认证信息只在内存中保留并复用到本次运行结束。
3. 自动读取全部单聊和群聊，生成会话目录 Excel；交互向导只在需要路径或最终导出目录时询问。
4. 用户填写 Excel 后输入路径；程序优先读取 `导入数据` 工作表，也可按必需表头识别改名后的工作表，再按 ID 和类别匹配当前会话。
5. `export` 子命令还可直接读取 JSON 计划批量导出；计划顶层为 `schema_version` 和 `sessions`，每项包含 `conversation_type`、`conversation_id`、`start_date`、`end_date`。
6. 匹配成功后在新的导出文件夹中按会话逐个导出。只有显式使用 `--auth refresh` 才会再次现场捕获认证；云端 HTTP 401 或账号变化仍立即停止。

人类终端默认使用纯文本，TTY 环境可使用 Rich 显示状态和进度；`--events ndjson` 时 stdout 只输出版本化机器事件，诊断文本写入 stderr，事件中不得包含 token、`ssotoken`、`deviceId` 或消息正文。

## Excel 合同

生成的工作表名为 `导入数据`，表头为 `会话ID`、`会话名称`、`开始日期`、`结束日期`、`类别`。导入时优先读取该工作表；工作表被改名时，按首行必需表头自动识别，列顺序和额外列不影响读取。类别只允许 `个人` 和 `群聊`。会话 ID 以文本处理，正式匹配优先使用 ID，名称只用于人工核对。开始和结束日期都留空表示该会话的全部可用历史；单端留空表示不限制该端。已填写的日期范围开始日 00:00 包含，结束日次日 00:00 不包含，云端实际范围受 E 家服务历史上限约束。

## 云端导出

只调用已确认的 `queryMsgSession` 和 `queryRoamingDetail`。一次导出使用一个根文件夹，根目录保存带 `schema_version: "1.0"` 的 `summary.json`，会话文件分别位于 `个人/` 和 `群聊/`；每个会话只有一个以名称和稳定 ID 命名的 NDJSON 文件。索引分页、详情批次和 NDJSON 写入均为流式，每页完成后刷新；同一会话跨 Excel 日期行按稳定 `message_id` 去重。输出固定九字段：

`conversation_type`、`conversation_id`、`conversation_title`、`sender_id`、`sender_name`、`sent_at`、`message_id`、`message_type`、`text`。

非文本消息不尝试下载或伪造附件，`text` 为空，消费者根据 `message_type` 判断图片、视频、文件、引用、撤回、通话等类型。派生读取层会补充 `payload_status`（`text`、`non_text` 或 `unknown`）、`message_kind`、`source` 和规则标签，但不改写原始九字段文件。

历史 Agent 命令：

```text
python -X utf8 main.py history search --input 导出目录 --conversation-type group --conversation-id 群ID
python -X utf8 main.py history summary --input 导出目录 --conversation-type group --conversation-id 群ID --days 3
python -X utf8 main.py history export --input 导出目录 --conversation-type personal --conversation-id 用户ID --output 选中消息.ndjson
```

规则文件使用 `schema_version: "1.0"`，按会话、发送人、消息类型、关键词、正则或 ISO-8601 时间范围添加标签；`derive` 生成 `derived/messages.ndjson`、`derived/chunks.ndjson` 和 `derived/stats.json`，chunk 保留会话标题、时间边界、`message_ids`、`message_count`、消息类型和标签以便追溯。

详情缺失或会话失败时 summary 报告 `partial`，不得伪装成完整成功。HTTP 401 或检测到退出登录时立即停止并提示“检测到退出登录，已停止”。

## 原生发送与实时入站

- 发送验证对象固定为三个：私聊“陈明旺”、群聊“杂多”和私聊“刘玉琨”。
- 当前稳定发送器在客户端原线程的完整 dispatch thunk 中取得分派器对象，构造 Qt `QJsonObject` 并调用原生 `command=61`；随后依次进入 SENDMSG、IM AES、Qt socket 和 `WSASend`。
- 发送器按动态消息 ID 校验唯一 `buildSendMsgReq` 和 `SendMsgAck result:0`；该路径已对三个授权目标各完成一次验证。
- `com.csair.ehome.protocal` 承载 `ehome:///...` 外部协议，`businessType=7/8` 分别执行个人和群会话唤起；对应 UIA 发送脚本作为历史复现材料保存。
- 实时入站监听范围覆盖所有个人和群聊，不设发送人或群会话白名单；稳定事件源是 `MSGNOTICE::ntoh` 返回后的进程内业务事件。个人和群聊文本消息的发送人、接收人、会话、消息 ID、消息类型、发送时间和正文均已与客户端日志真实对齐。
- 历史提取和发送均使用当前登录账号及动态发现的会话信息。
- 认证由实时 `mitmdump.exe` addon 在内存中恢复并校验，通过受控 stdout 管道交给当前 Python 进程，不写入磁盘或用户终端；检测成功后保持 Local Capture，用户按 Enter 才正常关闭。
- 抓包、认证、聊天正文和导出结果不得进入 Git；入站验证正文可写入被忽略的 `research-output/`。
- 本地数据库快照执行 `PRAGMA quick_check`；本地解析不进入 CLI 菜单。

## EhomeBot Runtime（已实现）

`src/` 提供按职责拆分的 EhomeBot 消息编排运行时，模块职责如下。DeepSeek Provider 采用官方当前模型标识 `deepseek-v4-flash`、`deepseek-v4-pro` 和实验性 `deepseek-v4-flash-vision-exp`，端点为 `https://api.deepseek.com/chat/completions`。

- `core/contracts.py` 定义 `InboundMessage`、`ConversationKey`、`AIRequest`、`ReplyRequest` 和 `DeliveryResult` 稳定合同。
- `channels/inbound/` 与 `channels/outbound/` 只负责 MSGNOTICE 转换、监听进程边界和 command=61 原生发送；不判断权限、不调用模型。
- `history/` 统一近期、云端和本地历史 Provider；`core/conversation.py` 为每个会话持有独立上下文和锁；`history/eim/` 保留历史导出底层能力。
- `policy/` 处理白名单、黑名单、管理员、群聊启用/@规则、关键词和命令。
- `ai/models/`、`ai/providers/`、`ai/prompt/`、`ai/context/`、`ai/memory/`、`ai/agent/`、`ai/skills/`、`ai/tools/` 和 `ai/transports/` 分别提供模型目录、Provider、提示词、上下文预算、短期 Memory、Agent Loop、Skill 索引、工具注册和传输适配；各层通过稳定合同通信。
- `ai/agent/loop.py` 运行有界 Agent Turn：发送模型请求、接收工具调用、执行并记录结构化结果、回放 assistant/tool 消息，直到最终回答或明确轮次错误。
- `history/tool.py` 以 `history_query` 工具提供当前会话历史；`/总结 3天`、自然语言总结和未来历史能力均复用该工具链。
- `features/phrases.py` 提供 `舔狗日记` 确定性关键词 Provider，通过纯文本 GET 服务生成回复，再复用统一投递队列。
- `delivery/` 使用 SQLite outbox 做分段、幂等、ACK、退避重试和 `sending` 恢复；`scheduler/` 到期消息复用同一投递入口。
- `core/runtime.py` 编排消息主链路，`history/feature.py` 负责历史筛选、导出和总结，`observability/` 记录结构化状态，`app/` 提供唯一入口、配置装配、生命周期和终端呈现。

当前真实 E家 MSGNOTICE 监听器和 `command=61` 发送器仍按授权范围作为适配器运行；Runtime 的 fake 边界测试不需要真实客户端。知识库、媒体和更多工具以 Skill/Tool 接口扩展，复杂自主规划仍不属于当前产品范围。
