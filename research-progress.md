# 南航 E 家发送协议研究进度

> 更新时间：2026-09-04（持续更新）

## 目标

在不依赖 UIA 的前提下，恢复 `SENDMSG` 帧布局，定位真实发送调用链和传输端点，并仅在授权对象“陈明旺”“杂多”“刘玉琨”范围内完成一次真实验证。

## 已完成

- 已读取并遵循 `AGENTS.md`、两份相关 Skill、`spec.md`、`README.md` 和根目录 `plan.md`。
- 当前在线核验：`eIM.exe` PID `21520`，进程响应正常；多个 `CefViewWing.exe` 子进程在线。
- 运行时模块清单已确认：`eIMCommon.dll` 基址 `0x67f40000`，`eIMCore.dll` 基址 `0x65800000`；对应内存映像位于 `research-output/runtime-modules/`。
- `eIMCommon.dll` Ghidra 运行时分析已确认 `SENDMSG` 构造/解析/字节序转换以及 `sendDataToServer` 的实现地址和调用形状。
- `SENDMSG` 总长度由 `len()` 返回 `0x810`；`ParseJson` 已恢复字段写入偏移（详见本文件“结构体”）。
- 现有 `eIMCore.dll` 静态工程按符号搜索未找到 `buildSendMsgReq`；`eIM.exe` 静态工程同样没有导出或明文函数名。
- 新增 Ghidra 脚本 `scripts/ghidra/GhidraFindReferences.java`，已对 `eIM.exe` 搜索 `SENDMSG::ParseJson/hton`、`sendDataToServer`、`eIMTcpSocket` 等引用；结果写入 `research-output/ghidra-exe/sendmsg-refs.txt`，待进一步解析。
- 已核验重启后的运行时采集 `sendmsg-runtime-20260904-093550.json`：PID `44676` 下 6 次人工授权发送均依次命中 `eIM.exe+0x33154e -> SENDMSG::ParseJson` 与 `eIM.exe+0x3317f3 -> SENDMSG::hton`，每次均产生四个 `0x810` 快照；采集无 Frida 错误。
- 已用只读运行时代码解析发现两个调用点附近共享最近标准栈帧候选 `eIM.exe+0x331440`（当前 ASLR 基址 `0x4a0000`）。该代码范围的帧尾在 `hton` 后处理 Qt 缓冲对象并以 `ret 8` 返回，但 2026-09-04 的后续人工发送采集未命中该入口，因此它只能作为待验证候选，不能断言为构造函数入口、日志中的 `buildSendMsgReq` 或最终网络发送函数。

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

- `com.csair.ehome.protocal` 是原始 UTF-8 `ehome:///...` 外部协议管道，不接受通用长度前缀 JSON，也不是聊天二进制发送总线。
- `xiaoyu.eim.csair.com-<pid>`、`screenShot.eim.csair.com-<pid>`、`textpicker.eim.csair.com-<pid>` 使用长度前缀 JSON 心跳；目前没有证据表明它们承载聊天消息。
- `eIMCommon!eIMIPCClientBase::sendDataToServer` 负责通用本地 IPC JSON 帧；其对象状态字段为 `m_pLocalSocket` 和连接标志，不能直接等同于 IM 服务器发送链路。
- 登录日志显示 IM 实际 TCP 连接曾连接 `st2.ehome.csair.com:7177`；2026-09-04 的运行时采集还确认当前存在对 `198.18.0.100:7178` 的成功 Qt/`WSASend` 写入。该地址可能受本机网络代理映射影响，`SENDMSG` 的最终网络写入端点仍待同次导出调用证据确认。
- 重启后的初次采集捕获了 28 次 `Qt5Network.dll+0x7f571 -> WSASend`，但旧探针未记录时间和 `WSABUF` 长度，不能将其中任次与 `SENDMSG` 样本严格关联。
- 2026-09-04 10:13 的两位授权对象人工发送采集正常落盘，共记录 25 次 `WSASend`；其中 `198.18.0.100:7178` 上出现 2 次 38 字节、4 次 54 字节和 4 次 102 字节成功写入。客户端日志进一步确认四次 `eIMSendWorker::buildSendMsgReq` 与四次 102 字节写入逐条同毫秒或相差 1 ms，随后 38–77 ms 内分别收到 `SendMsgAck result:0`，因此已确认本次每条文本发送对应一条 102 字节出站帧。`eIM.exe+0x331440` 候选入口仍未命中，不能据此给它命名。

## 当前进行中

1. 静态 `sendmsg-refs.txt` 当前只有检索元数据、没有可用函数引用；运行时代码显示 Common DLL 调用经 `eIM.exe` 内部解密跳板，后续以运行时入口和调用方证据为准。
2. 已使用 `scripts/capture/capture_sendmsg_runtime.py/.js` 完成非修改 `SENDMSG` 快照与调用点采集；新增 `scripts/runtime/inspect_sendmsg_callsite.py/.js` 从该采集自动解析调用门和共享内部入口。
3. 使用 `scripts/runtime/capture_sendmsg_dispatch.py/.js` 直接记录已确认的 `SENDMSG::ParseJson/hton/len` 导出调用，并并行观察候选入口、`eIMIPCClientBase::sendDataToServer` 与 `WSASend` 的时间、长度和对端元数据；不使用 UIA 自动化触发发送。
4. 取得上层投递者与网络边界的同次证据后，再判断是否已满足构造一帧并限定一次授权对象验证的条件；成功标准仍为客户端 `SendMsgAck result:0`。

## 约束与风险

- 发送对象只允许“陈明旺”“杂多”“刘玉琨”；真实凭据和聊天正文不得提交 Git。
- `buildSendMsgReq` 当前仍是“待定位”，不能把日志函数名当作已找到的二进制入口。
- 研究产物放在被忽略的 `research-output/`；本进度文件用于跨窗口恢复，不记录 token 或正文。

## 研究脚本整理（2026-09-04）

- 已将 `.agents/skills/eim-message-research/scripts` 按 `capture`、`database`、`cloud`、`ipc`、`protocol`、`runtime`、`ghidra` 七类整理，新增目录说明文件 `scripts/README.md`。
- 已同步技能文档、事实引用和生成 API 文档中的脚本路径；跨目录 Python 导入与仓库根目录发现逻辑已适配。
- `scripts/capture/capture_sendmsg_runtime.py` 已完成动态 PID/导出发现自检；修复 Frida 实例导出 API 兼容问题，并增加 Frida 错误记录和 `Ctrl+C` 后 JSON 落盘。
- `scripts/runtime/inspect_sendmsg_callsite.py/.js` 只读取已有采集所指向的进程代码页，动态验证 PID/ASLR 后输出调用门、公共入口候选和帧尾；其 2026-09-04 本机自检已正常落盘。
- `scripts/runtime/capture_sendmsg_dispatch.py/.js` 记录 SENDMSG 导出调用、候选入口、本地 IPC 和 `WSASend`；owner 已在 2026-09-04 明确授权读取结构体、参数和网络负载，二进制内容仅保存到被忽略的 `research-output/`，终端和 Git 只保留元数据与哈希。首次人工采集暴露了候选入口未命中的证据，探针已改为以确认导出为权威观测点。

## 当前待验证

- 对一次授权发送采集构造入口的外层调用方和带时间/长度的网络边界，确认 `SENDMSG` 快照、投递者和最终网络发送边界的对应关系。
- 继续检查 `eIMCore.dll` 是否参与该上层投递，而不把 `buildSendMsgReq` 日志文本当作二进制符号或入口。
- 在确认结构体和真实传输端点后，再对授权对象执行一次受控二进制帧验证。
