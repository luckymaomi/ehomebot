---
name: eim-message-research
description: 提取已授权 Windows 南航 e 家客户端的本地数据库历史、云端全量历史，以及验证本地 IPC/CEF 桥接通道的可行性。涉及 eIM SQLite/WAL、云端漫游接口、会话映射、发送人映射、命名管道、CEF 桥接或本地消息收发适配时使用。
---

# eIM 历史消息提取与授权发送

围绕当前已登录的南航 e 家 Windows 客户端，提供本地数据库历史、云端全量历史和授权对象消息发送能力。

发送验证对象固定为三个：私聊“陈明旺”、群聊“杂多”和私聊“刘玉琨”。刘玉琨同时用于入站消息样本；任何发送操作只使用这三个授权对象。

## 选择研究方向

- **本地数据库历史**：完整读取 [eIM 本地数据库事实](references/eim-database.md)，使用一致快照导出当前本机已有消息。
- **云端全量历史**：完整读取 [eIM 云端历史消息接口事实](references/eim-cloud-api.md)，每次运行现场捕获当前账号的一条有效历史查询，恢复认证并分页到服务端 `end = true`；不接受旧抓包输入。
- **本地 IPC/CEF 桥接验证**：完整读取 [eIM 本地 IPC 与 CEF 桥接事实](references/eim-ipc-bridge.md)，通过协议探测、协议唤起和页面触发测试，验证命名管道、CEF 桥接或 DLL IPC 的消息收发通道。

修改实现、测试、事实文档或运行配置时同时使用 `ehome2api-dev`。新确认事实写入唯一所属 reference，未复现判断不得写成已实现。

## API 文档导出

- `SKILL.md` 和 `references/*.md` 是 API 文档的唯一来源；`references/public-protocol.md` 另外负责首页元数据。
- 修改 Skill 或 reference 后运行 `python -X utf8 scripts/sync_protocol_docs.py`，生成根目录 `index.html` 和 `docs/eim-api.md`。
- 两个生成物不得直接编辑；使用 `python -X utf8 scripts/sync_protocol_docs.py --check` 检查是否与来源一致。
- 真实身份、会话 ID、认证值、密钥、请求样本和聊天正文不得进入 Skill、reference 或生成物。
- `scripts/inspect_cloud_payloads.py` 可对授权 `.mitm` 抓包执行脱敏的 Base64 载荷形状检查；它只输出消息类型、长度、魔数和结构统计，不输出认证字段、token 或正文。

## 稳定入口

- 产品入口：在仓库根目录运行 `python -X utf8 start.py`，按向导完成一次健康检查、会话目录 Excel 和云端导出；认证在本次运行内复用，只有显式刷新时才再次捕获。
- 健康检查在实时 mitmdump addon 内恢复并验证认证；检测成功后正常关闭 Local Capture。认证只通过受控 stdout 管道交给主进程内存，并在本次运行内复用。
- 本地数据库历史只保留为内部研究能力，不进入 CLI 菜单。
- 结果默认写入用户指定路径；仓库内结果和云端现场抓包只能位于被 Git 忽略的 `research-output/`。

## 统一消息合同

两种导出均输出 NDJSON；产品入口按会话分别写入 `个人/` 或 `群聊/` 下的独立文件，并由根 `summary.json` 记录完整性。每行固定包含：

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
- 非文本消息不假设正文或附件本体可恢复；统一事件消费者应根据 `message_type` 处理，派生层可补充 `payload_status`，但原始九字段记录保持不变。

## 调研与验证边界

1. 可向三个授权对象发送消息，调用客户端现有协议或 IPC 写接口；发送结果以客户端回执为准。
2. 接触客户端或发起请求前动态确认当前 eIM 登录状态。HTTP 401 只触发请求来源核对和 eIM 登录状态复核，不作为退出证据；无关服务的 401 只表示该服务拒绝请求。只有 eIM 自身登录界面、明确退出事件或等价的客户端直接证据确认当前已退出登录时，才立即停止并只报告“检测到退出登录，已停止”；无法确认时报告状态未确认，不能冒充退出登录。
3. 当前账号、数据库目录、会话和认证材料必须动态发现，不把真实身份、会话 ID、Token、密钥或消息正文写入实现、文档、测试或 Git。
4. 原始数据库、抓包、认证材料和导出结果位于被 Git 忽略的 `research-output/`。

### 本地 IPC/CEF 桥接验证

在验证命名管道、CEF 桥接或 DLL IPC 时，允许以下动作：
- 建立管道连接并读取首帧，按已确认帧结构调用消息接口。
- 通过 `ehome://` 协议或窗口消息唤起客户端页面，并在授权对象范围内完成发送。
- 调用 `ehomePCSendMsg` 等已确认桥接函数，记录页面响应和 `SendMsgAck result:0` 回执。
- 枚举 CEF 缓存中的 API 调用点和注册表协议命令字，用于还原参数结构和调用路径。

### 人工协作边界

当下一步需要 owner 在 eIM 界面点击、选择、输入或确认时，先创建或更新专用采集脚本并验证可运行；验证完成后立即结束当前轮次，不在同一轮启动脚本、附加探针、等待输入或继续自动探测。先明确运行命令、目标会话、操作步骤、样本数量、可见成功状态和需要回传的输出范围；只有 owner 完成操作并回传结果后，下一轮才恢复自动探测、解析和记录，不让 owner 面对未说明用途的后台等待。采集脚本默认脱敏，不回显令牌、密钥、完整账号、完整会话标识或不必要的个人聊天内容。

## 证据标准

- `quick_check = ok` 只证明快照结构一致，字段语义仍以本地 reference 的真实映射为准。
- HTTP 200 不等于全量成功；云端导出必须检查业务结果、分页结束、详情缺失和会话失败数。
- 脚本存在或静态检查通过不能代替个人聊天、群聊和九字段输出的真实验证。
- IPC/CEF 桥接的成功判定以实际页面响应或协议回执为准；客户端回执 `SendMsgAck result:0` 表示发送成功。
