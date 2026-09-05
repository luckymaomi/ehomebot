---
name: ehomebot-runtime
description: 维护南航 E 家机器人的消息方向、账号绑定、会话上下文、策略路由、AI 编排、投递队列、调度和客户端生命周期时使用。
---

# EhomeBot Runtime

EhomeBot 以当前登录的 E 家账号作为机器人身份，通过稳定消息合同编排实时消息、上下文、AI 能力与原生投递。

## 工作入口

1. 阅读根目录 `AGENTS.md`、`spec.md`、`plan.md` 和 [Runtime 架构事实](references/architecture.md)。
2. 从消息的 `direction`、`origin`、会话键和消息 ID 追踪完整链路。
3. 按事实 owner 修改对应模块，并同步合同、消费者、测试、配置模板和产品文档。
4. 运行 Runtime、渠道、投递和架构测试，再执行仓库完整验证。

## 稳定边界

- `core` 持有稳定合同、会话状态、回复 Turn 和 Runtime 编排。
- `channels` 持有 E 家客户端检测、MSGNOTICE/SENDMSG 字段映射和原生协议投递。
- `history` 提供统一历史查询、导出和总结能力。
- `ai` 持有模型目录、Provider、提示词、上下文、Memory、Skill、Tool 和有界 Agent Loop。
- `policy` 持有会话白名单、群聊 @ 规则、关键词和固定命令。
- `delivery` 持有持久 outbox、分段、ACK、退避重试和恢复。
- `scheduler` 持久化当前会话的任务和唯一触发；只有创建任务使用 AI 工具解析自然语言，查看和取消由 Runtime 直接处理，到期时只生成统一 outbox 投递。
- `features` 按功能持有独立内容 Provider；注册表只把精确关键词映射到稳定 route，不处理具体接口响应。
- `observability` 投影完整本机事件、状态和运行日志。
- `app` 装配账号工作区、唯一 `EimSession`、生命周期、终端和根入口。
- 运行配置与模型配置分离：`.ehomebot/settings.toml` 只放历史窗口、提示词、消息文案和功能开关；`.ehomebot/models.toml` 只放当前供应商、端点、模型名和 API Key。仓库根同级提供带中文注释的 `settings.toml.example`、`models.toml.example`、`allowlist.toml.example`，不再使用 `templates` 目录。

生产消息通道由 `channels.eim.session.EimSession` 唯一持有 Frida attach/load、MSGNOTICE/SENDMSG 事件、客户端原线程 `command=61` 分派和精确 ACK 核验。入站源与出站发送器只订阅或调用该宿主，不创建子进程，也不各自卸载客户端上下文。

MSGNOTICE 是协议入口，不等同于业务入站。远端个人/群聊 `sessionType=0/1` 映射为 `inbound + remote`；同账号手机私聊/群聊同步 `sessionType=3/4` 先核验当前账号字段，再映射为 `outbound + operator`。手机同步消息 ID 只用于事件去重和 Runtime 因果记录，不推进桌面 SENDMSG 的 ID 高水位；桌面高水位只由数据库快照和真实 SENDMSG 事件维护。本人普通消息仍忽略，只有固定命令和内置娱乐关键词触发。

启动由应用统一管理：先确认已登录且唯一的 E 家客户端，再等待 `EimSession` 的收发和原线程分派全部 ready，随后用当前模型 API Key 做不产生模型用量的认证端点检查。AI API 检查通过前不订阅 Runtime、不恢复 outbox、不运行调度。启动前会列出遗留普通 outbox，Y 清除、N 保留并在激活后发送；定时任务记录始终保留。

E 家启动检查首次自动执行；客户端检测、账号识别、会话 attach、ready 或原线程分派失败时才进入交互，按 Enter 重新读取状态并重建失败会话，输入 Q 退出。正常检测路径不等待回车。

统一关闭顺序是取消活动 Turn、关闭并排空入站消息源、关闭唯一 `EimSession`、最后关闭 Runtime 持久资源。这样停止后不再接收新任务，已经进入处理和发送的工作可在会话仍在线时收口，未发送 outbox 留待下次恢复。

客户端版本变化落在 `channels` 与 `history/eim`；模型变化落在 `ai/providers` 与模型目录。模块通过 `core/contracts.py` 中的合同通信。

## 命令与日程

- 斜杠紧接命令名：`/help`、`/status`、`/stop`、`/clear`；消息总结使用 `总结 X天`、`总结 全部`，参数只与命令名用空格分隔。定时任务使用 `定时任务 <自然语言>`，命令名后必须有空格和内容。
- `/status` 只报告模型服务是否可用，不回显供应商、模型名称、端点或密钥相关标识。
- 娱乐功能按整条消息精确匹配内置别名：舔狗日记支持“舔狗日记”“舔狗”“舔我”，倒数日只支持“倒数日”，疯狂星期四支持“疯狂星期四”“疯狂星期4”“肯德基”“KFC”“kfc”；同一功能的别名共享一个稳定 route 和独立 Provider，结果仍进入统一 DeliveryQueue。
- `定时任务 <自然语言>` 是日程的唯一入口；创建调用 `schedule_create`，查看和取消由 Runtime 直接管理当前会话；帮助面板同时显示创建、查看和取消写法。
- 模型只参与创建任务时的自然语言时间解析；查看、取消、到期判断、持久恢复和投递不调用模型。
- `scheduled_tasks` 保存任务定义，`scheduled_triggers` 保存每个计划时刻的唯一触发；查看和取消任务由 Runtime 直接生成纯文本结果，触发正文使用 `messages.scheduled_prefix` 和会话名称标识，默认以 `EHOMEBOT 定时任务（会话名称）：` 开头，前缀为空时只发送提醒内容，并使用稳定来源键进入 DeliveryQueue。
- 普通 AI 回复的可选开头由 `messages.ai_reply_prefix` 配置，默认为空；只在最终投递边界添加，不写入 AI 上下文，也不添加到命令、总结、娱乐或日程管理回复。
- `history.recent_history_messages` 可设为 `0` 或正整数；零表示不携带历史和短期上下文，正整数限制最终送入模型的消息总数。`short_memory_messages` 只控制进程内 Memory 存储容量。
- `prompt.personality` 独立控制 AI 人格、语气和输出约束，默认要求温和、专业、自然并使用纯文本段落。Runtime 不清洗模型返回的 Markdown，模型输出按原文进入投递队列。
- 长回复由 `DeliveryQueue` 优先按段落、句末标点和空白边界分段，只有找不到语义边界时才在字符上限处分割。
- 入站渠道使用启动时读取的个人通讯录和群成员昵称补全 `MessageEvent.sender_name`；本人出站优先使用当前机器人账号名，远端找不到姓名时才回退发送人 ID。
- 日程归属于命令发起人：本人电脑或同账号手机命令使用当前登录账号，远端命令使用远端发送人；不能用私聊对象或群名称推断任务所有者。
