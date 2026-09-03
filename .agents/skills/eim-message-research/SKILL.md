---
name: eim-message-research
description: 提取已授权 Windows 南航 e 家客户端的本地数据库历史、云端全量历史，以及验证本地 IPC/CEF 桥接通道的可行性。涉及 eIM SQLite/WAL、云端漫游接口、会话映射、发送人映射、命名管道、CEF 桥接或本地消息收发适配时使用。
---

# eIM 历史消息提取

围绕当前已登录的南航 e 家 Windows 客户端，只提供本地数据库历史和云端全量历史两种只读提取能力。

## 选择研究方向

- **本地数据库历史**：完整读取 [eIM 本地数据库事实](references/eim-database.md)，使用只读一致快照导出当前本机已有消息。
- **云端全量历史**：完整读取 [eIM 云端历史消息接口事实](references/eim-cloud-api.md)，每次运行现场捕获当前账号的一条有效历史查询，恢复认证并分页到服务端 `end = true`；不接受旧抓包输入。
- **本地 IPC/CEF 桥接验证**：完整读取 [eIM 本地 IPC 与 CEF 桥接事实](references/eim-ipc-bridge.md)，通过只读探测、协议唤起和页面触发测试，验证命名管道、CEF 桥接或 DLL IPC 是否可作为消息收发的稳定通道。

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

1. 可发送消息，调用写接口，但是不修改数据库、配置、客户端状态或二进制，不读进程内存，不 Hook、不注入。
2. 接触客户端或发起请求前动态确认当前 eIM 登录状态；检测到退出登录或 HTTP 401 时立即停止并只报告“检测到退出登录，已停止”。
3. 当前账号、数据库目录、会话和认证材料必须动态发现，不把真实身份、会话 ID、Token、密钥或消息正文写入实现、文档、测试或 Git。
4. 原始数据库、抓包、认证材料和导出结果位于被 Git 忽略的 `research-output/`。

### 本地 IPC/CEF 桥接验证

在验证命名管道、CEF 桥接或 DLL IPC 时，允许以下动作：
- 建立只读管道连接并读取首帧，不写入未知协议数据。
- 通过 `ehome://` 协议或窗口消息唤起客户端页面（如打开会话窗口、触发页面加载），不发送真实消息正文。
- 构造最小测试触发 `ehomePCSendMsg` 等已确认桥接函数，仅观察页面响应（弹窗、日志、会话窗口变化），不提交真实消息内容。
- 枚举 CEF 缓存中的 API 调用点和注册表协议命令字，用于还原参数结构和调用路径。

## 证据标准

- `quick_check = ok` 只证明快照结构一致，字段语义仍以本地 reference 的真实映射为准。
- HTTP 200 不等于全量成功；云端导出必须检查业务结果、分页结束、详情缺失和会话失败数。
- 脚本存在或静态检查通过不能代替个人聊天、群聊和九字段输出的真实只读验证。
- IPC/CEF 桥接的可行性判定必须以实际页面响应或协议回执为准，不能仅凭函数存在或静态导出声明“可行”或“不可行”。
