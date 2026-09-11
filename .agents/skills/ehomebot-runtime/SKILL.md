---
name: ehomebot-runtime
description: 维护南航 E 家机器人的消息方向、账号绑定、会话上下文、策略路由、AI 编排、投递队列和客户端生命周期时使用。
---

# EhomeBot Runtime

EhomeBot 以当前登录的 E 家账号作为机器人身份，通过稳定消息合同编排实时消息、上下文、AI 能力与原生投递。`ai_enabled` 只控制普通 AI 对话和依赖模型生成的历史总结；关闭后固定命令、万能查询、历史统计、娱乐关键词和防撤回仍按各自开关运行。该配置在启动时读取，修改后需要重启 Runtime。

Runtime 功能开关统一读取 `.ehomebot/settings.toml` 的 `[features]`：`history_enabled` 默认 `false`，仅控制“总结 X天”“总结 全部”“龙王统计”“潜水统计”及普通 Agent 的 `history_query`/`history_export` 工具；`universal_query_enabled` 默认 `true`，仅控制万能查询命令；`entertainment_enabled` 默认 `true`，仅控制内置娱乐 Provider；`anti_recall_enabled` 默认 `true`，独立控制云端撤回恢复。关闭时仍识别命令和关键词并返回关闭提示，不触发对应云端查询。

## 工作入口

1. 阅读根目录 `AGENTS.md`、`spec.md` 和当前 `plan.md`，先确认本次变化属于哪一个事实 owner。
2. 按任务选择 reference：客户端事件、Frida、MSGNOTICE、SENDMSG 或 `command=61` 读取 [协议层事实](references/protocol.md)；outbox、分段、ACK、重试或恢复读取 [机器人投递层事实](references/delivery.md)；AI、Prompt、Skill、Tool、上下文或 AgentLoop 读取 [Agent 设计层事实](references/agent-design.md)。跨层改动才同时读取多个 reference。
3. 从消息的 `direction`、`origin`、会话键和消息 ID 追踪完整链路；按事实 owner 修改对应模块，并同步合同、消费者、测试、配置模板和产品文档。
4. 运行最贴近改动的 Runtime、渠道、投递、AI 或架构测试，再执行仓库完整验证。

## 稳定边界

- `core` 持有稳定合同、会话状态、回复 Turn 和 Runtime 编排。
- `channels` 持有 E 家客户端检测、MSGNOTICE/SENDMSG 字段映射和原生协议投递，协议细节见 [协议层事实](references/protocol.md)。
- `history` 提供 Agent 所需的统一历史查询、导出和总结能力；根目录 `nanhang_history.py` 另提供独立的日期范围 Excel 兜底入口，两者共享云端 Provider 但不互相转发。
- `universal_query` 持有 csn2api 云端万能查询客户端、命令解析、资质集合运算、结果格式化和锁班业务编排；Runtime 只负责开关、进度提示和投递边界。
- `ai` 持有模型目录、Provider、提示词、上下文、Memory、Skill、Tool 和有界 Agent Loop，设计边界见 [Agent 设计层事实](references/agent-design.md)。
- `policy` 持有会话白名单、群聊 @ 规则、关键词和固定命令。
- `delivery` 持有持久 outbox、分段、ACK、退避重试和恢复，行为合同见 [机器人投递层事实](references/delivery.md)。
- `features` 按功能持有独立内容 Provider；注册表只把精确关键词映射到稳定 route，不处理具体接口响应。
- `observability` 投影完整本机事件、状态和运行日志。
- `app` 装配账号工作区、唯一 `EimSession`、生命周期、终端和根入口。
- 运行配置与模型配置分离：`.ehomebot/settings.toml` 只放历史窗口、提示词、消息文案和功能开关；`.ehomebot/models.toml` 只放当前供应商、端点、模型名和 API Key。仓库根同级提供带中文注释的 `settings.toml.example`、`models.toml.example`、`allowlist.toml.example`，不再使用 `templates` 目录。

生产消息通道由 `channels.eim.session.EimSession` 唯一持有 Frida attach/load、MSGNOTICE/SENDMSG 事件、客户端原线程 `command=61` 分派和精确 ACK 核验。入站源与出站发送器只订阅或调用该宿主，不创建子进程，也不各自卸载客户端上下文。

MSGNOTICE 是协议入口，不等同于业务入站。远端个人/群聊 `sessionType=0/1` 映射为 `inbound + remote`；同账号手机私聊/群聊同步 `sessionType=3/4` 先核验当前账号字段，再映射为 `outbound + operator`。手机同步消息 ID 只用于事件去重和 Runtime 因果记录，不推进桌面 SENDMSG 的 ID 高水位；桌面高水位只由数据库快照和真实 SENDMSG 事件维护。本人普通消息仍忽略，只有固定命令和内置娱乐关键词触发。

启动由应用统一管理：先确认已登录且唯一的 E 家客户端，再等待 `EimSession` 的收发和原线程分派全部 ready，随后用当前模型 API Key 做不产生模型用量的认证端点检查。AI API 检查通过前不订阅 Runtime 或恢复 outbox。启动前会列出遗留 outbox，Y 清除、N 保留并在激活后发送。

E 家启动检查首次自动执行；客户端检测、账号识别、会话 attach、ready 或原线程分派失败时才进入交互，按 Enter 重新读取状态并重建失败会话，输入 Q 退出。正常检测路径不等待回车。

统一关闭顺序是取消活动 Turn、关闭并排空入站消息源、关闭唯一 `EimSession`、最后关闭 Runtime 持久资源。这样停止后不再接收新任务，已经进入处理和发送的工作可在会话仍在线时收口，未发送 outbox 留待下次恢复。

客户端版本变化落在 `channels` 与 `history/eim`；模型变化落在 `ai/providers` 与模型目录。模块通过 `core/contracts.py` 中的合同通信。

## 命令与总结

- 基础命令按整条消息精确匹配：`菜单`、`状态`、`停止`、`清空`；不接受旧的 `/help`、`/status`、`/stop`、`/clear`。消息总结使用 `总结 X天`、`总结 全部`，参数只与命令名用空格分隔。
- 万能查询使用 `查 飞行经历 姓名 日期范围`、`年度统计 姓名 YYYY`、`飞了多少班 姓名 YYYY/M[-YYYY/M]`、`查 背景 姓名`、`查 资质 资格代码`、`查 CAAC 注册人员`、`锁班` 和 `锁班 姓名 锁班类型 日期范围 [备注内容]`。菜单同时显示查看类型和提交命令的完整格式。启动时从根目录私有 `机组花名册.xlsx` 自动生成 `.ehomebot/crew_roster.json`，也可运行 `python -X utf8 scripts/sync_crew_roster.py` 手动同步；Runtime 在每次姓名查询时热加载新映射。姓名不存在或重名时不请求 csn2api。本地花名册只负责姓名到员工号的输入映射，业务查询结果仍全部来自云端。调用前必须从 `/sessions` 确认对应飞行门户或 CAAC 会话 ready；有效凭据不单独投递进度消息，若脱敏会话带有 `identity.name`，则把“服务操作者：姓名”附在真实查询结果末尾；凭据无效或服务失败时直接返回对应错误。飞行经历保留全部表格；年度统计按固定飞行经历字段压成单行；“飞了多少班”逐月读取航班明细并按日期、航班号、航段合并飞行阶段；背景过滤空字段并压成不带行序号的单段；资质通过门户原生人员清单读取全部行后只输出空格分隔的去重姓名；CAAC 只输出人数数字；锁班类型使用不含内部代码的单行编号名称。具体锁班仍先提交并确认待审批，再按同一业务字段唯一定位记录执行通过；第一步冲突或失败时立即返回该结果，第二步失败时只返回失败原因，两步都成功时只返回最终“锁班成功”结果，所有结果均在末尾显示实际备注。省略备注时使用 csn2api 返回的门户动态默认原因。
- `统计 航线检查` 使用独立的训练安排 HTTP 应用，先回传截止日期与默认范围，再按 11 个展示类型逐条回传周、月、年度人次及通过率；“航线一检”在客户端内合并三个底层科目。训练安排服务地址和轮询参数由 `[training_arrangement]` 配置。
- 明确的“XX服务暂时不可用”用户提示统一为“XX服务暂时不可用，发送‘菜单’查看所有功能。”；业务冲突、参数错误、凭据失效和具体执行失败继续显示各自真实原因。
- 白名单群聊中的“龙王统计”和“潜水统计”按整条消息精确匹配且无需 `@`，机械读取 `history.group_stats_days` 范围内的云端历史；前者按发送条数降序、后者按升序稳定输出 Top 10。统计排除触发命令和撤回控制记录，潜水榜不表示零发言的完整群成员。
- `[features].anti_recall_enabled` 默认开启。手动设为 `false` 时关闭；开启后，白名单个人和群聊中对方的 `remote` 撤回及本人桌面手动发送或跨设备同步的 `operator` 撤回都进入专用分支，以云端撤回详情及 `source_text` 为正文事实。成功恢复后只向原会话发送一条防撤回提示，不请求额外内容接口或发送第二条消息。提示文案由 `[messages].anti_recall_notice` 配置，支持 `{sender}` 和 `{source_text}` 占位符。`automation` 回声排除，撤回控制事件不进入普通同步或 AI。实时事件 ID 未直接命中时，只允许按撤回者和 120 秒时间邻近匹配，并做 5 次、每次 1 秒的云端有界重试。
- `状态` 只报告模型服务是否可用，不回显供应商、模型名称、端点或密钥相关标识。
- 娱乐功能按整条消息精确匹配内置别名：舔狗日记支持“舔狗日记”“舔狗”“舔我”，倒数日只支持“倒数日”，疯狂星期四支持“疯狂星期四”“疯狂星期4”“肯德基”“KFC”“kfc”，“吃什么”只支持“吃什么”；同一功能的别名共享一个稳定 route 和独立 Provider，结果仍进入统一 DeliveryQueue。舔狗日记使用 xxapi 的 JSON `data`，防撤回情话使用独立 pearapi 纯文本接口，“吃什么”使用 pearapi 的 JSON `food`。
- 所有内置娱乐 Provider 共用 `[entertainment].timeout_seconds` 请求超时，默认 60 秒。
- 固定总结命令由 Runtime 机械调用一次对应范围的 `history_query`；工具成功结果进入随后的无 Tool、无 Skill 模型总结回合，模型决定总结文字。查询失败或取消时不得调用模型生成无依据总结。
- 普通 AI 回复的可选开头由 `messages.ai_reply_prefix` 配置，默认为空；只在最终投递边界添加，不写入 AI 上下文，也不添加到命令、总结或娱乐回复。
- 普通 AI 的前置回执由 `messages.ai_thinking_notice` 配置，真实 Skill 加载提示由 `messages.skill_loading_notice` 与 `messages.skill_names` 配置；文案为空即关闭。两者走统一 DeliveryQueue，不进入 AI 上下文；Skill 提示只响应真实 `tool_started(skill_load)`，未配置中文名时不显示内部英文标识。
- `history.recent_history_messages` 可设为 `0` 或正整数；零表示不携带历史和短期上下文，正整数限制最终送入模型的消息总数。`short_memory_messages` 只控制进程内 Memory 存储容量。
- `prompt.personality` 独立控制 AI 人格、语气和输出约束，默认明确要求绝对禁止输出 Markdown 格式。Runtime 不清洗模型返回的 Markdown，模型输出按原文进入投递队列；模型保留回复和工具决策权。
- 长回复由 `DeliveryQueue` 优先按段落、句末标点和空白边界分段，只有找不到语义边界时才在字符上限处分割。
- 入站渠道使用启动时读取的个人通讯录和群成员昵称补全 `MessageEvent.sender_name`；本人出站优先使用当前机器人账号名，远端找不到姓名时才回退发送人 ID。
