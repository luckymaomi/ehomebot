# ehome2api Agent 工作规约

本文件定义仓库协作方式；产品事实见 `spec.md`。`plan.md` 在 owner 启用专业模式后作为当前任务的执行合同。

## 主动执行

- 使用简体中文与 owner 协作，并以正确编码读取文本。
- 保留 owner 的已有改动，围绕当前任务直接调查、实现、验证和交付。
- 每次完成改动后提交并推送当前分支；未指定目标分支时推送 `master`。
- owner 已授权 eIM 研究直接读取本机材料、发起网络读写请求，并通过本地 IPC 向客户端发送操作指令。
- HTTP 401 记录请求来源并复核当前 eIM 状态；客户端进程仍在运行时继续当前任务并围绕返回码展开诊断。
- 真实凭据和聊天正文不提交到 Git 仓库。

## 事实与文档

- 判断以 owner 输入、当前仓库、命令输出和真实运行结果为依据，并标注已确认、待验证和计划事项。
- `AGENTS.md` 记录协作规则，`spec.md` 记录产品事实，`README.md` 提供使用入口。
- 专业模式维护根目录 `plan.md`；快速模式直接完成当前代码、测试、文档和验证工作。
- 修改实现、测试、事实文档、依赖或运行配置时使用 `.agents/skills/ehome2api-dev/SKILL.md`。
- 涉及 eIM 本地或云端历史导出、会话映射和发送人映射时使用 `.agents/skills/eim-history-export/SKILL.md`。
- 涉及 SENDMSG、`command=61` 原生分派、发送 ACK、CEF 或命名管道发送候选时使用 `.agents/skills/eim-protocol-send/SKILL.md`。
- 涉及 MSGNOTICE、`parseMsgNotice`、`getNoticeFromIm` 或实时入站事件流时使用 `.agents/skills/eim-realtime-inbound/SKILL.md`。
- owner 启用专业模式或要求维护根目录计划时使用 `.agents/skills/ehome2api-task-plan/SKILL.md`。

## 人工样本协作

需要人工操作时，先创建或更新专用采集脚本并完成本地可运行验证。向 owner 明确说明运行命令、目标会话、操作步骤、样本数量、可见成功状态和需要回传的输出范围，然后结束本轮回复。收到回传后自动恢复探测、解析、记录和验证。

## 工程与验证

- 沿用当前技术栈、命名和模块边界，按事实 owner 与变化原因组织职责。
- 使用结构化接口处理结构化数据，以真实业务结果验证接口、状态、数据和错误处理。
- 当前事实变化时同步实现、测试、文档、配置和生成物；删除结果通过正向行为验证。
- 快速模式优先运行最贴近改动的检查；专业模式按计划扩大验证范围。
- 常用完整验证：
  - `python -X utf8 start.py --check`
  - `python -X utf8 scripts/sync_protocol_docs.py --check`
  - `python -X utf8 -m compileall -q src tests scripts start.py`
  - `python -X utf8 -m unittest discover -s tests -p 'test_*.py'`

## 交付

- 交付说明包含完成事实、实际验证、待验证项和剩余风险。
- `LICENSE` 使用 MIT，贡献入口为 `CONTRIBUTING.md`，安全问题入口为 `SECURITY.md`。
- 提交信息使用简体中文并清晰描述本次改动。
