+++
title = "eIM 本地 IPC 与 CEF 桥接事实"
supported_client = "eIMSetupWindows_8.16.020"
description = "限定 owner 授权的单聊和群聊对象，记录本地命名管道、CEF 桥和 DLL IPC 的可验证边界。"
+++

## 研究边界

本记录只针对当前已登录的 Windows eIM 客户端，测试对象固定为 owner 授权的一个单聊和一个群聊，不扩展到其他会话。不向客户端发送探测数据，不修改数据库、配置或客户端状态，不读进程内存，不 Hook、不注入。

真实员工号、会话 ID、消息 ID、认证值和聊天正文不写入本记录或 Git。客户端退出登录或研究请求得到 HTTP 401 时必须立即停止。

## 当前运行事实

- 客户端版本为 `8.16.020`，主进程为 `eIM.exe`。
- 当前日志持续出现 IM 登录确认、`MsgNotice from IM`、`SendMsgAck ... result:0`，说明客户端在线并且授权群聊样本已经进入业务链路。
- 日志中的数字 `401` 也可能来自时间戳（例如 `09:34:30:401`）或其他字段；只有明确的 HTTP 响应状态 401 才属于退出登录停止条件，不能用简单字符串计数代替。

## 命名管道

当前运行中观察到以下管道：

```text
\\.\pipe\com.csair.ehome.protocal
\\.\pipe\xiaoyu.eim.csair.com-<pid>
\\.\pipe\screenShot.eim.csair.com-<pid>
\\.\pipe\textpicker.eim.csair.com-<pid>
```

日志确认 `com.csair.ehome.protocal` 由 `eIMCustomProtocol::initLocalServer` 监听，启动时先尝试连接已有服务，失败后创建本地服务并记录 `listen success!!`。对该管道进行只读连接可以成功，但在短暂读取窗口内没有主动字节；没有证据表明它承载聊天消息 RPC，协议未知时不得写入。

对另外三个管道进行只读连接均可建立；读取到的首字节是二进制数据，不能据此推断消息协议。日志把这些连接归入 `eIMIPCServerBase::on_newConnection`，并分别交给小鱼、截图和文字拾取子系统；它们不是已确认的聊天消息端点。连接后立即关闭会触发客户端的断开/重连日志，因此探测脚本默认只连接、短读、关闭，不保持长连接。

进一步按四字节小端长度读取首帧，三个子系统管道都返回固定形状的 JSON 心跳：前四字节是包含长度前缀本身的帧长度，载荷的 `pack_type` 为 `heart_beat_type`，并带有对应的 `server_name`。这证明 `eIMIPCServerBase` 使用了长度前缀 JSON 帧和心跳机制，但没有证明该 IPC 总线上存在聊天消息路由；`com.csair.ehome.protocal` 仍无主动首帧。

可重复探测脚本为 `scripts/probe_named_pipes.ps1`。脚本不会调用 `Write`、`WriteAsync` 或发送任何协议字节；输出只包含管道名称、连接结果、读取长度和十六进制摘要。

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

上述内容只证明当前 bundle 暴露了请求名和部分类型枚举。缓存中没有找到这些包装函数的稳定业务调用点，也没有找到 `ehomePCSendMsg` 的参数 schema、会话 ID 路由字段、成功回执结构或外部页面调用入口，因此不能报告为可直接向授权单聊或授权群聊对象发送。

CEF 桥还定义了 `window.ehomePCBridge.registerJsFunc`、`removeJsFunc` 和 `notifyJSResultToCpp`。当前页面注册的通知名包括 `getNoticeFromIm`，其载荷被页面按 JSON 解析；当 `type` 为 `msgNotice` 时页面只触发刷新，未在缓存中暴露完整消息正文。该注册机制依赖 eIM 内嵌 CEF 页面上下文；目前没有证据证明外部进程可以直接取得当前实例的 `window.ehomePCBridge`。

### 外部可调用性验证

对当前运行进程做了只读检查：`CefViewWing.exe` 命令行包含 `--bridge-obj-name=ehomePCBridge` 和 `--builtin-scheme-name=ehomePCBridge`，但没有 `--remote-debugging-port`。访问常见的 `127.0.0.1:9222`、`:9223`、`:9229` 的 CDP `/json/version` 均不可达。`CefView.dll` 虽静态导出 `QCefView::executeJavascript`、`executeJavascriptWithResult`、`showDevTools` 和 `setRemoteDebuggingPort`，这些是宿主进程内 `QCefView` 对象的方法，不是可连接当前 eIM 实例的外部 IPC；外部程序没有对象指针，也没有可用端口。

因此没有执行 `ExecuteJavaScript`，也没有尝试注入或调用 `ehomePCSendMsg`。最小验证脚本为 `scripts/probe_cef_external.py`；它只检查进程参数和 loopback 端口，结果为“外部 JS 执行不可达”。入站事件脚本 `scripts/probe_inbound_bridge.py` 复核同一条件，结果为“未建立外部订阅、未捕获 `getNoticeFromIm/msgNotice`”。这是通道缺失，不是权限拒绝或参数错误。

对 eIM 内置资源和当前缓存进行全文检索，`ehomePCSendMsg` 只出现在 `ehomejs` API bundle 的包装函数、枚举和导出表中，没有发现页面业务代码的独立调用点；`eIM.exe`、`eIMCommon.dll`、`eIMCore.dll`、`eIMUIForms.dll` 的字符串中也没有该 API 名称。运行日志在消息样本期间记录的是 native `MsgNotice`、`SendMsgAck` 和 `ehomePCStateChange`，没有记录 `ehomePCSendMsg` 的 JS 查询。由此只能确认“内部库提供包装”，不能定位到一个可由外部模拟的内部业务模块。

### 页面定位与协议唤起测试（2026-09-03）

一致 CEF 缓存快照中，`f_00009b` 映射到 `https://ehm.csair.com/ehome-etaps/static/js/entry.index.DuLr8csB.js`。该 bundle 中 `hce` 的唯一代码形态是：

```javascript
function hce(e) { return Gn("ehomePCSendMsg", e) }
```

它随后只进入导出表 `ehomePcSendMsg:hce`，没有 `hce(...)` 或 `ehomePcSendMsg(...)` 的业务调用。缓存中唯一出现会话跳转逻辑的页面是 `https://csui.csair.com/error-pages/` 权限错误页（缓存文件 `f_0000a6`）；其点击处理函数只调用 `ehomePcOpenSession({sessionID, sessionType:0})` 或 `outerChatToUser({receiver, msgType:0})`，不调用发送桥，也不接收 `content`。

`fullPackageV2.zip` 也已直接检查两个本地副本，压缩包仅含 `userFullPackage.txt` 和 `deptFullPackage.txt` 两个通讯录数据文件，没有 HTML、JavaScript 或页面路由。

在当前登录客户端上做了两组不含 `content` 的真实协议唤起。协议处理器要求受信任的 EhomePC 加密外层；未带该外层的普通 Base64(JSON) 在 `checkProtocolParam` 阶段记录 `Url is not compare`。使用已从历史成功请求复核的 EhomePC 加密封装后，结果如下：

| 测试目标 | 业务类型 | receiver 来源 | 页面/日志响应 | 是否发送消息 |
| --- | ---: | --- | --- | --- |
| 授权私聊 | 7 (`ChatToUser`) | 当前 `t_emps.ucode` | 协议解密成功，触发目标私聊的 `CONTACT_GETUSER_DETAIL`、`QUERY_MSG_SESSION` 和 `SessionReadReq`；未出现参数拒绝 | 否，`SendMsgAck` 增量为 0 |
| 授权群聊 | 8 (`ChatToGroup`) | 当前 `t_session.sid_` | 协议解密成功，但 12 秒观察窗内没有 `ShowSession` 或目标 `SessionReadReq`，也没有参数拒绝 | 否，`SendMsgAck` 增量为 0 |

私聊第一轮误用会话 `sid_` 时出现 `Session id is null when show or open session`，改用同一联系人的 `ucode` 后才触发目标会话读取；因此私聊 `receiver` 不能从 Excel 的会话 ID 直接推断。群会话的 `cid` 已由数据库迁移定义确认为 `identity=2` 的群成员员工 ID，不是另一个群会话 ID，不能替代 `sid_`。两次测试均未携带消息正文，未调用 `ehomePCSendMsg`，也未修改数据库或客户端配置。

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

系统注册表还存在 `ehome` URL Protocol，处理命令指向当前 `eIM.exe "%1"`。ehomejs 的外部 API 枚举包含 `ChatToUser=7` 和 `ChatToGroup=8`，可构造带 `receiver`/`msgType` 的 `ehome:///...` URL 来请求打开会话；这条入口没有消息正文参数，属于打开会话而非发送消息。上述两类授权对象均已实际唤起，私聊触发了目标会话读取，群聊未在观察窗内进入会话。`probe_cef_external.py` 会只读报告该注册项和能力边界。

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

这些导出证明存在通用 JSON IPC 和 IM 消息结构实现，但没有发现可由外部程序直接调用、且能绑定当前账号和指定会话的业务发送函数。`eIMCore.dll` 与 `eIMUIForms.dll` 未发现可直接调用的聊天发送导出。静态导出不能替代真实调用验证，也不能证明 ABI、线程模型或权限边界。

## 实时收发可行性判断

截至本记录版本，流派 3 尚未闭合为稳定方案：

| 能力 | 当前证据 | 结论 |
| --- | --- | --- |
| 实时接收 | 客户端内部产生 `MsgNotice`，CEF 页面可注册 `getNoticeFromIm`；外部 CDP/订阅入口验证失败 | 外部不可用 |
| 消息处理 | 若取得稳定入站事件，可在进程外规范化并交给大模型；当前没有 IPC 事件流合同 | 设计可行，接线未验证 |
| 稳定发送 | CEF 有 `ehomePCSendMsg` 包装，DLL 有通用发送符号；外部 JS/IPC 没有调用入口，`ehome://` 只验证到会话唤起且无正文参数 | 外部不可用 |
| 命名管道 | `com.csair.ehome.protocal` 可连接但无主动数据；其他管道属于子系统 IPC | 不作为聊天端点 |

因此当前不能安全实现“实时收取 -> 大模型处理 -> 自动回复”。在不改客户端、不注入、不启用远程调试的约束下，流派 3 的外部实时收发验证失败：接收没有外部订阅入口，发送没有外部桥调用入口。只有 eIM 后续明确提供稳定外部 IPC/桥协议，或在授权且可重复的宿主内扩展点中闭合“事件 -> 会话/发送人/正文 -> 成功回执”，才能重新判定流派 3 可行。任何失败、拒绝或登录状态变化都必须停止并记录事实。

## 后续只读验证

1. 在不写入管道的前提下重复读取并比较各管道的帧长度和首字节，确认是否存在固定握手；不把业务语义建立在单个字节上。
2. 若客户端后续提供新的页面 bundle，再复查 `ehomePCSendMsg` 的业务调用；当前快照已确认只有包装函数和导出表。
3. 继续查找 `getNoticeFromIm` 注册和 `msgNotice` 载荷的真实调用链，确认是否能区分授权单聊和授权群聊对象。
4. 对每一项验证都同时检查 eIM 进程和日志中的登录状态；发现明确 HTTP 401 或退出登录立即停止。
