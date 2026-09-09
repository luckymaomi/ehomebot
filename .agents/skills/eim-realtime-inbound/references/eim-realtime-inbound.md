# eIM 实时入站事件事实

## 目标与范围

底层监听当前账号收到的所有个人和群聊新消息，范围覆盖全部联系人和群会话；产品 Runtime 再按当前账号白名单和群聊规则决定是否回复。个人和群聊入站消息均已使用同一监听器完成真实样本验证。

实时监听来源固定为客户端正在处理的进程内事件流。事件负责及时触发；消息正文、类型结构、附件标识和撤回原文以事件中的稳定会话与消息 ID 回查云端 `queryMsgSession` / `queryRoamingDetail`，SQLite/WAL 只用于路由和事后对账。验证期间可在 Git 忽略的 `research-output/` 中保留正文和真实字段；可提交文档记录协议布局、脱敏证据和结论。

`EimSession` 将监听器的 `message_notice` 协议事件交给 `src/channels/eim/stream.py`，再由 `src/channels/inbound/eim.py` 映射为稳定 `MessageEvent`；`core.runtime.BotRuntime` 继续完成去重、策略、上下文、AI 和投递。该边界不会把 Frida、原始 `sessionType` 或结构体偏移泄露给核心运行时。

## 防撤回触发

产品 Runtime 把 `message_type = 50` 作为撤回触发事件，只处理当前账号 `allowlist.toml` 中启用的个人与群聊，且 `[features].anti_recall_enabled` 默认开启，手动设为 `false` 时关闭。对方 `inbound + remote` 与本人桌面手动发送或跨设备同步的 `outbound + operator` 都会触发，方便 owner 用本人消息直接验收；`outbound + automation` 排除。触发后不采用 MSGNOTICE 正文，也不进入普通消息同步或 AI；Runtime 查询当前会话的云端最新详情，优先用事件消息 ID 匹配云端撤回记录，未命中时只在同撤回者和 120 秒范围内选择最近记录。云端详情尚未落地时最多重试 5 次、每次 1 秒，取得 `source_text` 后先向原会话发送防撤回提示；第一条投递成功后再使用独立情话 Provider 发送第二条消息。情话 Provider 不复用普通舔狗日记 Provider；第一条发送失败不请求情话，情话失败不影响第一条结果。

当前仍缺少同一次真实撤回的 MSGNOTICE 与云端详情配对样本，因此 `message_type = 50` 的实时到达及事件 `message_id` 是否等于云端撤回 `dwMsgId` 是待真机验收项，不写成已确认布局事实。使用随 Skill 提交的 `scripts/runtime/verify_cloud_history_features.py` 分析 EhomeBot 私有运行日志；脚本会记录两类 ID 的等值关系，并分别核验防撤回提示与 `anti_recall_qinghua` 第二条情话的发送状态，正文和真实 ID 只保存到 `research-output/`。

## 历史实现复核

历史提交 `17b6147` 曾实现 Npcap 被动消费 eIM TCP 长连接、按 TCP 序号重组、从登录抓包恢复会话 AES 密钥并实时解密 NDJSON。短测成功解出自然控制帧，确认网络传输层具备被动实时消费能力；当时尚无个人或群聊真实 `MSGNOTICE` 样本。该工具随后在 `8c3accb` 中删除，当前进程内监听器已经完成两类样本验证。

同一时期的 `watch_local_messages.py` 是 SQLite/WAL 变更检测器，可发现个人和群聊新增记录，现作为历史字段映射与结果对账材料。

## 当前候选

### MSGNOTICE 原生事件

历史客户端日志稳定记录每条入站消息依次经过：

```text
eIMRecvWorker::parseMsgNotice
eIMDBTaskBase::MsgNoticeToDB
eIMSendWorker::buildMsgNoticeAckReq
```

当前 `eIMCommon.dll` 动态导出包括：

```text
MSGNOTICE::Assignment(QByteArray const&)
MSGNOTICE::ntoh()
MSGNOTICE::len()
MSGNOTICE::GetHeadAddr()
```

`MSGNOTICE::len()` 返回 `0x758`。`ntoh()` 是完整稳定导出，生产 `EimSession` 加载的统一脚本在其返回后只读结构体，保持参数、内存、返回值和客户端控制流不变。监听器按 `sessionType` 输出统一 `message_notice`，并与 SENDMSG 观察及原线程发送共用一次 attach/load。独立 `native/listener.py` 仅用于监听研究。

2026-09-04 的个人和群聊实时样本已与同毫秒的 `parseMsgNotice`、`MsgNoticeToDB`、`buildMsgNoticeAckReq` 和 UI 日志对齐：会话类型、会话 ID、发送人 ID、接收人 ID、消息 ID、消息类型、发送时间和正文均一致。停止监听后 eIM 进程仍在线并响应。首次运行还暴露当前 Frida 不提供 `Process.enumerateModulesSync()`；监听器现优先使用该 API，并在缺失时回退到 `Process.enumerateModules()`，复测无 Frida 错误。

2026-09-05 的同账号手机跨设备同步样本补充确认两种原始类型。私聊文字、图片、语音、视频均为 `sessionType=3`：`senderID`、`receiverID`、`senderRoleID` 都是当前账号，联系人会话位于 `receiverRoleID`，数据库规范化为个人 `sessionType=0`。群聊四类样本均为 `sessionType=4`：三项当前账号字段关系相同，固定 `sessionID` 是目标群，数据库规范化为群聊 `sessionType=1`。两类视频原始 `messageType=4` 均落库为视频类型 `3`。

生产映射只接受上述已确认布局。手机同步必须同时核验三项当前账号字段，私聊取 `receiverRoleID`、群聊取固定 `sessionID`，并映射为 `outbound + operator`；不完整或身份不匹配的事件拒绝进入 Runtime。手机同步 ID 不推进桌面发送消息 ID 高水位，避免跨设备数值族阻塞。远端 `0/1` 继续映射为 `inbound + remote`。

### CEF getNoticeFromIm

缓存页面通过 `window.ehomePCBridge.registerJsFunc` 注册 `getNoticeFromIm`，载荷类型 `msgNotice` 进入页面消息处理。当前 eIM/CefViewWing 的 remote debugging 端口处于关闭状态，`getNoticeFromIm` 由现有内嵌页面接收。该路径适合在获得稳定页面执行上下文后作为订阅入口。

### 命名管道与传输探针

`com.csair.ehome.protocal` 承载原始 UTF-8 `ehome:///...` 外部协议。其余已见管道分别服务小鱼、截图和文字拾取子系统，当前观测帧为长度前缀 JSON 心跳。

通用 Winsock/WebSocket 元数据探针在已有人工入站样本期间产生挂接记录；实际 IM 网络写入由 Qt socket 完成。`scripts/runtime/probe_transport_metadata.py` 保留用于传输边界复核。

## MSGNOTICE 结构

构造函数、`ntoh()` 反汇编以及个人和群聊真实样本共同确认以下紧凑布局：

| 偏移 | 字段 | 形式与状态 |
| ---: | --- | --- |
| `0x00` | `senderID` | `uint32`，个人、群聊和两类手机同步样本已确认 |
| `0x04` | `receiverID` | `uint32`，个人、群聊和两类手机同步样本已确认 |
| `0x08` | `senderRoleType` | `uint8` |
| `0x09` | `senderRoleID` | `uint32` |
| `0x0d` | `receiverRoleType` | `uint8` |
| `0x0e` | `receiverRoleID` | `uint32`，手机私聊同步中的联系人会话 ID |
| `0x12` | `sessionID` | 固定 20 字节，群聊及手机群聊同步样本已确认 |
| `0x26` | `messageID` | `uint64`，个人、群聊和两类手机同步样本已确认 |
| `0x2e` | `sessionType` | `uint8`；`0` 远端个人、`1` 远端群聊、`3` 手机私聊同步、`4` 手机群聊同步 |
| `0x33` | `messageType` | `uint8`，文字为 `0`；手机同步图片 `1`、语音 `2`、视频 `4` 已对账 |
| `0x45` | `messageLength` | `uint16`，个人和群聊文本样本已确认 |
| `0x47` | `sendTime` | `uint32`，个人、群聊和两类手机同步样本已确认 |
| `0x4f` | `message` | 最多约 `0x708` 字节；普通文本含 10 字节零子头，部分帧带结尾 NUL |
| `0x757` | 辅助字节 | `ntoh()` 按有效长度更新 |

采集器动态发现当前唯一 `eIM.exe`、模块和导出，按模块偏移处理 ASLR。异常字段输出诊断事件并跳过，所有读取保持在 `0x758` 结构边界内；输出按稳定 `messageID` 去重并写入被忽略的 `research-output/`。
