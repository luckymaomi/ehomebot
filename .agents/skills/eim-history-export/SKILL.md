---
name: eim-history-export
description: 从已授权 Windows 南航 e 家客户端查询云端漫游历史，并规范化导出个人及群聊消息；本地 SQLite/WAL 仅用于路由和对账。涉及 Agent 历史工具、根目录独立历史入口、消息类型、撤回恢复、会话映射、发送人映射或九字段 NDJSON 时使用。
---

# eIM 历史消息导出

围绕当前登录的 Windows eIM 客户端查询云端漫游历史。消息正文、类型、附件标识和撤回关系只以 `queryMsgSession` / `queryRoamingDetail` 为事实源；本地 SQLite/WAL 只提供账号、会话、发送人路由、候选定位和结果对账。Agent 通过 `history_query`/`history_export` 使用历史能力；根目录 `nanhang_history.py` 提供不启动 Agent 的日期范围 Excel 兜底导出。两套入口共享协议和认证事实，但分别管理生命周期。

EhomeBot Runtime 的 `[features].history_enabled` 默认关闭，关闭时不向普通 Agent 注册 `history_query`/`history_export`，也不执行总结或群聊榜查询；命令仍保留并返回关闭提示。该开关不影响独立 `nanhang_history.py`，也不影响 `[features].anti_recall_enabled` 的云端撤回恢复链路。万能查询另由 `[features].universal_query_enabled` 默认开启控制。

## 路由

- 查询云端全量历史、解析消息类型、恢复撤回原文、恢复当前认证或处理分页时，阅读 [eIM 云端历史消息接口事实](references/eim-cloud-api.md)。
- 读取本地 SQLite/WAL、会话和联系人映射，或用本地样本定位云端详情时，阅读 [eIM 本地数据库事实](references/eim-database.md)。本地字段不得覆盖云端正文和类型事实。
- 实时入站监听使用 `eim-realtime-inbound`，由进程内事件流驱动。
- 原生协议发送使用 `eim-protocol-send`，授权边界由发送 Skill 管理。

## 消息合同

统一导出使用 NDJSON，每行包含：

```text
conversation_type
conversation_id
conversation_title
sender_id
sender_name
sent_at
message_id
message_type
text
```

- `conversation_type` 使用 `personal` 或 `group`。
- 会话、发送人和消息使用稳定标识；群聊保留实际发送人。
- `message_type` 保留云端 `cmsgType`；文本 `0` 的 `text` 是普通字符串，已确认的非文本类型使用紧凑 JSON 字符串：图片 `1`、语音 `2`、视频 `4`、撤回 `50`、引用 `61`、合并转发 `64`。
- 非文本 JSON 的字段、含义和缺失规则以云端参考文档的“消息类型与九字段 text 规范”为准。未知类型或结构校验失败时 `text` 才为空，不猜测字段。
- 同一来源按 `message_id` 去重。

## 运行边界

- 当前账号、数据库目录、会话和认证材料均在运行时动态发现。
- 消息正文、类型结构、撤回源消息关系和附件能力以云端 `queryMsgSession` / `queryRoamingDetail` 的真实响应为事实源；本地数据库只用于会话路由、样本发现和事后对账，不能单独确立产品解析规则。
- 实时 MSGNOTICE 只负责及时触发；需要可靠正文、附件标识或防撤回时，按事件中的稳定会话和消息 ID 回查云端详情。
- 本地数据库只通过一致快照读取，不修改主库、WAL 或 SHM。
- 云端只调用已确认的历史查询接口；HTTP 401 时记录请求来源并复核当前客户端状态。
- 真实凭据、聊天正文和导出结果只允许写入 Git 忽略目录或仓库外路径。

## 产品入口

- Agent/Runtime：由 `main.py` 主链注册 `history_query` 和 `history_export`，历史证据按当前会话进入 Agent。
- Runtime 历史功能：白名单群聊的龙王榜/潜水榜复用同一云端 Provider 全分页读取；防撤回由实时类型 `50` 事件触发，并从云端结构化撤回记录取得源消息 ID、类型、发送人 ID 和正文。两者都不读取本地导出文件。
- 独立兜底：交互模式从仓库根目录运行 `python -X utf8 nanhang_history.py`，先展示当前个人/群聊会话名单，按 Enter 确认后生成五列会话目录 Excel；默认文件名为 `会话目录-YYYYMMDD-HHMM-<12位hex>.xlsx`。用户填写日期后可粘贴带引号/反引号的 Excel 路径（或直接回车使用刚生成的文件），程序再次展示匹配名单，最后按 Enter 确认导出。不得在交互模式静默全量导出。
- 需要自动化时显式传 `--plan`；`--non-interactive` 未提供 `--plan` 必须拒绝执行。日期范围结束日按北京时间次日零点作为排他边界；每个会话同步写入九字段 NDJSON 与可读 TXT（TXT 行格式与 Agent `history_export` 的 txt 对齐：`[sent_at] sender: text`），并生成 `summary.json`。不得把独立入口改造成 Agent 命令或 Runtime 分支。

## 文档

`SKILL.md` 与 `references/*.md` 是协议文档来源。修改后运行：

```powershell
python -X utf8 scripts/sync_protocol_docs.py
python -X utf8 scripts/sync_protocol_docs.py --check
```

## 消息类型取证

- `scripts/cloud/capture_cloud_message_types.py`：云端实时主取证入口。读取基线后采集文本、语音、图片、视频和撤回的完整详情；支持 `--rebuild-existing` 重建私有汇总并在撤回后按 `dwSrcMsgId` 回查云端原文。脚本可由 `--check` 自检，原始正文、真实 ID 和完整载荷只写入 `research-output/`。
- `scripts/cloud/probe_cloud_structured_messages.py`：引用与合并转发的云端详情取证入口。本地消息 ID 只用于定位候选，结论来自 `queryRoamingDetail`；脚本可由 `--check` 自检。
- `scripts/database/inspect_message_types.py`：本地参考入口。只读统计 `msg.db` 的类型、组件键、候选关系和附件关联，用于发现样本与云端结果对账，不产生云端协议结论。

所有可复用调查脚本必须提交在本 Skill 的 `scripts/`；`research-output/` 只保存真实运行证据，不作为脚本存放位置。
