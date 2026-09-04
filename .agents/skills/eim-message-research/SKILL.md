---
name: eim-message-research
description: 提取已授权 Windows 南航 e 家客户端的本地数据库历史、云端全量历史，以及验证本地 IPC/CEF 桥接通道的可行性。涉及 eIM SQLite/WAL、云端漫游接口、会话映射、发送人映射、命名管道、CEF 桥接或本地消息收发适配时使用。
---

# eIM 历史消息提取与授权发送

围绕 owner 授权的 Windows 南航 e 家客户端，提取本地与云端历史，并验证客户端消息收发链路。

## 研究方向

- **本地数据库历史**：阅读 [eIM 本地数据库事实](references/eim-database.md)，使用一致快照导出本机历史。
- **云端全量历史**：阅读 [eIM 云端历史消息接口事实](references/eim-cloud-api.md)，现场捕获当前账号的有效历史查询，恢复认证并分页至服务端 `end = true`。
- **本地 IPC/CEF 桥接**：阅读 [eIM 本地 IPC 与 CEF 桥接事实](references/eim-ipc-bridge.md)，通过协议探测、协议唤起和页面触发测试验证消息收发通道。

修改实现、测试、事实文档或运行配置时同时使用 `ehome2api-dev`。新确认事实写入对应 reference，并将未复现结论标注为待验证。

## API 文档

- `SKILL.md` 与 `references/*.md` 作为 API 文档正文来源；`scripts/templates/protocol-metadata.toml` 提供站点元数据模板。
- 修改来源后运行 `python -X utf8 scripts/sync_protocol_docs.py`，生成根目录 `index.html` 与 `docs/eim-api.md`，再运行 `python -X utf8 scripts/sync_protocol_docs.py --check`。
- `scripts/cloud/inspect_cloud_payloads.py` 可对授权 `.mitm` 抓包进行脱敏的 Base64 载荷形状检查。

## 统一消息合同

本地与云端导出均输出 NDJSON。每行包含：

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
- 会话、发送人和消息使用稳定标识。
- 群聊保留实际发送人；未知或二进制正文以空文本和对应消息类型表示。
- 同一来源按 `message_id` 去重。

## 调研与验证边界

1. 已授权在私聊“陈明旺”、群聊“杂多”和私聊“刘玉琨”范围内发送验证消息；刘玉琨同时作为入站样本来源。
2. 可建立管道连接、读取首帧、调用已确认的消息接口、通过 `ehome://` 唤起客户端页面、调用 `ehomePCSendMsg`，并记录页面响应和 `SendMsgAck result:0`。
3. HTTP 401 记录请求来源并复核当前 eIM 状态；客户端进程仍在运行时继续当前任务，围绕请求和回执开展诊断。
4. 当前账号、数据库目录、会话和认证材料在运行时动态发现；真实凭据和聊天正文不提交到 Git 仓库。

## 路由研究方法

- 按 owner 当前优先级选择入站或出站方向，先证明一条端到端路径可重复跑通，再扩展另一方向和易用性。
- 可组合使用客户端二进制与导出表、CEF 缓存和页面 bundle、运行时模块与内存、窗口与 CEF 调试能力、命名管道、注册表协议、日志、网络请求和本地数据库来定位真实路由。
- 为每个候选路径创建可重复运行的诊断脚本，记录触发方式、输入结构、客户端响应、错误码、日志调用链和回执。
- 本地已授权材料可用于定位和复现实验；研究产物保存在被忽略的 `research-output/`，真实凭据和聊天正文不提交到 Git 仓库。
- 出站路径以授权对象上的重复客户端回执验证稳定性，入站路径以连续客户端事件与会话映射验证稳定性。

## 人工协作

需要人工操作时，先创建或更新专用采集脚本并完成本地可运行验证。向 owner 说明运行命令、目标会话、操作步骤、样本数量、可见成功状态和回传输出范围，然后结束本轮回复。收到回传后自动恢复探测、解析、记录和验证。

## 证据标准

- `quick_check = ok` 证明快照结构一致，字段语义以对应 reference 的真实映射为准。
- 云端导出检查业务结果、分页结束、详情缺失和会话失败数。
- IPC/CEF 桥接以实际页面响应或协议回执为准；`SendMsgAck result:0` 表示发送成功。
