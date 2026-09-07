# EhomeBot Agent 工作规约

## 断裂式重构纪律

本项目当前主干只服务现行 EhomeBot 产品事实。架构重构时不保留旧接口、旧 schema、旧状态、旧数据路径、旧命名、旧实现或旧测试语义。

- 禁止旧别名、兼容转发、旧语义包装、历史适配层和过渡文件。
- 禁止为了兼容旧入口保留 wrapper、re-export、双写、双读、fallback 或新旧并行分支。
- 禁止从历史提交、旧分支、归档代码或旧文档恢复行为作为当前实现依据；历史只用于 owner 明确要求的事实取证。
- 当前事实推翻旧路径时，必须在同一次交付中替换定义、消费者、持久结构、配置、测试、文档和生成物。
- 旧实现删除后必须通过当前主链路正向测试证明，不使用“旧接口仍能工作”作为验收标准。
- 主体机器人唯一入口为根目录 `main.py`；Agent 历史检索、导出和总结作为 Bot 子功能挂在该入口或 Runtime 能力下。另允许根目录 `nanhang_history.py` 作为不启动 Agent 的独立历史查询与 Excel 兜底入口；不得由它提供第二套机器人 Runtime 或兼容转发。
- 每个模块只有一个事实 owner；禁止全局上下文、全局 AI 消息列表和隐式共享状态。
- 适配器只能处理 E家协议边界，Runtime 不得读取 Frida、结构体偏移、数据库路径或模型供应商字段。
- `src/` 直接按职责承载 `app`、`core`、`channels`、`history`、`ai`、`policy`、`delivery` 和 `observability`；不再建立产品名包装目录。

本文件定义仓库协作方式；产品事实见 `spec.md`。`plan.md` 在 owner 启用专业模式后作为当前任务的执行合同。

## 主动执行

- 使用简体中文与 owner 协作，并以正确编码读取文本。
- 保留 owner 的已有改动，围绕当前任务直接调查、实现、验证和交付。
- 每次完成改动后提交并尝试推送当前分支；未指定目标分支时推送 `master`。若首次推送因网络失败，只保留本地提交并说明结果，不重复推送，不切换协议、代理或备用通道。
- owner 已授权 eIM 研究直接读取本机材料、发起网络读写请求，并通过本地 IPC 向客户端发送操作指令。
- HTTP 401 记录请求来源并复核当前 eIM 状态；客户端进程仍在运行时继续当前任务并围绕返回码展开诊断。
- 真实凭据和聊天正文不提交到 Git 仓库。

## 事实与文档

- 判断以 owner 输入、当前仓库、命令输出和真实运行结果为依据，并标注已确认、待验证和计划事项。
- `AGENTS.md` 记录协作规则，`spec.md` 记录产品事实，`README.md` 提供使用入口。
- 专业模式维护根目录 `plan.md`；快速模式直接完成当前代码、测试、文档和验证工作。
- 修改实现、测试、事实文档、依赖或运行配置时使用 `.agents/skills/ehomebot-dev/SKILL.md`。
- 涉及 eIM 本地或云端历史导出、会话映射和发送人映射时使用 `.agents/skills/eim-history-export/SKILL.md`。
- 涉及 SENDMSG、`command=61` 原生分派、发送 ACK、CEF 或命名管道发送候选时使用 `.agents/skills/eim-protocol-send/SKILL.md`。
- 涉及 MSGNOTICE、`parseMsgNotice`、`getNoticeFromIm` 或实时入站事件流时使用 `.agents/skills/eim-realtime-inbound/SKILL.md`。
- 涉及 EhomeBot Runtime、消息方向、账号绑定、会话、策略、AI 编排、投递、调度或生命周期时使用 `.agents/skills/ehomebot-runtime/SKILL.md`。
- owner 启用专业模式或要求维护根目录计划时使用 `.agents/skills/ehomebot-task-plan/SKILL.md`。

## 人工样本协作

需要人工操作时，先创建或更新专用采集脚本并完成本地可运行验证。向 owner 明确说明运行命令、目标会话、操作步骤、样本数量、可见成功状态和需要回传的输出范围，然后结束本轮回复。收到回传后自动恢复探测、解析、记录和验证。

## 工程与验证

- 沿用当前技术栈、命名和模块边界，按事实 owner 与变化原因组织职责。
- 使用结构化接口处理结构化数据，以真实业务结果验证接口、状态、数据和错误处理。
- 当前事实变化时同步实现、测试、文档、配置和生成物；删除结果通过正向行为验证。
- 快速模式优先运行最贴近改动的检查；专业模式按计划扩大验证范围。
- 常用完整验证：
  - `python -X utf8 main.py --check`
  - `python -X utf8 scripts/sync_protocol_docs.py --check`
  - `python -X utf8 -m compileall -q src tests scripts main.py`
  - `python -X utf8 -m unittest discover -s tests -p 'test_*.py'`

## 交付

- 交付说明包含完成事实、实际验证、待验证项和剩余风险。
- `LICENSE` 使用 MIT，贡献入口为 `CONTRIBUTING.md`，安全问题入口为 `SECURITY.md`。
- 提交信息使用简体中文并清晰描述本次改动。
