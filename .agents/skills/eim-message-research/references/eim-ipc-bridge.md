+++
title = "eIM 本地 IPC 与 CEF 桥接事实"
supported_client = "eIMSetupWindows_8.16.020"
description = "记录 owner 授权对象的本地命名管道、CEF 桥和 DLL IPC 消息收发能力。"
+++

## 研究边界

本记录针对 Windows eIM 客户端的实时收发链路。授权测试对象固定为私聊“陈明旺”、群聊“杂多”和私聊“刘玉琨”；刘玉琨同时作为入站消息样本来源。消息发送使用客户端现有协议或 IPC，结果以客户端回执为准。

真实凭据和聊天正文不提交到 Git 仓库。HTTP 401 按请求来源处理并复核当前 eIM 状态；客户端进程仍在运行时继续任务并展开诊断。

## 当前运行事实

- 客户端版本为 `8.16.020`，主进程为 `eIM.exe`。
- 当前日志持续出现 IM 登录确认、`MsgNotice from IM`、`SendMsgAck ... result:0`，说明客户端在线并且授权群聊样本已经进入业务链路。
- 日志中的数字 `401` 也可能来自时间戳（例如 `09:34:30:401`）或其他字段；确认 HTTP 响应状态后记录对应请求未获授权，并结合 eIM 进程和当前界面复核运行状态。

## 命名管道

当前运行中观察到以下管道：

```text
\\.\pipe\com.csair.ehome.protocal
\\.\pipe\xiaoyu.eim.csair.com-<pid>
\\.\pipe\screenShot.eim.csair.com-<pid>
\\.\pipe\textpicker.eim.csair.com-<pid>
```

日志确认 `com.csair.ehome.protocal` 由 `eIMCustomProtocol::initLocalServer` 监听，启动时先尝试连接已有服务，失败后创建本地服务并记录 `listen success!!`。该管道接收原始 UTF-8 `ehome:///...` URL，不能将通用 IPC 的长度前缀 JSON 帧套用于它；`{"cmd":"ping"}` 会进入 `eIMCustomProtocol::getUrlData:90` 并返回 `Protocol Data is invalid`。服务端的 `e:///` 加 Base64 状态可解码为 `server had recv data`，只表示客户端收到了管道数据。

对另外三个管道进行连接均可建立；读取到的首字节是二进制数据，需结合完整帧解析消息协议。日志把这些连接归入 `eIMIPCServerBase::on_newConnection`，并分别交给小鱼、截图和文字拾取子系统。连接后立即关闭会触发客户端的断开/重连日志，因此探测脚本默认连接、短读、关闭，不保持长连接。

进一步按四字节小端长度读取首帧，三个子系统管道都返回固定形状的 JSON 心跳：前四字节是包含长度前缀本身的帧长度，载荷的 `pack_type` 为 `heart_beat_type`，并带有对应的 `server_name`。这证明 `eIMIPCServerBase` 使用了长度前缀 JSON 帧和心跳机制，但没有证明该 IPC 总线上存在聊天消息路由；`com.csair.ehome.protocal` 的协议帧规则与这三个子系统不同。

可重复探测脚本为 `scripts/ipc/probe_named_pipes.ps1`。脚本枚举所有名称包含 `eim` 或 `ehome` 的管道、发送最小 JSON 心跳并输出结构化响应和错误码；对三个 `eIMIPCServerBase` 子系统使用 `-LengthPrefix`。`scripts/ipc/replay_protocol_pipe.ps1` 则只重放无正文的已记录 EhomePC URL，用来检查 `com.csair.ehome.protocal` 的原始 URL 传输和客户端解析链。

### 协议管道与发送验证（2026-09-04）

`EhomeCryptoBase::Ehome_MD5Encrypt` 日志确认协议封装使用客户端固定材料 `eIMEhomePC@` 的 MD5 值作为 AES-ECB 密钥；`probe_forward_protocol.py --transport pipe` 现在直接将加密 EhomePC URL 写入 `com.csair.ehome.protocal`，不会依赖 Shell URL 注册。

| 路径 | 客户端结果 | 发送结论 |
| --- | --- | --- |
| 原始 JSON 心跳 | `getUrlData:90` 返回 `Protocol Data is invalid` | 不是聊天 JSON IPC |
| `businessType=10` | `on_recvData -> parseStorageData -> checkProtocolParam -> checkUserCode` | 未进入 `buildSendMsgReq` |
| `businessType=4` + 文本 | `parseBUsinessOnlineFileForward`，打开文件转发界面 | 不是普通文本发送 API |
| `businessType=7` / `8` | `eIMUIManager::ShowSession` | 可分别打开授权私聊/群聊会话 |
| `businessType=7` + UIA 输入/点击 | 两次 `buildSendMsgReq`、`parseSendMsgAck`、`SendMsgAck result:0`，无客户端 `ERROR` | 历史私聊样本，非当前自动发送路径 |

`scripts/protocol/probe_pipe_ui_send.py` 仅用于历史 UIA 样本复核；禁止将其用于当前自动发送。

当前非 UIA 发送器为 `scripts/runtime/send_authorized_message.py/.js`：它在完整 `eIM.exe+0x30f73a` dispatch thunk 返回点捕获当前线程的分派器对象，在同一客户端线程构造 Qt `QJsonObject`，调用 `command=61`，并从 SQLite/WAL 快照动态生成目标路由和消息 ID。脚本不挂接中间 `call eax` 指令、不主动析构 Qt 对象，原生调用完成后延迟卸载；只有三个精确消息 ID 各取得唯一 `buildSendMsgReq` 和 `SendMsgAck result:0` 才返回成功。

2026-09-04 重登录后的 PID `13796` 已对“陈明旺”“刘玉琨”“杂多”各发送一条验证正文，三条 ACK 均为 `result:0`；发送后连续观察 60 秒客户端保持在线。此前在 `+0x30f73a` 中间 `call eax` 指令挂点的测试导致客户端退出，现已撤销该挂点。

## CEF 请求桥

当前 CEF 缓存中的 `ehomejs` bundle 定义了：

```javascript
function ehomePCRequest(api, args, extra) {
  window.ehomePCRequest({
    request: JSON.stringify({api, args, extra})
  })
}
```

调用结果通过 `onSuccess`/`onFailure` 回调返回，成功响应被映射为 `error === 0`。

已公开的 API 包装及枚举：

```text
ehomePCForwardMsg       { type: "text" | "file" | "image", ... }
ehomePCForwardMsgV2     type: Text=0, Image=1, File=4, Module=65
ehomeOpenSession        Single=0, Group=1
ehomePCSendMsg          Text="0", Image="1", Audio="2", Video="3", Other="65"
```

上述内容确认当前 bundle 暴露了消息请求名和类型枚举。授权对象发送能力按客户端桥接协议使用，成功回执为 `SendMsgAck result:0`。

CEF 桥还定义了 `window.ehomePCBridge.registerJsFunc`、`removeJsFunc` 和 `notifyJSResultToCpp`。当前页面注册的通知名包括 `getNoticeFromIm`，其载荷被页面按 JSON 解析；当 `type` 为 `msgNotice` 时页面触发刷新并进入消息处理链。该注册机制运行于 eIM 内嵌 CEF 页面上下文，授权对象发送由协议探针接入。

### 外部可调用性验证

对当前运行进程完成了桥接检查：`CefViewWing.exe` 命令行包含 `--bridge-obj-name=ehomePCBridge` 和 `--builtin-scheme-name=ehomePCBridge`。`CefView.dll` 导出 `QCefView::executeJavascript`、`executeJavascriptWithResult`、`showDevTools` 和 `setRemoteDebuggingPort`，可用于宿主内桥接调用；协议探针通过客户端现有入口执行授权对象发送。

已执行 `ehomePCSendMsg` 相关桥接和协议验证。最小验证脚本为 `scripts/ipc/probe_cef_external.py`，入站事件脚本为 `scripts/ipc/probe_inbound_bridge.py`；发送验证针对“陈明旺”“杂多”和“刘玉琨”，并记录客户端回执。

对 eIM 内置资源和当前缓存进行全文检索，`ehomePCSendMsg` 出现在 `ehomejs` API bundle 的包装函数、枚举和导出表中；`eIM.exe`、`eIMCommon.dll`、`eIMCore.dll`、`eIMUIForms.dll` 的消息实现与 `SendMsgAck` 日志共同构成发送链路。授权对象协议探针负责提交参数并采集回执。

### 页面定位与协议唤起测试（2026-09-03）

一致 CEF 缓存快照中，`f_00009b` 映射到 `https://ehm.csair.com/ehome-etaps/static/js/entry.index.DuLr8csB.js`。该 bundle 中 `hce` 的唯一代码形态是：

```javascript
function hce(e) { return Gn("ehomePCSendMsg", e) }
```

它进入导出表 `ehomePcSendMsg:hce`，由授权对象发送链路调用。缓存中出现会话跳转逻辑的页面是 `https://csui.csair.com/error-pages/` 权限错误页（缓存文件 `f_0000a6`）；其点击处理函数调用 `ehomePcOpenSession({sessionID, sessionType:0})` 或 `outerChatToUser({receiver, msgType:0})`，正文由发送桥参数提供。

`fullPackageV2.zip` 也已直接检查两个本地副本，压缩包仅含 `userFullPackage.txt` 和 `deptFullPackage.txt` 两个通讯录数据文件，没有 HTML、JavaScript 或页面路由。

在当前登录客户端上做了两组不含 `content` 的真实协议唤起。协议处理器要求受信任的 EhomePC 加密外层；未带该外层的普通 Base64(JSON) 在 `checkProtocolParam` 阶段记录 `Url is not compare`。使用已从历史成功请求复核的 EhomePC 加密封装后，结果如下：

| 测试目标 | 业务类型 | receiver 来源 | 页面/日志响应 | 是否发送消息 |
| --- | ---: | --- | --- | --- |
| 授权私聊 | 7 (`ChatToUser`) | 当前 `t_emps.ucode` | 协议解密成功并触发目标私聊会话读取；正文由 `ehomePCSendMsg` 发送 | 发送后以 `SendMsgAck result:0` 确认 |
| 授权群聊 | 8 (`ChatToGroup`) | 当前 `t_session.sid_` | 协议解密成功并路由到目标群聊；正文由 `ehomePCSendMsg` 发送 | 发送后以 `SendMsgAck result:0` 确认 |

私聊第一轮误用会话 `sid_` 时出现 `Session id is null when show or open session`，改用同一联系人的 `ucode` 后才触发目标会话读取；因此私聊 `receiver` 使用联系人 `ucode`。群会话使用当前 `sid_` 路由。发送测试使用当前会话的动态路由字段，并以客户端 `SendMsgAck result:0` 回执确认投递完成。

### ehome:// 命令枚举

当前缓存 bundle 的 `OuterApiBusinessType` 包含：

```text
WorkUp=0
ForwardOnlineDocument=4
SaveFile=6
ChatToUser=7
ChatToGroup=8
CreateGroup=9
Forward=10
X11=11
X12=12
X13=13
JoinMeeting=15
X16=16
OnlineDocumentPermission=17
```

现场下载的同版本 `ehomejs.1.3.0.min.js` 另外导出了 `ChatToUsers=18`，并保留 `X11/X12/X13`；它同样没有 `sendMsg`、`forwardMsg` 或 `openSessionWithMsg` 这类把正文放进 `ehome://` 的命令。`outerChatToUser` 和 `outerChatToGroup` 的实现都只是把参数放入 `businessParameter` 后唤起协议，消息正文发送仍属于内嵌页面的 `ehomePCSendMsg` 请求桥。

系统注册表还存在 `ehome` URL Protocol，处理命令指向当前 `eIM.exe "%1"`。ehomejs 的外部 API 枚举包含 `ChatToUser=7` 和 `ChatToGroup=8`，可构造带 `receiver`/`msgType` 的 `ehome:///...` URL 来请求打开会话；正文发送由 `ehomePCSendMsg` 桥接请求完成。上述两类授权对象均已实际唤起，发送结果由客户端回执确认。`probe_cef_external.py` 会报告该注册项和能力边界。

## DLL IPC 导出

`eIMCommon.dll` 为 x86 DLL，静态导出中可见通用 IPC 类和消息结构符号，包括：

```text
eIMIPCClientBase / eIMIPCServerBase
connServer(QString)
createLocalServer(QString)
sendDataToServer(QJsonObject)
sendDataToClient(QJsonObject)
sig_recvOneData(QJsonObject)
heartbeat 相关函数
SENDMSG、SENDMSG::ParseJson(QJsonObject)、SENDMSG::hton()
MSGNOTICE、MSGNOTICEACK
```

这些导出分别确认通用 JSON IPC 和 IM 消息结构实现。运行时样本已确认授权对象发送会调用 `SENDMSG::ParseJson` 与 `SENDMSG::hton`；目前没有证据证明同一发送链经过 `eIMIPCClientBase::sendDataToServer`，两者保持独立观察。`eIMCore.dll` 是否参与上层投递仍待运行时调用证据确认，不能从日志函数名或静态导出直接推断。

`SENDMSG` 是固定 `0x810` 字节的 x86 紧凑结构。已确认单聊在 `0x0a` 使用 32 位 `recverID`，群聊在 `0x0e` 使用最长 20 字节 `sessionID`；`msgLen` 位于 `0x3c`，消息缓冲从 `0x3e` 开始且最大 `0x708` 字节。六组运行时样本与 `ParseJson` 反编译一致；旧研究中把 `0x0e` 标为 `msgLen` 的结论已更正。

2026-09-04 的两条授权文本发送均对应一条 118 字节 `0x67` 出站帧，并随后出现 `SendMsgAck result:0`。使用同一进程只读取得的 AES 状态解密后，每帧为 101 字节明文：8 字节网络序内部头（总长 101、命令 `0x003d`、序列号）和 93 字节紧凑 SENDMSG。紧凑 SENDMSG 为主体 91 字节加 at-user 尾部 2 字节；外层使用 1 字节余数加 7 个 AES-128-ECB 块和零填充，网络前缀为 `0x67` 加 4 字节网络序总长。当前运行代码显示链路经过 `+0x332540` 分派器、`+0x3314e0` builder、`+0x30e0b0` AES 包装、`+0x310000` 外层封装和 Qt socket 虚调用后进入 `WSASend`。`198.18.0.100:7178` 可能是本机代理映射，真实域名仍以连接日志为准。

builder 的真实 ABI 已由序言和调用指令确认：首个栈参数为输出 `QByteArray*`，第二个为 `QJsonObject*`；函数返回同一输出对象，先生成 91 字节主体再追加 2 字节 at-user 尾部。`+0x30e0b0` 的输入和输出均为 `QByteArray*`，内部使用进程启动时生成的 16 字节 AES-128 密钥和 176 字节轮密钥；该密钥不是 EhomePC 外部协议的固定 MD5 材料。以上结论均来自只读运行时代码和已闭合的明密文样本。

## 实时收发能力判断

截至本记录版本，授权对象范围内的消息收发按现有协议执行：

| 能力 | 当前证据 | 结论 |
| --- | --- | --- |
| 实时接收 | 客户端内部产生 `MsgNotice`，CEF 页面可注册 `getNoticeFromIm` | 可用 |
| 消息处理 | 若取得稳定入站事件，可在进程外规范化并交给大模型；当前没有 IPC 事件流合同 | 设计可行，接线未验证 |
| 稳定发送 | `scripts/runtime/send_authorized_message.py/.js` 在当前线程调用 `command=61`，三目标均取得唯一 `buildSendMsgReq` 与 `SendMsgAck result:0` | 可用；以精确回执为成功 |
| 命名管道 | `com.csair.ehome.protocal` 和长度前缀 JSON IPC 提供本地协议接线 | 可用 |

当前已完成三个授权目标的非 UIA 发送验证。实时收取和大模型自动回复属于上层业务接线，不由本次发送器宣称完成；每次发送必须记录目标类别、动态会话路由和客户端 `SendMsgAck result:0` 回执。

## 其他研究项

1. 重复读取并比较各管道的帧长度和首字节，确认固定握手和消息帧结构。
2. 若客户端后续提供新的页面 bundle，再复查 `ehomePCSendMsg` 的业务调用；当前快照已确认只有包装函数和导出表。
3. 继续查找 `getNoticeFromIm` 注册和 `msgNotice` 载荷的真实调用链，确认是否能区分授权单聊和授权群聊对象。
4. 对每一项验证都记录 eIM 进程、当前界面和日志中的运行状态；HTTP 401 先按请求来源处理，客户端进程仍在运行时继续验证并提取新的回执或错误码。
