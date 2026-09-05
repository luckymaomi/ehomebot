# 南航 E 家协议研究进度

> 更新时间：2026-09-05（持续更新）

## 目标

恢复历史读取、原生发送和实时入站链路；发送仅在授权对象范围内验证，实时入站覆盖所有个人和群聊且不设白名单。

## 已完成

- 已读取并遵循 `AGENTS.md`、相关领域 Skill、`spec.md`、`README.md` 和根目录 `plan.md`。
- 当前在线核验：`eIM.exe` PID `21520`，进程响应正常；多个 `CefViewWing.exe` 子进程在线。
- 运行时模块清单已确认：`eIMCommon.dll` 基址 `0x67f40000`，`eIMCore.dll` 基址 `0x65800000`；对应内存映像位于 `research-output/runtime-modules/`。
- `eIMCommon.dll` Ghidra 运行时分析已确认 `SENDMSG` 构造/解析/字节序转换以及 `sendDataToServer` 的实现地址和调用形状。
- `SENDMSG` 总长度由 `len()` 返回 `0x810`；`ParseJson` 已恢复字段写入偏移（详见本文件“结构体”）。
- 现有 `eIMCore.dll` 静态工程按符号搜索未找到 `buildSendMsgReq`；`eIM.exe` 静态工程同样没有导出或明文函数名。
- 新增发送 Skill 的 Ghidra 脚本 `scripts/ghidra/GhidraFindReferences.java`，已对 `eIM.exe` 搜索 `SENDMSG::ParseJson/hton`、`sendDataToServer`、`eIMTcpSocket` 等引用；结果写入 `research-output/ghidra-exe/sendmsg-refs.txt`，待进一步解析。
- 已核验重启后的运行时采集 `sendmsg-runtime-20260904-093550.json`：PID `44676` 下 6 次人工授权发送均依次命中 `eIM.exe+0x33154e -> SENDMSG::ParseJson` 与 `eIM.exe+0x3317f3 -> SENDMSG::hton`，每次均产生四个 `0x810` 快照；采集无 Frida 错误。
- 已用只读运行时代码修正入口识别：两个调用点 `eIM.exe+0x33154e`/`+0x3317f3` 共同落在 `eIM.exe+0x3314e0`，其序言为 `push ebp; lea ebp,[esp-0x82c]; sub esp,0x82c`；旧候选 `+0x331440` 已排除。

## 结构体（已确认）

`SENDMSG` 为 x86 紧凑布局，固定 `0x810` 字节：

| 偏移 | 字段/语义 | 形式 |
| ---: | --- | --- |
| `0x00` | `senderID` | `uint32` |
| `0x04` | `senderRoleType` | `uint8` |
| `0x05` | `senderRoleID` | `uint32` |
| `0x09` | `recverRoleType` | `uint8` |
| `0x0a` | `recverID`（单聊） | `uint32` |
| `0x0e` | `sessionID` | 20 字节；群聊使用，单聊清零 |
| `0x22` | `msgID` | `uint64` |
| `0x2a` | `sessionType` | `uint8` |
| `0x2b` | `msgType` | `uint8` |
| `0x2c` | `readEcho` | `uint8` |
| `0x2d` | `allReply` | `uint8` |
| `0x2e` | `srcMsgID` | `uint64` |
| `0x36` | `sendTime` | `uint32` |
| `0x3a` | `msgTotal` | `uint8` |
| `0x3b` | `msgSeq` | `uint8` |
| `0x3c` | `msgLen` | `uint16`，ParseJson 后为 `aszMessage` 有效长度加一 |
| `0x3e` | `aszMessage` | 最多 `0x708` 字节 |
| `0x746` | `atUserType` | `uint8` |
| `0x747` | `atUserCount` | `uint8` |
| `0x748` | `atUserArry` | 最多 50 个 `int32` |

字节序转换 `hton()` 会转换整数/时间/消息 ID 字段，并在 `atUserType > 1` 时转换最多 50 个数组项。

旧快照复核确认，本次六字节 UTF-8 文本样本的 `msgLen` 为 17，`aszMessage` 有效载荷为 10 字节子头、6 字节正文和结尾 `NUL`。此前将 `0x0e` 记作 `msgLen` 是错误的，现已依据 ParseJson 反编译和六组运行时快照更正。

## 传输端点（阶段性结论）

- `com.csair.ehome.protocal` 是原始 UTF-8 `ehome:///...` 外部协议管道；通用长度前缀 JSON 会得到 `Protocol Data is invalid`，聊天网络帧经 Qt socket 进入 `WSASend`。
- `xiaoyu.eim.csair.com-<pid>`、`screenShot.eim.csair.com-<pid>`、`textpicker.eim.csair.com-<pid>` 使用长度前缀 JSON 心跳；目前没有证据表明它们承载聊天消息。
- `eIMCommon!eIMIPCClientBase::sendDataToServer` 负责通用本地 IPC JSON 帧；其对象状态字段为 `m_pLocalSocket` 和连接标志，不能直接等同于 IM 服务器发送链路。
- 登录日志显示 IM 实际 TCP 连接曾连接 `st2.ehome.csair.com:7177`；2026-09-04 的运行时采集还确认当前存在对 `198.18.0.100:7178` 的成功 Qt/`WSASend` 写入。该地址可能受本机网络代理映射影响，`SENDMSG` 的最终网络写入端点仍待同次导出调用证据确认。
- 重启后的初次采集捕获了 28 次 `Qt5Network.dll+0x7f571 -> WSASend`，但旧探针未记录时间和 `WSABUF` 长度，不能将其中任次与 `SENDMSG` 样本严格关联。
- 2026-09-04 10:43 的两位授权对象人工发送采集落盘，共记录 26 条事件；两条目标消息均为 118 字节 `0x67` 出站帧，随后收到 `SendMsgAck result:0`。离线读取当前进程 AES 状态后，两帧均解密为 101 字节明文：8 字节网络序内部头（明文总长 101、命令 `0x003d`、递增序列号）加 93 字节紧凑 SENDMSG。
- 该 93 字节紧凑帧由 `0x3e + msgLen` 的 91 字节主体和 `atUserType/atUserCount/atUserArry` 的 2 字节尾部组成；本轮样本 `msgLen=29`、`atUserCount=0`。外层为 1 字节余数 `5` 加 7 个 AES 块，使用进程期 AES-128-ECB 与零填充，前置 `0x67` 和 4 字节网络序总长 `118`。
- 静态运行时代码确认真实链路为：`+0x332540` 虚调用 -> `+0x3314e0` builder -> `+0x30e0b0` AES-128-ECB 包装 -> `+0x310000` 外层长度/类型封装 -> `+0x335fde` Qt socket 虚调用 -> `WSASend`。`eIMIPCClientBase::sendDataToServer` 仍未命中，`eIMCore.dll` 尚无同次调用证据。

## 研究阶段记录

1. 静态 `sendmsg-refs.txt` 当前只有检索元数据、没有可用函数引用；运行时代码显示 Common DLL 调用经 `eIM.exe` 内部解密跳板，后续以运行时入口和调用方证据为准。
2. 已使用发送 Skill 的 `scripts/capture/capture_sendmsg_runtime.py/.js` 完成只读 `SENDMSG` 快照与调用点采集；新增 `scripts/runtime/inspect_sendmsg_callsite.py/.js` 从该采集自动解析调用门和共享内部入口。
3. 使用发送 Skill 的 `scripts/runtime/capture_sendmsg_dispatch.py/.js` 直接记录 `SENDMSG::ParseJson/hton/len`、真实 builder、分派器、AES 包装、外层封装、`eIMIPCClientBase::sendDataToServer` 与 `WSASend`；真实发送由客户端原生分派触发。
4. 已完成不改内存的 AES 明密文闭合验证；真实发送阶段改用客户端日志的 `buildSendMsgReq` 和精确 ACK 作为最终结果证据。

## 约束与风险

- 发送对象只允许“陈明旺”“杂多”“刘玉琨”；真实凭据和聊天正文不得提交 Git。
- `buildSendMsgReq` 日志函数名不等同于独立二进制入口；发送器仅将其作为客户端实际构建请求的结果日志，与 runtime 分派预检和精确 ACK 共同验收。
- 研究产物放在被忽略的 `research-output/`；本进度文件用于跨窗口恢复，不记录 token 或正文。

## 研究脚本整理（2026-09-04）

- `.agents/skills/eim-history-export/scripts` 持有认证采集、本地 SQLite/WAL 快照和云端历史导出。
- `.agents/skills/eim-protocol-send/scripts` 按 `capture`、`ipc`、`protocol`、`runtime`、`ghidra` 五类保存原生发送与候选入口工具，并由 `scripts/README.md` 建立索引。
- `.agents/skills/eim-realtime-inbound/scripts` 持有 CEF 入站桥检查和历史传输元数据探针。
- 发送 Skill 的 `scripts/capture/capture_sendmsg_runtime.py` 已完成动态 PID/导出发现自检；Frida 错误记录和 `Ctrl+C` 后 JSON 落盘已验证。
- 发送 Skill 的 `scripts/runtime/inspect_sendmsg_callsite.py/.js` 动态验证 PID/ASLR，并同时识别标准帧和大栈帧入口；其 2026-09-04 本机自检已确认共同入口 `+0x3314e0`。
- 发送 Skill 的 `scripts/runtime/inspect_runtime_code.py/.js` 按模块偏移只读反汇编当前代码页，已确认 builder、分派器、AES 包装和外层封装的参数/返回形状。
- 发送 Skill 的 `scripts/runtime/capture_sendmsg_dispatch.py/.js` 记录 SENDMSG 导出、builder、分派器、AES、外层封装、本地 IPC 和 `WSASend`；二进制内容保存到被忽略的 `research-output/`，终端和 Git 保留元数据与哈希。
- 发送 Skill 的 `scripts/runtime/capture_im_crypto_state.py` 与 `analyze_sendmsg_frames.py` 只读保存当前进程 AES-128 会话状态并闭合已采集网络帧。

## 已完成验证

- 已用先前只读探针完成 builder、分派器、AES、外层封装和 `WSASend` 的链路闭合；当前发送器不再重复挂接异步网络层，避免影响客户端线程。
- `eIMCore.dll` 是否参与上层投递不影响已确认的 `eIM.exe` 分派路径，保持为历史研究记录，不作为发送器前置条件。
- 已在重登录后的运行态完成一次三目标受控发送，未猜参数、未重放网络帧或复制会话密钥。

## 授权发送完成与崩溃修复（2026-09-04）

- 正式发送适配器 `src/channels/outbound/native/protocol.py/.js`：发送前动态确认当前 eIM PID、`8.16.020` 版本和 `eIM.exe` SHA-256，使用 SQLite/WAL 一致快照唯一映射当前账号、两个私聊对象和群会话，并按本地消息记录恢复消息 ID。
- 发送正文只从被忽略的 `research-output/authorized-send-content.txt` 读取；脚本不接受白名单外目标，原始 SENDMSG 预检帧只落盘到 `research-output/`。
- 真实发送已在重登录后的 PID `13796` 完成：私聊“陈明旺”、私聊“刘玉琨”和群聊“杂多”各一条，三条消息均有唯一 `buildSendMsgReq` 日志和精确 `SendMsgAck result:0`。完整证据位于 ignored 的 `authorized-send-20260904-143722.json` 及其 runtime 文件。
- 崩溃复盘：在 `eIM.exe+0x30f753` 单字节 `ret` 上挂接会直接失败；随后在 `+0x30f73a` 中间 `call eax` 指令挂接的测试于 14:29 触发客户端退出（WER `ucrtbase.dll+0x2da71`, `0xc0000409`, fast-fail `7`）。该方案已撤销。
- 稳定方案只挂接完整 thunk `+0x30f73a` 的入口/返回，在客户端原线程同步构造 QJsonObject 并调用分派器 `command=61`；移除主动 Qt 析构、AES/WSASend/中间指令挂点，脚本在原生返回后延迟 5 秒安全卸载。
- 新增 `--health-only` 只做挂接、自然上下文捕获和安全卸载；新 PID 健康测试通过，真实发送后连续观察 60 秒 `Responding=True`，未再次退出。

## Skill 职责重构（2026-09-04）

- `eim-history-export` 负责本地 SQLite/WAL 与云端漫游历史导出，统一输出九字段 NDJSON。
- `eim-protocol-send` 负责 SENDMSG、客户端原线程 `command=61` 分派、IM AES/Qt socket 证据和精确 ACK 验收。
- `eim-realtime-inbound` 负责所有个人及群聊的 MSGNOTICE、`parseMsgNotice`、`getNoticeFromIm` 和进程内实时事件监听研究。
- `ehome2api-task-plan` 负责 owner 启用专业模式后的根目录 `plan.md` 任务合同。
- 历史实时实现已在 `eim-realtime-inbound/references/eim-realtime-inbound.md` 记录：`17b6147` 的 Npcap/TCP 重组/AES 解密验证了传输层实时消费，业务 `MSGNOTICE` 字段继续以真实个人入站样本校准。
- `scripts/sync_protocol_docs.py` 动态扫描全部仓库 Skill 的 `SKILL.md` 与 `references/**/*.md`，按路径稳定排序生成合并文档。

## 实时入站监听（2026-09-04）

- 正式统一监听器 `src/channels/eim/native/listener.py/.js` 动态附加当前唯一 `eIM.exe`，在 `eIMCommon.dll!MSGNOTICE::ntoh` 返回后只读 `0x758` 字节结构；同一进程内同时覆盖所有个人和群聊，不读取或轮询数据库、不使用 UIA、不发送消息。
- 三条初始个人文本样本以及随后各一条个人、群聊文本样本均已稳定捕获，并与同毫秒的 `parseMsgNotice`、`MsgNoticeToDB`、`buildMsgNoticeAckReq` 和 UI 日志完成对账；会话类型、会话 ID、发送人、接收人、消息 ID、消息类型、发送时间和正文一致，按 Ctrl+C 停止后客户端仍在线并响应。真实 ID 和正文仅保存在 ignored 的 `research-output/realtime-msgnotice-*.ndjson`。
- `MSGNOTICE` 个人和群聊布局已确认：`senderID@0x00`、`receiverID@0x04`、`senderRoleType@0x08`、`senderRoleID@0x09`、`receiverRoleType@0x0d`、`receiverRoleID@0x0e`、群会话 `sessionID@0x12[20]`、`messageID@0x26`、`sessionType@0x2e`、`messageType@0x33`、`messageLength@0x45`、`sendTime@0x47`、正文缓冲区 `0x4f`。
- 首轮运行发现当前 Frida 没有 `Process.enumerateModulesSync()`；脚本增加 `Process.enumerateModules()` 回退后，两轮真实附加均成功挂接且 `frida_error_count=0`，停止后客户端保持响应。实时个人和群聊文本入站监听已经完成验收。

## EhomeBot Runtime 验证（2026-09-05）

- 正式监听器同时观察 MSGNOTICE 入站与 SENDMSG 出站，统一消息合同通过 `direction + origin` 区分对方消息、本人命令和机器人自动投递。
- 已在授权私聊“刘玉琨”通过原生链路发出本人状态命令。终端依次显示 `[本人命令]`、`[生成回复]`、`[自动发送]` 和 `[发送成功] ACK result:0`，证明发送关联项可跨越发送子进程返回与监听消费的竞态窗口。

## 自然语言日程

- 斜杠命令现采用命令名紧随斜杠的形式：`/help`、`/status`、`/stop`、`/clear`、`/总结 X天`、`/总结 全部` 和 `/work <自然语言>`。旧 `/ <命令>` 与紧凑 `/总结3天` 已删除并由反向测试保护。
- `/work` 使用 SiliconFlow 可调用的 `schedule_create`、`schedule_list` 和 `schedule_delete` 工具管理当前会话；工具未执行成功时 Runtime 明确失败且不投递模型生成的确认文字。
- `scheduled_tasks` 和 `scheduled_triggers` 已接入当前账号 `runtime.sqlite3`。单次、分钟间隔、IANA 时区每日任务、并发唯一触发、崩溃恢复和失败重试已通过自动测试。
- 到期处理只使用已持久化的提醒正文，通过稳定 `schedule:<trigger_id>` 来源键进入 DeliveryQueue，不再次调用模型。
- 真实验收脚本 `tests/real_tests/run_liuyukun.py` 已迁移为完整消息监听、Runtime、SiliconFlow 工具、原生投递和客户端健康链路，目标固定为唯一私聊“刘玉琨”。
- 首轮真实验收发现长总结的 SENDMSG 回显约在登记 30 秒后到达，超过原关联窗口；入队与回显正文的长度和 SHA-256 完全一致。出站关联窗口已调整为覆盖原生发送完整超时，同一 delivery 的重试登记保持唯一。
- 调整后向“刘玉琨”真实投递 165 字关联验证消息，监听器将其识别为 `outbound + automation` 并取得 `SendMsgAck result:0`。
- 本人命令和 Runtime 自动回复各取得一次唯一 `SendMsgAck result:0`；自动回复未再次进入 Runtime。结束机器人后 `eIM.exe` 仍为 `Responding=True`。
- 本机终端与 `.ehomebot/logs/` 保留完整消息、工具结果和处理状态；密钥、账号运行数据、日志与真实正文均位于 Git 忽略路径。

## 常驻消息传输（2026-09-05）

- 生产应用改为只创建一个 `EimSession`，一次 attach/load 后在同一脚本中观察 MSGNOTICE、SENDMSG，并在已确认的完整 thunk 客户端原线程中分派 `command=61`。
- `EimMessageSource` 改为订阅宿主事件，`EimOutboundSender` 改为调用宿主发送；两者不再启动 `listener.py` 或 `protocol.py` 子进程，生产发送也不再等待固定 5 秒卸载。
- `channels/eim/send.py` 成为会话路由、单调消息 ID 和客户端日志 ACK 的唯一 owner。产品发送会话只由当前账号白名单控制；测试对象仅由真实测试脚本限制，不构成产品硬编码范围。每条消息必须唯一命中 builder 与 `SendMsgAck result:0`。
- 常驻会话通过 `WM_NULL` 唤醒已捕获的客户端消息泵，启动时一次性预热三库路由与消息 ID 状态；后续连续两条真实测试消息分别在 `0.266s` 和 `0.219s` 内完成，且全程 `attach=1`、`load=1`、每条唯一 builder/ACK、自动发送回显正确，结束后客户端保持响应。
- 应用生命周期统一持有常驻会话；PID/账号变化、Frida detach、脚本错误、启动超时和终端停止只保留一个停止原因，关闭操作幂等。
- 自动测试已覆盖单次 attach/load、连续与并发请求隔离、重复 ACK 拒绝、停止后拒绝发送、入站/出站共享、本人命令白名单约束和生产零消息子进程；真实两消息延迟验收已通过。
