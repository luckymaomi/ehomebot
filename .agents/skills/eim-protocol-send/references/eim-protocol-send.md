+++
title = "eIM 原生协议发送与候选入口事实"
supported_client = "eIMSetupWindows_8.16.020 与 eIMSetupWindows_8.17.010"
description = "只记录已确认的 eIM command=61 原生分派、SENDMSG 封装、精确 ACK 以及 CEF、外部协议和本地 IPC 事实。进行中的取证写入调研历史.md。"
+++

## 研究边界

本记录面向 owner 授权的 Windows eIM 客户端发送研究，**只收录已确认事实**。过程观察、未闭合字段与下一轮计划见 [调研历史](调研历史.md)。产品发送会话只由账号工作区白名单控制，不包含按姓名硬编码的授权范围。真实测试为控制现场写入而在专用脚本中固定测试对象；成功结果以目标消息 ID 对应的客户端回执为准。

真实凭据、聊天正文、结构体和网络负载写入 Git 忽略的 `research-output/`。HTTP 401 按请求来源记录，并结合当前 eIM 进程和登录状态复核。

## 原生协议发送

当前生产发送器通过 `EimSession` 复用机器人启动时唯一附加的 Frida 会话，在客户端原线程取得分派器对象并执行原生 `command=61`：

```text
EimSession 一次附加并加载统一脚本
-> 与 MSGNOTICE/SENDMSG 监听共享上下文
-> 在客户端原线程取得当前分派器对象
-> 调用原生 command=61
-> SENDMSG 构造与序列化
-> IM AES-128-ECB 封装
-> Qt socket
-> WSASend
-> SendMsgAck result:0
```

生产实现入口为 `src/channels/eim/adapters.py`、`session.py`、`send.py` 和 `native/listener.js`、`runtime.js`。启动时以客户端版本和 `eIM.exe` SHA-256 选择适配器。`8.16.020` 适配器在 `eIM.exe+0x332540` 分派器和 `eIM.exe+0x30f73a` dispatch thunk 返回边界捕获上下文。`8.17.010` 适配器在 `eIM.exe+0x359970` 分派器返回边界捕获上下文。Python RPC 只入队，再以 `PostThreadMessageW(WM_NULL)` 唤醒已捕获的客户端消息泵，脚本在该线程的适配器边界构造 Qt `QJsonObject` 并调用 `command=61`。请求取得精确 ACK 后释放引用，生产链路不卸载脚本、不固定等待 5 秒。`src/channels/outbound/native/protocol.py/.js` 只保留独立研究验证，其中的延迟卸载不属于产品发送路径。

启动时动态确认当前唯一 eIM PID、受支持版本和对应 EXE SHA-256，统一脚本校验 x86 架构及所选适配器的分派器入口签名。`8.16.020` 已记录文件指纹 `950092e1407b4feb76deb7c238fded2f13d48c94c697cb9790e97ab533e9ded7`，`8.17.010` 已记录文件指纹 `55c7c4d80f6d0d84e4c38d4c646c8174f19235302f27996fbc8ae2d7a2300eb5`。账号、目标路由和桌面消息 ID 状态在启动时从 SQLite/WAL 一致快照预热一次，运行中的 SENDMSG 事件持续更新桌面消息 ID 高水位；手机同步 ID 单独用于事件去重和 Runtime 因果记录，不写入桌面发送序列。手机同步的当前账号字段必须全部匹配，生产会话范围由当前账号白名单控制，真实测试目标由专用脚本单独限制。每个目标消息 ID 必须各自取得唯一 `buildSendMsgReq` 和 `SendMsgAck result:0`。

2026-12-24 使用生产 `EimSession` 在 `8.17.010` 上完成私聊和群聊各一条受控验证，两条都分别取得唯一 builder 和唯一 `SendMsgAck result:0`。本次回执摘要保存在本机忽略文件 `research-output/eim-8.17.010-production-adapter.json`。

2026-09-04 重登录后已向两个受控私聊和一个受控群聊测试会话分别发送一条验证正文，三条消息均取得唯一成功 ACK；客户端随后连续 60 秒保持在线。`--health-only` 可验证完整 thunk 挂接、自然上下文捕获和安全卸载。

2026-09-05 常驻传输向专用脚本固定的私聊测试对象连续发送两条最小正文，全程 `attach=1`、`load=1`；两条消息分别在 `0.266s` 和 `0.219s` 内取得唯一 builder、唯一成功 ACK 和 `outbound + automation` 回显，结束后客户端继续正常响应。该测试目标不构成产品发送范围。

手机私聊和手机群聊的文字、图片、语音、视频同步样本已完成捕获与数据库对账。生产会话在同一 MSGNOTICE/SENDMSG 上下文内识别 `sessionType=3/4`，只把手机同步 ID 用于事件去重和 Runtime 因果记录，不推进桌面发送序列；Runtime 处理固定命令后，回复仍进入同一常驻原线程分派和唯一 ACK 链路，没有增加发送进程、附加或固定等待。

启动恢复只用当前账号 `t_msg_records.msgSendType=0` 的桌面发送记录推导消息 ID 主纪元、最近记录和角色；`msgSendType=1` 的手机同步记录不参与投票。该账号全部已知消息 ID 仍保留为防撞集合。2026-12-08 的真实样本已确认，混用设备序列会造成自动回复与手机命令 ID 重复；修复后的锁班类型列表及确认预览均取得各自唯一 builder 和成功 ACK，owner 已确认该轮通过。

成功 ACK 表示服务端接受发送，不保证当前电脑窗口已显示或本地数据库已有消息行。已确认存在手机收到回复、电脑端缺少对应消息记录的情况；当前没有改动客户端的本地显示或入库入口，也不把重新登录能否恢复显示作为已验证结论。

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

当前生产发送能力只闭合 `msgType = 0` 文本。云端历史已确认接收侧 `cmsgType = 1/2/4/50/61/64` 的图片、语音、视频、撤回、引用和合并转发结构；CEF 包装公开的 Video 值还是字符串 `"3"`，与云端/MSGNOTICE 视频类型 `4` 不同。

桌面 UI 手动发图已确认会走原生 SENDMSG，且发送侧与接收侧图片载荷布局一致：

- `msgType = 1`
- `aszMessage` = 346 字节附件头 + 1 字节 `NUL`（结构 `msg_len = 347`；JSON 内 `msgLen = 346`）
- 附件头：`file_size`（大端 uint32）、`file_name`、28 字节 `file_token`、13 字节零保留区
- 目标消息 ID 可取得唯一 `buildSendMsgReq` 与 `SendMsgAck result:0`

UI 构造的图片 `QJsonObject` 已确认包含（完整样本见调研历史对应 `research-output`）：

- `CMD=61`，`msgType=1`，`aszMessage` 为附件头十六进制
- `msgUI`：单元素数组，`msgUIName=msgImg`，并含 `fileID`、`fileName`、`filePath`、`fileSize`、`fileToken`
- 私聊路由字段：`sessionType=0`、`senderID`/`recverID`、`sessionID`（接收方 ID 字符串）、`readEcho` 等

桌面 UI 发图前的上传发生在主进程 Qt 网络栈，三步 URL 与成功响应外壳已确认：

```text
POST https://ehm.csair.com/file-upload-server/web/file/chunk/token
POST https://ehm.csair.com/file-upload-server/web/file/chunk/upload
POST https://ehm.csair.com/file-upload-server/web/file/chunk/mergeFiles
```

成功响应形如 `{intRes:0, msgRes:"success", objRes:{...}, encryptFlag:false}`。`objRes.token` 进入后续 SENDMSG 附件头与 `msgUI.fileToken`；`msgUI.fileID` 对齐客户端上传任务 `taskId`，不等于 token 响应里的数值 `fileId`。同内容文件可秒传（跳过 `/upload` 仍可能走 merge）。

上述事实不等于机器人已支持自动发图：请求签名字段（`mdkey`/`data`/`sign`）算法、以及不依赖 UI 的可维护上传启动入口仍见 [调研历史](调研历史.md)。

2026-09-10 已确认放弃 E 家长文本（发送原文/PDF）作为生产方案：该链路依赖 UI、`requestToken`、分片上传、合并和 `msgType=7`，本机未取得稳定非 UI 入口且旧探针曾导致客户端退出；相关旧探针已删除。超出普通文本容量时仍使用投递层分段发送。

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

- `src/channels/eim/session.py`、`send.py`、`native/listener.js`、`native/runtime.js`：生产常驻收发、原线程 `command=61` 和精确 ACK。
- `src/channels/outbound/native/protocol.py/.js`：独立原生发送研究验证，不由产品入口调用。
- `scripts/runtime/capture_sendmsg_dispatch.py/.js`：关联分派器、builder、AES、外层封装、Qt socket 和 `WSASend`。
- `scripts/capture/capture_sendmsg_runtime.py/.js`：人工发送期间采集 SENDMSG 调用与结构快照。
- `scripts/capture/capture_image_send.py/.js`：图片/富媒体人工发送只读取证探针；过程记录见 [调研历史](调研历史.md)。
- `scripts/runtime/capture_im_crypto_state.py/.js` 与 `analyze_sendmsg_frames.py`：闭合进程期 AES 状态和已采集网络帧。
- `scripts/ipc/` 与 `scripts/protocol/`：复核 CEF、外部协议和本地 IPC 候选入口。
