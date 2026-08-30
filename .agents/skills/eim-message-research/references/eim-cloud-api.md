# eIM 云端接口事实

本文件只记录在已授权本机环境中通过客户端配置、客户端日志或被动网络观察验证过的可复用事实。禁止写入真实员工号、姓名、聊天正文、Cookie、Token、派生认证材料、完整请求或完整响应样本。

## 调查边界

- 只研究 eIM 已有的网络通信，不读取或修改本地消息数据库，不读取进程内存，不注入、不 Hook。
- 优先使用客户端已有配置与日志，其次使用不改变客户端状态的系统连接信息和被动抓包。
- 不安装根证书、不修改系统或客户端代理、不主动重放接口，除非 owner 后续明确授权该具体操作。
- 每个调查步骤前后确认 `eIM.exe` 和登录状态；一旦发现客户端因调试或分析退出登录，立即停止，并报告“检测到退出登录，已停止”。
- 服务器地址、HTTP 方法、参数、响应字段和认证方式分别取证；不能用接口名称推测未观察到的部分。

## 网络观察方式

- Fiddler Classic 开启 HTTPS 解密后只能观察到当前客户端的 CEF/WebView 流量，未观察到原生消息漫游接口。搜索结果为空不能证明接口未调用。
- mitmproxy `12.2.3` 的 Windows Local Capture 模式 `--mode local:eIM.exe` 已实际捕获到 eIM 原生 Qt 消息流量，不需要修改 eIM 的代理配置。
- Local Capture 只按进程拦截；分析前后仍须检查 `eIM.exe` 是否保持登录。抓包文件和临时解析产物只保留在本机临时目录，不进入项目或 Git。

## 已确认客户端路由

`D:\ehome\app\config\config.ini` 定义了以下相对路由：

```text
remote-message-client/message/getSessionInfoPage
remote-message-client/message/queryMsgSession
remote-message-client/message/queryRoamingDetail
remote-message-client/message/queryRoamingByGroupId
```

这些配置只证明客户端包含对应相对路由，尚不能单独证明服务器主机、HTTP 方法、调用条件、请求参数、分页规则、响应结构或认证方式。

## 已确认服务器与传输

- 客户端生产环境配置的 Web 根地址为 `https://ehm.csair.com/`。
- 被动网络观察确认以下历史消息接口均使用 HTTPS `POST`：

```text
https://ehm.csair.com/remote-message-client/message/queryMsgSession
https://ehm.csair.com/remote-message-client/message/queryRoamingDetail
```

- 两个接口的请求 `Content-Type` 均为 `application/x-www-form-urlencoded`。
- 表单均包含 `data`、`sign`、`jsonData`、`signature` 四个字段。
- 当前捕获的请求 Header 中未观察到 `Cookie` 或 `Authorization`。这只排除本次样本中的这两种 Header 载体；不能据此声明请求不需要认证。
- 静态调用链已确认 `data` 和 `sign` 的主要生成路径；`signature` 的密钥材料、精确计算顺序和认证职责仍未确认。三者的真实值不得写入 skill、项目文件或 Git。
- 启动网络诊断日志还出现 `st2.ehome.csair.com:7065`；当前只能确认它是 eIM 的长连接候选，不能把它当作历史消息 HTTP 接口。

### HTTP 加密材料

- `config.ini` 的 `[HTTP]` 段包含 PEM 格式 `RSA_PUBLIC_KEY`。解析确认它是 1024 位 RSA 公钥，公开指数为 65537；skill 只记录规格，不复制真实公钥材料。
- 当前全部请求样本中，`data` Base64 解码后为 112 字节，正好是 7 个 16 字节块；`sign` Base64 解码后为 128 字节，正好等于该 RSA 公钥的模长；`signature` 为 64 个十六进制字符。
- 对捕获到的 `sign` 做 RSA 公钥运算后，没有得到 PKCS#1 签名块前缀。这排除了“`sign` 是可由配置公钥直接恢复的普通 PKCS#1 签名”这一候选。静态调用链进一步确认 `sign` 由配置中的 RSA 公钥加密每请求随机字符串生成；具体 RSA 填充方式仍待确认。
- `signature` 不等于当前样本中 `jsonData`、`data`、`sign` 或常见拼接的直接 SHA-256/SM3；它可能包含未在网络中明文出现的密钥材料，不能按普通散列复算。
- 一组 `jsonData` 完全相同的请求在约 1.1 秒内重复发送时，`data`、`sign`、`signature` 和响应 `objRes` 全部不同，确认协议至少包含每请求随机量。固定密钥加确定性封装不符合当前证据。
- eIM `8.16.020` 的静态调用链已确认普通 HTTP 请求采用以下封装：

```text
生成每请求 16 字节随机字符串
  -> 对随机字符串计算 MD5，取原始 16 字节摘要作为 AES 密钥
  -> 使用 AES-128-ECB 和 PKCS#7 填充加密 jsonData，结果经 Base64 编码后放入 data
  -> 使用配置中的 RSA 公钥加密原始随机字符串，结果经 Base64 编码后放入 sign
```

- 请求构建主路径位于重建版 `eIM.exe` 的 `0xBAC610`；随机字符串生成、MD5、AES 加密和 RSA 公钥加密分别进入 `0xBAC520`/`0xBA4060`、`0xBA3C00`、`0xBA3970` 和 `0xBA3CE0`。地址只用于复核当前版本，不作为跨版本稳定接口。
- `jsonData` 是网络表单中的可读业务 JSON；`data` 是同一业务参数经过上述应用层加密后的副本。服务端为什么同时要求两者、二者参与 `signature` 的顺序和有效期仍待验证。

## 已确认调用链

### 启动后的漫游会话同步

- 客户端启动后调用内部 API `EHOME_API_GET_SESSION_INFO`；安装配置把会话分页路由定义为 `getSessionInfoPage`。
- 调用日志记录的输入包含当前角色 ID 和时间边界；当前观察到首次调用的时间边界为 `0`。
- 会话列表返回后，客户端会对部分会话继续调用 `queryRoamingDetail` 补取详情。
- 当前日志没有出现可证明全部页已枚举完成的页码、游标或结束标志，因此不能声明该调用已覆盖所有会话。

### 打开会话与向上翻页

已观察到稳定的两阶段顺序：

```text
本地历史结果
  -> queryMsgSession 取得一页消息索引
  -> 客户端与本地已有消息比较
  -> queryRoamingDetail 仅查询缺失消息的详情
  -> 详情写入展示链路
```

- 首次打开一个已验证群聊时，本地先取 5 条，`queryMsgSession` 也请求 5 条。
- 向上翻页时，已观察 `queryMsgSession` 请求 16 条；客户端去重后，分别只为其中缺失的 11 条和 4 条请求详情。
- `queryMsgSession` 日志同时记录请求时间边界、请求数量，以及响应的实际数量、最小消息时间和最大消息时间。
- 上述 `5` 和 `16` 是当前客户端场景中的观察值，不是已确认的服务端固定页大小或最大批量。

## 已确认索引请求结构

`queryMsgSession` 的 `jsonData` 是 JSON 对象，字段如下：

```text
groupId
roleId
roleType
sessionTime
sessionType
size
userId
userIdMax
userIdMin
```

- 已验证 `sessionType = 0` 表示个人聊天，`sessionType = 1` 表示群聊。
- 个人聊天使用 `userIdMin` 和 `userIdMax` 表示会话双方；此时 `groupId = 0`。
- 群聊使用真实 `groupId` 定位会话。
- 首次请求通常使用 `sessionTime = 0`、`size = 5`。
- 向上翻页把前一页的时间边界写入 `sessionTime`；已观察 `size = 16`，也观察到 `size = 17`。这些值是客户端请求行为，不是服务端上限。
- `userId`、`roleId` 与 `roleType` 的精确业务关系仍需更多会话样本确认。

## 已确认详情请求结构

客户端在一次失败重试日志中完整记录了 `queryRoamingDetail` 请求对象。去除所有真实值后，结构为：

```text
aipUrl
cOperType
jsonData
  dwDstUserId
  msgParams[]
    msgId
    msgTime
  receiverRoleId
  receiverRoleType
overTime
roleID
sessionID
```

- 已观察 `cOperType = 0`、`overTime = 60`，但二者在协议层的准确语义仍需网络证据确认。
- `msgParams` 是消息索引数组；一次启动同步场景中观察到 35 个元素，说明详情接口支持批量请求，但尚不能把 35 当作批量上限。
- 成功日志显示详情响应条目数可与请求的缺失消息数一致；原始响应字段和正文承载方式仍待确认。

被动网络观察进一步确认，传输层 `queryRoamingDetail.jsonData` 的有效业务字段为：

```text
dwDstUserId
msgParams[]
  msgId
  msgTime
receiverRoleId
receiverRoleType
```

其中 `msgParams` 由上一阶段返回的消息 ID 和消息时间组成，客户端只为本地缺失的索引批量获取详情。

## 已确认响应信封

`queryMsgSession` 和 `queryRoamingDetail` 的 HTTP 响应外层均为 JSON：

```json
{
  "intRes": 0,
  "msgRes": "成功",
  "objRes": "<Base64 编码的应用层密文>"
}
```

- 当前成功样本中 `intRes = 0`、`msgRes = "成功"`。
- `objRes` 并非直接可读的消息 JSON；Base64 解码后仍是应用层密文。
- 普通 HTTP 响应的应用层解密路径已经静态确认：

```text
objRes Base64 解码
  -> 对本次请求的原始随机字符串计算 MD5
  -> 取 MD5 原始 16 字节摘要作为 AES 密钥
  -> AES-128-ECB 解密
  -> 标准 PKCS#7 去填充
  -> 明文 JSON
```

- 普通响应解密函数位于当前版本重建版 `eIM.exe` 的 `0xBA37A0`，通用响应包装位于 `0xBAC530`。底层依次调用 AES-128-ECB EVP 描述符、`EVP_CipherInit_ex`、`EVP_CipherUpdate` 和 `EVP_CipherFinal_ex`；初始化方向参数为 `0`，且未关闭 EVP 默认填充，因此确认是 AES-128-ECB 解密和标准 PKCS#7。
- API ID `0x64` 至 `0x6C` 会进入名为 `Ehome_AES256Decrypt` 的特殊响应路径 `0xBA3480`，使用 32 字节密钥和 16 字节 IV；具体模式和密钥派生尚未确认。当前消息漫游接口证据对应普通 AES-128-ECB 路径。
- 被动抓包只保留了网络上的 RSA 密文 `sign`，没有服务器 RSA 私钥，因此事后仅凭抓包不能恢复当次随机字符串，也不能解开已有 `objRes`。不过协议链已经说明：若后续获得明确授权构造新的只读请求，调用方可自选随机字符串，并据此解开对应的新响应。

### `queryMsgSession` 明文结构

eIM `8.16.020` 的 `eIMDBTaskEhome::ApiGetMsgListV1` 静态解析路径已确认，解密后的 JSON 对象至少包含：

```text
msgDetails[]
  msgId
  msgTime
end
roamedBegin
roamedEnd
cloudBegin
cloudBeginMsgID
```

- `msgDetails` 是消息索引数组。客户端把其中的 `msgId` 和 `msgTime` 组成下一阶段 `queryRoamingDetail.msgParams[]`；这里只能取得索引，正文来自详情接口。
- `end` 是当前漫游页的结束标志。`roamedBegin`、`roamedEnd`、`cloudBegin`、`cloudBeginMsgID` 被写入客户端的漫游范围状态；精确边界语义仍需用连续分页样本验证。
- 解析函数当前版本地址为 `0x1126E80`。该地址只用于复核当前版本，不作为跨版本稳定接口。

### `queryRoamingDetail` 明文结构

`ehomehttpreq::ApiGetMsgDetailV1::finishRequest` 在解密 `objRes` 后要求明文根节点为 JSON 数组，并逐项调用消息详情解析函数。每个详情对象至少读取以下网络字段：

```text
dwSrcUserId
dwDstUserId
senderRoleType
senderRoleId
receiverRoleType
receiverRoleId
aszGroupId
dwMsgId
clsGroup
dwGroupTime
cmsgType
cofflineMsg
cread
callReply
dwSrcMsgId
cbatchTotal
cbatchSerial
nofflineBatchTotal
nofflineBatchSerial
dwMsgLen
dwSendTime
seqId
aszMsgContent
msgLimit
```

规范化所需的主要映射已经可以确定：

```text
sender_id        <- dwSrcUserId
message_id       <- dwMsgId
message_type     <- cmsgType
sent_at          <- dwSendTime
text 原始载荷    <- aszMsgContent
群会话候选 ID    <- aszGroupId
```

- `dwDstUserId` 是接收方用户 ID；个人会话 ID 仍应结合请求中的 `userIdMin`、`userIdMax` 规范化，不能只依赖单条详情。
- `senderRoleType`、`senderRoleId` 与接收方对应字段保留角色身份，可用于同一用户不同角色的消歧。
- `aszMsgContent` 是消息正文原始载荷。纯文本类型能否直接作为正文，以及图片、文件、引用、通知等类型的二次 JSON/结构化编码，仍需按 `cmsgType` 验证，不能把所有类型都直接当普通文本。
- 当前版本中，详情响应处理函数位于 `0xBC2080`，单条详情字段解析函数位于 `0xBB17C0`。地址只用于静态复核。
- 上述字段名与语义由同一条详情响应解析链确认；字段的 JSON 标量类型、时间单位、群 ID 编码和空值规则仍需用真实只读响应验证。

## 当前网络观察限制

- 当前系统连接表中，eIM 的远端地址表现为 `198.18.0.0/15` 范围内地址；该范围常用于虚拟网络或代理转发，不能据此确认业务服务器地址。
- 必须结合客户端日志中的 URL、TLS SNI/DNS 或代理映射确认真实主机。
- 当前 Windows 系统代理未启用，网络由名为 `Meta` 的虚拟接口承载；直接读取连接表只能看到映射地址，HTTPS 载荷仍不可见。

## 待验证

- `getSessionInfoPage` 与 `queryRoamingByGroupId` 的完整 URL、HTTP 方法、请求和响应结构。
- `queryMsgSession` 中 `userId`、角色字段与个人/群会话身份的精确关系。
- `queryMsgSession` 的结束条件，以及 `queryRoamingDetail` 的详情批量上限。
- `msgDetails` 索引的 JSON 标量类型、排序规则和连续分页结束条件，以及各漫游范围字段的精确边界语义。
- 详情字段的 JSON 标量类型、`dwSendTime` 单位、`aszGroupId` 编码与空值规则；还需按 `cmsgType` 验证 `aszMsgContent` 的纯文本和结构化正文还原方式。
- `sign` 的 RSA 填充方式，`signature` 的密钥和计算顺序，以及 `data`、`sign`、`signature` 的有效期和认证职责。
- API ID `0x64` 至 `0x6C` 特殊 AES-256 响应路径的具体模式、密钥派生和适用接口。
- 能否在不读取进程内存、不 Hook 的前提下，使用配置公钥和自选临时对称密钥构造只读请求并解开对应响应；主动重放前必须取得 owner 对该具体动作的明确授权。
- `getSessionInfoPage` 是否能完整枚举所有个人会话、群聊和角色会话。
