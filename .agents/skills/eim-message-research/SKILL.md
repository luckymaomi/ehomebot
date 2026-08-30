---
name: eim-message-research
description: 研究或实现已授权 Windows 南航 e 家客户端的只读会话与消息提取。涉及 eIM 进程、加密 SQLite/WAL、联系人和群成员映射、消息正文还原、规范化、实时捕获或个人/群聊摘要时使用。
---

# eIM 消息研究

用于从本机已登录的南航 e 家 Windows 客户端取得真实消息事实，并形成可供个人聊天摘要和群聊摘要消费的规范化记录。

## Reference 路由

- 涉及安装环境、数据库变换、WAL 合并、表结构、字段映射或消息类型时，完整读取 [eIM 本地数据库事实](references/eim-database.md)。
- 涉及漫游消息接口、服务器地址、请求参数、分页游标、响应结构或认证方式时，完整读取 [eIM 云端接口事实](references/eim-cloud-api.md)。
- 同时涉及历史补齐与本地实时捕获时，两份 reference 都要读取，并以 `message_id` 汇合去重。
- 正式修改项目实现、测试、事实文档或运行配置时，同时使用 `ehome2api-dev`。
- 新确认的本地数据库或云端接口事实必须立即写入对应 reference；尚未复现的判断明确标为待验证，不能写成稳定契约。

## 共同行为

1. 先确认正在运行的 `eIM.exe` 路径和版本，再动态定位账号级 `db\msg.db` 与 `db\contact.db`，不写死当前员工号或目录名。
2. 只从同一时点的主库与 WAL 重建事务一致的内存快照；通过 SQLite 完整性检查后才读取业务行。
3. 格式参数必须从当前数据库推导，不写死变换密钥、账号、文件大小、行数或一次消息样例。
4. 先把消息与联系人库映射为统一记录：`conversation_type`、`conversation_id`、`conversation_title`、`sender_id`、`sender_name`、`sent_at`、`message_id`、`message_type`、`text`。
5. 个人聊天和群聊分别用真实本地数据验证；群聊的每条消息必须保留实际发送人，不能只保留群名称。
6. 实时读取使用稳定游标与消息唯一标识去重，不能只根据文件修改时间判断新增消息。
7. 数据提取与 AI 摘要分层：提取层拥有数据库解码、身份映射和消息规范化；摘要层只消费规范化记录。
8. 真实验证允许向 owner 展示当前授权范围内的聊天正文，但真实正文、员工号、姓名、派生密钥、令牌和原始数据库不得进入代码、测试、文档、skill 或 Git。

## 只读边界

- `D:\ehome` 安装目录、eIM 进程、源数据库、WAL、SHM 和应用配置始终只读。
- 不注入进程、不修改二进制、不发送消息、不调用写接口、不改变客户端状态。
- 优先在内存中重建 SQLite；确需临时文件时只放系统临时目录，结束后删除。
- 生产输出默认只保留在本机系统临时目录或仓库中已被 Git 忽略的 `research-output/`；测试和 fixture 只使用虚构身份与虚构消息。

## 调查脚本

- `scripts/capture_cloud_api.ps1`：用 mitmproxy Local Capture 被动保存 eIM 历史消息 HTTP 流量，默认输出到系统临时目录；运行前后检查登录状态。
- `scripts/dump_cloud_flows.py`：配合 `mitmdump -nr` 输出抓包中的完整请求和响应。输出含真实标识符和认证材料，禁止重定向到仓库目录。
- `scripts/summarize_cloud_flows.py`：只汇总表单、Header、JSON 类型、长度和序列化结构，适合复核协议不变量。
- `scripts/analyze_cloud_crypto.py`：离线检查请求信封、常见散列候选、响应密文分块和解密候选，不主动发送网络请求。
- `scripts/decrypt_cloud_capture.py`：利用当前客户端已确认的确定性 PRNG 序列，从 `signature` 精确恢复每请求随机串并离线解密 `data` 与 `objRes`；默认只输出结构，显式开启的明文输出不得重定向到仓库。
- `scripts/summarize_ehome_envelopes.py`：跨接口汇总四字段 Ehome HTTP 信封，比较业务 JSON 结构、密文长度和 Header 认证载体。
- `scripts/summarize_cloud_messages.py`：离线解密漫游详情并汇总 `aszMsgContent` 的 Base64、长度、二进制头和文本解码规律；显式开启的明文输出不得重定向到仓库。
- `scripts/invoke_cloud_read.ps1` 与 `scripts/probe_cloud_read.py`：从仓库外抓包在内存中恢复当前认证，生成全新加密信封，并只允许显式指定的历史查询路由；默认不复用业务 JSON，调用前后检查登录状态。
- `scripts/export_cloud_history.ps1` 与 `scripts/export_cloud_history.py`：从本地只读快照枚举当前个人/群会话，以包含式时间游标分页获取云端索引和详情，按 `message_id` 去重后逐页刷新九字段 NDJSON；默认输出到被 Git 忽略的根目录 `research-output/`，也可指定仓库外路径或按会话限制页数。
- `scripts/inspect_eim_log.py`：按 GB18030 读取当前 eIM 主日志，并按正则、尾部行数和上下文筛选原始事件。
- `scripts/eim_sqlite_snapshot.py` 与 `scripts/inspect_local_messages.py`：只读重建主库与已提交 WAL 的一致内存快照，通过 `quick_check` 后检查 schema 或筛选规范化消息。
- `scripts/watch_local_messages.ps1` 与 `scripts/watch_local_messages.py`：动态发现当前账号，以文件状态触发一致内存快照，通过重叠时间窗和 `message_id` 去重持续输出个人/群聊新增消息；默认从启动时刻向后监听并逐条刷新到 `research-output/`。
- 脚本文件可以进入 Git；`.mitm`、`.pcap`、数据库、转储和原始日志始终只保留在仓库外，脚本运行输出只能位于仓库外或被 Git 忽略的 `research-output/`，绝不能进入 Git。

## 证据标准

- 只还原出 SQLite 文件头，仅能证明文件头变换，不代表整个数据库可用。
- 重建快照的 `PRAGMA quick_check = ok` 只证明结构一致，不自动证明业务字段映射正确。
- 字段语义必须同时有 schema 证据和代表性真实行或界面对应关系才能确认。
- 实时能力必须在 eIM 正常运行期间观察到一条新提交消息恰好输出一次，才能声明通过。
