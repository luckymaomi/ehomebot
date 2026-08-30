# eIM 网络实时收发事实

本文件只记录已授权环境中与 IM 服务发现、TCP 登录、实时消息、发送请求和发送回执直接相关的可复用事实。云端漫游历史属于 `eim-cloud-api.md`，本地 SQLite/WAL 监听属于 `eim-database.md`。

真实对象只存在于本机运行参数中，不固化进脚本或文档。真实抓包、登录明文、会话密钥、身份、消息正文和导出结果只能位于系统临时目录或被 Git 忽略的 `research-output/`。

## 当前能力边界

- 已实现并真实验证通过 Npcap 被动消费桌面端现有 TCP 长连接、按 TCP 序号重组、恢复会话密钥、AES 解密和逐帧刷新 NDJSON；这条路径不读取数据库。
- 当前真实短测解出了客户端 `0x001b`、`0x0053` 与服务端 `0x0054` 三个自然帧，证明网络实时传输层已打通。个人与群聊入站业务命令、字段解析和九字段规范化仍待真实样本确认，因此尚不能声明纯网络实时消息接收完成。
- 客户端正常发送路径中的个人/群聊请求与成功 ACK 已通过真实样本验证；独立于客户端的主动发送尚未实现，失败 ACK 语义尚未验证。
- 本地 SQLite/WAL 近实时监听仍是独立兜底，不是网络推送。

## 服务发现与连接时序

- eIM `8.16.020` 首次一键登录调用 `EHOME_API_GET_ONE_IM_SERVICEV2`；日志确认服务路由为 `getOneImServiceV2`，随后先做历史登录，再做正式登录。
- 已登录状态断线重连调用 `EHOME_API_GET_ONE_IM_SERVICE`；真实 HTTP 抓包确认路由为 `getOneImService`，随后直接做正式登录，不重复历史登录。
- 两个路由都使用与云端历史相同的 `data`、`sign`、`jsonData`、`signature` 四字段 HTTP 信封。V1 已确认业务 JSON 为 `appVersion`、`cpuType`、`deviceOs`、`osType`、`osVersion`；V2 的准确业务 JSON 尚未捕获，用 V1 JSON 调用 V2 会返回 HTTP 500，不能把两者视为仅路由名不同。
- 服务响应至少包含 `inet`、`ip`、`host`、`port`、`loadvalue`、`isinterval`、三个时间字段、`updateForce` 和 `padLoginEnable`。主机与端口必须每次动态发现；`isinterval` 的语义未确认，客户端真实重连没有按该值等待。
- 首次登录使用两个独立 TCP 连接：连接一发送历史登录 `0x0469` 并在收到 `0x046a` 后断开；连接二发送正式登录 `0x03fd`，收到 `0x0016` 后保持为实时长连接。
- 已登录桌面端仍在线时，两个独立探针分别尝试了“V1 节点 + 历史登录”和“V1 节点 + 正式登录”，服务端都无 ACK 主动断开，桌面端连接未受影响。原因可能是会话占用、重连前置状态或密钥连续性，当前证据不能确认“禁止多端登录”。

## TCP 外层与会话加密

登录请求外层：

```text
byte 0         0x65
bytes 1..4    帧总长度，uint32 大端，包含整个外层
bytes 5..132  128 字节登录密钥信封
byte 133      明文有效长度对 16 的余数
bytes 134..   AES 密文，16 字节对齐
```

普通帧外层：

```text
byte 0       0x67 客户端出站；0x64/0x66 服务端入站
bytes 1..4  帧总长度，uint32 大端，包含整个外层
byte 5      明文有效长度对 16 的余数
bytes 6..   AES 密文，16 字节对齐
```

- 配置项 `IM_RSA_PUBLIC_KEY` 是两个定长十进制字段：前 10 位是模数，后 10 位是指数。
- 登录信封是 `16 * 8` 字节小端槽位；每个 8 字节值为 `pow(session_key_byte, exponent, modulus)`。在 0..255 上建立字典即可无歧义恢复 16 字节 ASCII 会话密钥。
- 正文使用 AES-128-ECB，密钥就是恢复出的 16 字节会话串；明文以零字节补齐到 16 字节，不使用 PKCS#7。
- 第二份独立登录抓包中的 85 个登录及普通帧全部通过 AES 解密、命令头长度和零填充验证，SM4 无命中。
- 当前版本的每条命令明文统一以 8 字节头开始：`uint16 big-endian total_length`、`uint16 big-endian command`、`uint32 big-endian sequence`。

## 已确认登录结构

历史登录 `0x0469` 的 payload 是带四空格缩进、换行结尾的 UTF-8 JSON，不含额外长度前缀。正式登录 `_Login_v2` 固定 647 字节：

```text
0       appVersion[20]
20      userCode 长度
21      userCode[32]
53      ehomeToken 长度
54      ehomeToken[255]
309     cClientType uint8
310     MACAddr 长度
311     MACAddr[64]
375     virtualToken 长度
376     virtualToken[255]
631     deviceOs[16]
```

当前已确认命令：

```text
0x0469 历史登录请求
0x046a 历史登录 ACK
0x03fd 正式登录请求
0x0016 正式登录 ACK
0x003d SENDMSG
0x003e SENDMSG ACK
0x001b 待确认的客户端自然命令
0x0053 待确认的客户端自然命令
0x0054 0x0053 对应服务端响应候选，精确语义待确认
```

## 已确认 SENDMSG 结构

通过 `eIMCommon.dll` 导出函数和真实解密样本确认，`SENDMSG` payload 的核心布局为：

```text
0x000 senderID        uint32
0x004 senderRoleType  uint8
0x005 senderRoleID    uint32
0x009 recverRoleType  uint8
0x00a recverID        uint32，个人会话目标
0x00e sessionID       20 字节，群会话目标
0x022 msgID           uint64
0x02a sessionType     uint8，0 个人、1 群聊
0x02b msgType         uint8，纯文本为 0
0x02e srcMsgID        uint64
0x036 sendTime        uint32
0x03a msgTotal        uint8
0x03b msgSeq          uint8
0x03c msgLen          uint16
0x03e aszMessage      变长消息体
```

- `SENDMSG::len()` 返回结构容量 `0x810`，不是短消息实际网络长度。
- 真实个人和群聊纯文本的 `aszMessage` 前 10 字节为零，之后是 UTF-8 正文、NUL 和两个 @字段；无 @时两个字段为零。
- 个人与群聊发送正文都由同一个 `buildSendMsgReq` 构建。个人 `recverID` 是对方内部用户 ID；群聊使用稳定群 ID 字符串 `sessionID`。
- 三条人工发送样本均只有一个 `0x003d` 请求和一个同消息 ID 的 `0x003e` ACK，`result = 0`，客户端只形成一条成功消息记录。

## 被动实时监听

- 当前机器的 Npcap 没有单独枚举 `Meta` 虚拟接口，但活动物理 WLAN 能看到该虚拟网络映射后的 IM TCP 明文外层；35 秒设备探测在活动 WLAN 捕获到 2 个端口包，其他 8 个设备为零。
- `watch_im_tcp_network.ps1` 动态发现当前 eIM 长连接、安装目录和活动物理网卡，只会自动选择当前 eIM 进程启动后生成的最新登录抓包；`watch_im_tcp_network.py` 进一步要求抓包端点与当前连接一致，按解密后的 `0x03fd` 命令选择正式登录帧，再恢复会话密钥、对 TCP 重传去重、按序重组、逐帧 AES 解密并立即刷新 NDJSON。
- watcher 当前输出命令元数据、已识别的出站 `SENDMSG` 和未识别 payload 的十六进制。未识别 payload 可能含敏感消息，只能写入被忽略的 `research-output/` 或仓库外路径。
- 当前 watcher 绑定启动时的连接四元组；桌面端重连后自动发现新连接、重新绑定登录材料和恢复游标尚未实现。

## 本地 IPC 结论

- `eIMCommon.dll` 导出完整的 `eIMIPCClientBase`/`eIMIPCServerBase`，已确认 IPC 帧按客户端 app ID 使用 1 到 4 字节小端长度前缀，正文是紧凑 JSON。
- `com.csair.ehome.protocal` 是 ehome 自定义启动 URL 的单实例管道；日志中的 `eIMCustomProtocol` 用它转交 `ehome:///...` 启动数据。只连接不发送时没有服务端 greeting，当前没有证据表明它能承载聊天发送。
- `xiaoyu`、截图和取词器使用另外三个带 eIM PID 后缀的 IPC server。它们是子进程业务通道，也不是已确认的聊天发送入口。

## 验收证据

网络实时接收完成必须同时满足：不读数据库、分别观察个人与群聊新消息、产出九个规范字段、群聊保留真实发送人、重连或历史汇合后同一消息只输出一次。

主动发送完成必须分别证明个人与群聊目标稳定 ID 正确、请求只有一次、ACK 成功且消息 ID 可关联、接收端实际只收到一次；客户端 UI 或本地落库只能作为辅助证据。

## 待验证

- `getOneImServiceV2` 的准确业务 JSON，以及首次登录与重连对会话密钥、连接占用的约束。
- 个人和群聊入站消息的命令号、`MSGNOTICE` 结构、正文编码、消息 ID 和服务端投递顺序。
- 网络 watcher 的九字段规范化、重连、游标持久化、自发消息过滤和历史去重。
- 不争抢桌面端唯一登录连接的主动发送入口；本地自定义协议管道当前不具备该证据。
- 除 `result = 0` 外的发送 ACK 错误码、超时、幂等、离线发送和限流行为。

## 相关脚本

- `scripts/eim_runtime.py`：动态确认当前 eIM 登录状态、进程和安装配置路径，不固化安装盘符或账号。
- `scripts/im_tcp_protocol.py`：TCP 外层、登录信封、AES 和命令头原语。
- `scripts/decrypt_im_tcp_capture.py`：离线解密登录及普通 TCP 抓包。
- `scripts/probe_im_tcp_login.py`：按 V1 重连流程分配节点并探测正式登录；桌面端在线时当前会被服务端无 ACK 断开。
- `scripts/npcap_live.py`、`scripts/list_npcap_devices.py`、`scripts/probe_npcap_im.py`：Npcap 适配、设备枚举和只计数探测。
- `scripts/watch_im_tcp_network.ps1`、`scripts/watch_im_tcp_network.py`：现有桌面长连接的被动实时解密。
- `scripts/capture_im_login.ps1`、`scripts/summarize_im_tcp_capture.py`：登录及收发样本捕获和结构汇总。
- `scripts/inspect_eim_protocol_layout.ps1`、`scripts/inspect_eim_ipc_protocol.ps1`：隔离函数级协议结构探测。
