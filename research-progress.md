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

## 结构体（已确认）

`SENDMSG` 为 x86 紧凑布局，固定 `0x810` 字节：

| 偏移 | 字段/语义 | 形式 |
| ---: | --- | --- |
| `0x00` | `senderID` | `uint32` |
| `0x04` | `senderRoleType` | `uint8` |
| `0x05` | `senderRoleID` | `uint32` |
| `0x09` | `recverRoleType` | `uint8` |
| `0x0a` | `recverID`（单聊） | `uint32` |
| `0x0e` | `msgLen` | `uint16`，解析后为正文长度加一 |
| `0x22` | `msgID` | `uint64` |
| `0x2a` | `sessionType` | `uint8` |
| `0x2b` | `msgType` | `uint8` |
| `0x2c` | `readEcho` | `uint8` |
| `0x2d` | `allReply` | `uint8` |
| `0x2e` | `srcMsgID` | `uint64` |
| `0x36` | `sendTime` | `uint32` |
| `0x3a` | `msgTotal` | `uint8` |
| `0x3b` | `msgSeq` | `uint8` |
| `0x3e` | `aszMessage` | 最多 `0x708` 字节 |
| `0x746` | `atUserType` | `uint8` |
| `0x747` | `atUserCount` | `uint8` |
| `0x748` | `atUserArry` | 最多 50 个 `int32` |

字节序转换 `hton()` 会转换整数/时间/消息 ID 字段，并在 `atUserType > 1` 时转换最多 50 个数组项。

## 传输端点（阶段性结论）

- `com.csair.ehome.protocal` 是原始 UTF-8 `ehome:///...` 外部协议管道，不接受通用长度前缀 JSON，也不是聊天二进制发送总线。
- `xiaoyu.eim.csair.com-<pid>`、`screenShot.eim.csair.com-<pid>`、`textpicker.eim.csair.com-<pid>` 使用长度前缀 JSON 心跳；目前没有证据表明它们承载聊天消息。
- `eIMCommon!eIMIPCClientBase::sendDataToServer` 负责通用本地 IPC JSON 帧；其对象状态字段为 `m_pLocalSocket` 和连接标志，不能直接等同于 IM 服务器发送链路。
- 登录日志显示 IM 实际 TCP 连接曾连接 `st2.ehome.csair.com:7177`；`SENDMSG` 的最终网络写入端点仍待用调用栈/运行时证据确认。

## 当前进行中

1. 解析 `research-output/ghidra-exe/sendmsg-refs.txt`，确认 `eIM.exe` 是否直接构造 `SENDMSG` 或仅通过其他模块转发。
2. 使用新增的 `scripts/capture/capture_sendmsg_runtime.py/.js` 做非修改 Frida 调用链探测，记录 `SENDMSG` 相关调用的返回地址、模块相对偏移和 `0x810` 字节快照。
3. 结合 `eIMTcpSocket`/网络写入函数定位实际发送端点；不使用 UIA 自动化触发发送。
4. 在证据足够后再构造一帧并限定一次授权对象验证；成功标准为客户端 `SendMsgAck result:0`。

## 约束与风险

- 发送对象只允许“陈明旺”“杂多”“刘玉琨”；真实凭据和聊天正文不得提交 Git。
- `buildSendMsgReq` 当前仍是“待定位”，不能把日志函数名当作已找到的二进制入口。
- 研究产物放在被忽略的 `research-output/`；本进度文件用于跨窗口恢复，不记录 token 或正文。

## 研究脚本整理（2026-09-04）

- 已将 `.agents/skills/eim-message-research/scripts` 按 `capture`、`database`、`cloud`、`ipc`、`protocol`、`runtime`、`ghidra` 七类整理，新增目录说明文件 `scripts/README.md`。
- 已同步技能文档、事实引用和生成 API 文档中的脚本路径；跨目录 Python 导入与仓库根目录发现逻辑已适配。
- `scripts/capture/capture_sendmsg_runtime.py` 已完成动态 PID/导出发现自检；修复 Frida 实例导出 API 兼容问题，并增加 Frida 错误记录和 `Ctrl+C` 后 JSON 落盘。

## 当前待验证

- 继续分析 `research-output/ghidra-exe/sendmsg-refs.txt`，定位 `buildSendMsgReq` 的真实内部入口。
- 重启后重新采集一次授权发送调用，确认 `SENDMSG` 快照、调用方和最终网络发送边界的对应关系。
- 在确认结构体和真实传输端点后，再对授权对象执行一次受控二进制帧验证。
