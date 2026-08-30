---
name: eim-message-research
description: 提取已授权 Windows 南航 e 家客户端的本地数据库历史或云端全量历史。涉及 eIM SQLite/WAL、云端漫游接口、会话映射、发送人映射或历史消息规范化时使用。
---

# eIM 历史消息提取

围绕当前已登录的南航 e 家 Windows 客户端，只提供本地数据库历史和云端全量历史两种只读提取能力。

## 选择数据源

- **本地数据库历史**：完整读取 [eIM 本地数据库事实](references/eim-database.md)，使用只读一致快照导出当前本机已有消息。
- **云端全量历史**：完整读取 [eIM 云端历史消息接口事实](references/eim-cloud-api.md)，每次运行现场捕获当前账号的一条有效历史查询，恢复认证并分页到服务端 `end = true`；不接受旧抓包输入。

修改实现、测试、事实文档或运行配置时同时使用 `ehome2api-dev`。新确认事实写入唯一所属 reference，未复现判断不得写成已实现。

## 稳定入口

- 本地历史：在仓库根目录运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\ehome2api.ps1 local`。
- 云端历史：保持 eIM 登录后运行 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\ehome2api.ps1 cloud`；脚本提示后在任意聊天中向上滚动一次，完成后回终端按 Enter。确认时若数据有效则继续，否则保持捕获并等待再次确认，不设置操作超时。
- 两种模式默认写入被 Git 忽略的 `research-output/`；云端现场抓包写入 `research-output/captures/`。

## 统一消息合同

两种导出均输出 NDJSON，每行固定包含：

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

- `conversation_type` 只使用 `personal` 或 `group`。
- 会话 ID、发送人 ID 和消息 ID 使用稳定标识，不能用显示名称代替。
- 群聊保留实际发送人；未知或二进制正文输出空文本，不能伪装成普通文本。
- 同一来源内按 `message_id` 去重。

## 只读边界

1. 不发送消息，不调用写接口，不修改数据库、配置、客户端状态或二进制，不读进程内存，不 Hook、不注入。
2. 接触客户端或发起云端请求前动态确认当前 eIM 登录状态；检测到退出登录或 HTTP 401 时立即停止并只报告“检测到退出登录，已停止”。
3. 当前账号、数据库目录、会话和认证材料必须动态发现，不把真实身份、会话 ID、Token、密钥或消息正文写入实现、文档、测试或 Git。
4. 原始数据库、抓包、认证材料和导出结果只能位于仓库外或被 Git 忽略的 `research-output/`；云端入口默认把每次现场抓包放在 `research-output/captures/`。
5. 云端导出只调用已确认的 `queryMsgSession` 和 `queryRoamingDetail`；所有会话到达 `end = true` 且详情零缺失时才能报告完整。
6. 本地导出只读取主库和已提交 WAL 的一致内存快照，必须通过 `PRAGMA quick_check`，不得连接源数据库执行 SQL。

## 证据标准

- `quick_check = ok` 只证明快照结构一致，字段语义仍以本地 reference 的真实映射为准。
- HTTP 200 不等于全量成功；云端导出必须检查业务结果、分页结束、详情缺失和会话失败数。
- 脚本存在或静态检查通过不能代替个人聊天、群聊和九字段输出的真实只读验证。
