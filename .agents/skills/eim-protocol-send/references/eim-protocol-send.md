+++
title = "eIM 原生协议发送与候选入口事实"
supported_client = "eIMSetupWindows_8.16.020"
description = "记录 eIM command=61 原生分派、SENDMSG 封装、精确 ACK 以及 CEF、外部协议和本地 IPC 候选入口。"
+++

## 研究边界

本记录面向 owner 授权的 Windows eIM 客户端发送研究。真实发送目标固定为私聊“陈明旺”、私聊“刘玉琨”和群聊“杂多”；成功结果以目标消息 ID 对应的客户端回执为准。

真实凭据、聊天正文、结构体和网络负载写入 Git 忽略的 `research-output/`。HTTP 401 按请求来源记录，并结合当前 eIM 进程和登录状态复核。

## 原生协议发送

当前稳定发送器通过 Frida 附加 `eIM.exe`，在客户端原线程取得分派器对象并执行原生 `command=61`：

```text
Frida 附加 eIM.exe
-> 在客户端原线程取得当前分派器对象
-> 调用原生 command=61
-> SENDMSG 构造与序列化
-> IM AES-128-ECB 封装
-> Qt socket
-> WSASend
-> SendMsgAck result:0
```

实现入口为 `scripts/runtime/send_authorized_message.py/.js`。脚本在完整 `eIM.exe+0x30f73a` dispatch thunk 的入口和返回点捕获当前线程分派器对象，在同一客户端线程构造 Qt `QJsonObject` 并调用 `command=61`。客户端负责 Qt 对象生命周期，原生调用完成后脚本延迟 5 秒卸载。

发送前动态确认当前唯一 eIM PID、`8.16.020` 文件版本和 `eIM.exe` SHA-256。账号、目标路由和消息 ID 状态来自 SQLite/WAL 一致快照；白名单在 Python 层执行。每个目标消息 ID 必须各自取得唯一 `buildSendMsgReq` 和 `SendMsgAck result:0`。

2026-09-04 重登录后的 PID `13796` 已向“陈明旺”“刘玉琨”“杂多”各发送一条验证正文，三条消息均取得唯一成功 ACK；客户端随后连续 60 秒保持在线。`--health-only` 可验证完整 thunk 挂接、自然上下文捕获和安全卸载。

## SENDMSG 与网络封装

`SENDMSG` 是 x86 紧凑结构，固定大小 `0x810`。已确认的核心字段包括：

| 偏移 | 字段 | 形式 |
| ---: | --- | --- |
| `0x00` | `senderID` | `uint32` |
| `0x04` | `senderRoleType` | `uint8` |
| `0x05` | `senderRoleID` | `uint32` |
| `0x09` | `recverRoleType` | `uint8` |
| `0x0a` | `recverID` | 单聊 `uint32` |
| `0x0e` | `sessionID` | 群聊 20 字节 |
| `0x22` | `msgID` | `uint64` |
| `0x2a` | `sessionType` | `uint8` |
| `0x2b` | `msgType` | `uint8` |
| `0x2e` | `srcMsgID` | `uint64` |
| `0x36` | `sendTime` | `uint32` |
| `0x3c` | `msgLen` | `uint16` |
| `0x3e` | `aszMessage` | 最大 `0x708` 字节 |
| `0x746` | `atUserType` | `uint8` |
| `0x747` | `atUserCount` | `uint8` |
| `0x748` | `atUserArry` | 最多 50 个 `int32` |

普通文本的 `aszMessage` 由十字节零子头、UTF-8 正文和结尾 `NUL` 组成。`QJsonObject` 中的正文以十六进制字符串提供，builder 通过 `QByteArray::fromHex` 解码；`ParseJson` 将 `msgLen` 调整为有效载荷长度加一。

运行时代码确认完整调用链：

```text
eIM.exe+0x332540  command=61 分派器
-> eIM.exe+0x3314e0  SENDMSG builder
-> eIM.exe+0x30e0b0  IM AES-128-ECB
-> eIM.exe+0x310000  外层长度与类型封装
-> eIM.exe+0x335fde  Qt socket 虚调用
-> WSASend
```

两条已闭合样本均形成 93 字节紧凑 SENDMSG、101 字节内部帧和 118 字节 `0x67` 网络帧。内部头为 8 字节网络序总长、命令 `0x003d` 和递增序列号；外层为 1 字节余数、AES 块和零填充，并以前缀 `0x67` 及 4 字节网络序总长封装。

builder 的 x86 ABI 为首个栈参数输出 `QByteArray*`、第二个栈参数输入 `QJsonObject*`，返回同一输出对象。IM 封装使用进程期 16 字节 AES 密钥和 176 字节轮密钥；EhomePC 外部协议使用固定材料 `eIMEhomePC@` 的 MD5 值作为 AES-ECB 密钥。

## 外部协议入口

系统注册了 `ehome` URL Protocol，处理命令指向当前 `eIM.exe "%1"`。`com.csair.ehome.protocal` 由 `eIMCustomProtocol::initLocalServer` 监听，帧格式是原始 UTF-8 `ehome:///...` URL。普通 JSON 心跳进入 `getUrlData` 后返回 `Protocol Data is invalid`。

EhomePC 外部协议使用受信任加密外层。当前确认的 `OuterApiBusinessType` 包括：

```text
WorkUp=0
ForwardOnlineDocument=4
SaveFile=6
ChatToUser=7
ChatToGroup=8
CreateGroup=9
Forward=10
JoinMeeting=15
OnlineDocumentPermission=17
ChatToUsers=18
```

`businessType=7` 使用联系人 `ucode` 打开个人会话，`businessType=8` 使用群 `sid_` 打开群会话。`businessType=4` 进入在线文件转发界面，`businessType=10` 进入存储数据与用户校验流程。`scripts/ipc/replay_protocol_pipe.ps1` 和 `scripts/protocol/probe_forward_protocol.py` 用于复核这些入口。

## CEF 请求桥

当前 CEF 缓存中的 `ehomejs` bundle 定义 `window.ehomePCRequest`，请求格式为 `JSON.stringify({api, args, extra})`，结果通过 `onSuccess` 和 `onFailure` 回调返回。公开包装包括：

```text
ehomePCForwardMsg       { type: "text" | "file" | "image", ... }
ehomePCForwardMsgV2     type: Text=0, Image=1, File=4, Module=65
ehomeOpenSession        Single=0, Group=1
ehomePCSendMsg          Text="0", Image="1", Audio="2", Video="3", Other="65"
```

页面 bundle 中的 `ehomePCSendMsg` 包装函数进入导出表 `ehomePcSendMsg`。CEF 进程命令行包含 `--bridge-obj-name=ehomePCBridge` 和 `--builtin-scheme-name=ehomePCBridge`；`CefView.dll` 导出 `QCefView::executeJavascript`、`executeJavascriptWithResult`、`showDevTools` 和 `setRemoteDebuggingPort`。`scripts/ipc/probe_cef_external.py` 记录该桥的外部可调用条件。

## DLL IPC 与子系统管道

`eIMCommon.dll` 动态导出包含 `eIMIPCClientBase`、`eIMIPCServerBase`、`sendDataToServer(QJsonObject)`、`sendDataToClient(QJsonObject)`、`sig_recvOneData(QJsonObject)`、SENDMSG 和 MSGNOTICE 结构函数。

当前运行中的 `xiaoyu.eim.csair.com-<pid>`、`screenShot.eim.csair.com-<pid>` 和 `textpicker.eim.csair.com-<pid>` 使用四字节小端总长加 JSON 载荷，首帧为 `heart_beat_type`，分别服务小鱼、截图和文字拾取子系统。`scripts/ipc/probe_named_pipes.ps1` 可重复采集管道名称、帧形状和结构化响应。

真实发送样本命中 SENDMSG builder、IM AES、外层封装、Qt socket 和 `WSASend`。同次 `eIMIPCClientBase::sendDataToServer` 命中数为零；该函数的已确认职责是通用本地 IPC JSON 帧。`eIMCore.dll` 的上层投递职责继续按运行时证据确认。

## 脚本入口

- `scripts/runtime/send_authorized_message.py/.js`：原生 `command=61` 发送与精确 ACK 验收。
- `scripts/runtime/capture_sendmsg_dispatch.py/.js`：关联分派器、builder、AES、外层封装、Qt socket 和 `WSASend`。
- `scripts/capture/capture_sendmsg_runtime.py/.js`：人工发送期间采集 SENDMSG 调用与结构快照。
- `scripts/runtime/capture_im_crypto_state.py/.js` 与 `analyze_sendmsg_frames.py`：闭合进程期 AES 状态和已采集网络帧。
- `scripts/ipc/` 与 `scripts/protocol/`：复核 CEF、外部协议和本地 IPC 候选入口。
