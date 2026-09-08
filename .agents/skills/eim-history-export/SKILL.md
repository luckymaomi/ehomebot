---
name: eim-history-export
description: 从已授权 Windows 南航 e 家客户端提取本地 SQLite/WAL 历史和云端漫游历史，并规范化导出个人及群聊消息。涉及 Agent 历史工具、根目录独立历史入口、会话映射、发送人映射或九字段 NDJSON 时使用。
---

# eIM 历史消息导出

围绕当前登录的 Windows eIM 客户端，读取本地历史或查询云端漫游历史。Agent 通过 `history_query`/`history_export` 使用历史能力；根目录 `nanhang_history.py` 提供不启动 Agent 的日期范围 Excel 兜底导出。两套入口共享协议和认证事实，但分别管理生命周期。

## 路由

- 读取本地 SQLite/WAL、会话和联系人映射时，阅读 [eIM 本地数据库事实](references/eim-database.md)。
- 查询云端全量历史、恢复当前认证或处理分页时，阅读 [eIM 云端历史消息接口事实](references/eim-cloud-api.md)。
- 实时入站监听使用 `eim-realtime-inbound`，由进程内事件流驱动。
- 原生协议发送使用 `eim-protocol-send`，授权边界由发送 Skill 管理。

## 消息合同

本地与云端导出均使用 NDJSON，每行包含：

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
- 未知或二进制正文以空文本和对应消息类型表示。
- 同一来源按 `message_id` 去重。

## 运行边界

- 当前账号、数据库目录、会话和认证材料均在运行时动态发现。
- 消息正文、类型结构、撤回源消息关系和附件能力以云端 `queryMsgSession` / `queryRoamingDetail` 的真实响应为事实源；本地数据库只用于会话路由、样本发现和事后对账，不能单独确立产品解析规则。
- 本地数据库只通过一致快照读取，不修改主库、WAL 或 SHM。
- 云端只调用已确认的历史查询接口；HTTP 401 时记录请求来源并复核当前客户端状态。
- 真实凭据、聊天正文和导出结果只允许写入 Git 忽略目录或仓库外路径。

## 产品入口

- Agent/Runtime：由 `main.py` 主链注册 `history_query` 和 `history_export`，历史证据按当前会话进入 Agent。
- 独立兜底：从仓库根目录运行 `python -X utf8 nanhang_history.py --start YYYY-MM-DD --end YYYY-MM-DD --output 南航历史.xlsx`；省略会话 ID 时导出当前目录中的全部个人和群聊会话。
- 独立入口的日期范围结束日按北京时间次日零点作为排他边界，输出按会话写入 Excel Sheet；不得把独立入口改造成 Agent 命令或 Runtime 分支。

## 文档

`SKILL.md` 与 `references/*.md` 是协议文档来源。修改后运行：

```powershell
python -X utf8 scripts/sync_protocol_docs.py
python -X utf8 scripts/sync_protocol_docs.py --check
```

## 消息类型取证

- `scripts/cloud/capture_cloud_message_types.py`：主取证入口。读取一次云端基线后持续查询云端索引与详情，采集文本、语音、图片、视频和撤回的完整解密详情；原始正文和载荷只写入 `research-output/`。
- `scripts/database/inspect_message_types.py`：本地参考入口。只读统计 `msg.db` 的类型、组件键和附件关联，用于发现样本与云端结果对账，不产生云端协议结论。
