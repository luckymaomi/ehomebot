# eIM 云端历史消息接口事实

本文件记录在已授权本机环境中通过客户端配置、客户端日志或网络观察验证的可复用事实。真实凭据和聊天正文不提交到 Git 仓库。

本文件负责云端漫游历史的 HTTP 查询、认证、分页、详情解码、消息类型和撤回关系，是消息正文与类型解析的事实源；本地数据库仅用于路由、候选定位和对账，见 `eim-database.md`。

## 调查边界

- 研究 eIM 已有的网络通信；本地消息数据库、进程内存和客户端组件分别由对应研究入口负责。
- 优先使用客户端已有配置与日志，其次使用系统连接信息、被动抓包和已确认的历史查询；允许正常网络请求产生预期状态变化。
- 可安装根证书、修改系统或客户端代理。owner 已常驻授权直接构造新的历史查询，并在运行时动态获取当前账号的认证材料。
- 接触客户端和发起请求前动态确认 eIM.exe 与当前登录状态；HTTP 401 按请求来源复核。
- 服务器地址、HTTP 方法、参数、响应字段和认证方式分别取证；未观察到的参数标注为待确认。

## 网络观察方式

- Fiddler Classic 开启 HTTPS 解密后已观察到当前客户端的 CEF/WebView 流量；原生消息漫游接口通过 mitmproxy Local Capture 验证。
- mitmproxy `12.2.3` 的 Windows Local Capture 模式 `--mode local:eIM.exe` 已实际捕获到 eIM 原生 Qt 消息流量，不需要修改 eIM 的代理配置。
- Local Capture 按进程拦截；分析前后记录 `eIM.exe` 运行状态。抓包文件和临时解析产物统一保存到被忽略的 `research-output/`。

## 已确认客户端路由

`D:\ehome\app\config\config.ini` 定义了以下相对路由：

```text
remote-message-client/message/getSessionInfoPage
remote-message-client/message/queryMsgSession
remote-message-client/message/queryRoamingDetail
remote-message-client/message/queryRoamingByGroupId
```

这些配置确认客户端包含对应相对路由；服务器主机、HTTP 方法、调用条件、请求参数、分页规则、响应结构和认证方式列为待参数确认项。

同一 `config.ini` 还定义了 `file-download-server/web/file/app/downloadV2` 作为文件下载候选路由；该路由的真实网络参数和附件下载行为待确认。

## 已确认服务器与传输

- 客户端生产环境配置的 Web 根地址为 `https://ehm.csair.com/`。
- 被动网络观察确认以下历史消息接口均使用 HTTPS `POST`：

```text
https://ehm.csair.com/remote-message-client/message/queryMsgSession
https://ehm.csair.com/remote-message-client/message/queryRoamingDetail
```

- 两个接口的请求 `Content-Type` 均为 `application/x-www-form-urlencoded`。
- 表单均包含 `data`、`sign`、`jsonData`、`signature` 四个字段。
- 当前捕获的 16 个请求 Header 包含 `Accept-Encoding`、`Accept-Language`、`Connection`、`Content-Length`、`Content-Type`、`Host` 和 `User-Agent`；其他 Header 载体待更多现场样本确认。
- 静态调用链与离线解密已经确认 `data`、`sign`、`signature` 和响应 `objRes` 的生成规则。`data` 明文含当前设备、单点登录令牌和用户名，是实际认证载体；真实凭据和聊天正文不提交到 Git 仓库。

### HTTP 加密材料

- `config.ini` 的 `[HTTP]` 段包含 PEM 格式 `RSA_PUBLIC_KEY`。解析确认它是 1024 位 RSA 公钥，公开指数为 65537；skill 只记录规格，不复制真实公钥材料。
- 当前离线复核的 16 个请求样本中，`data` 均为 152 个 Base64 字符，解码后为 112 字节，正好是 7 个 16 字节块；`sign` 均为 172 个 Base64 字符，解码后为 128 字节，正好等于该 RSA 公钥的模长；`signature` 均为 64 个小写十六进制字符。
- 对捕获到的 `sign` 做 RSA 公钥运算后，没有得到 PKCS#1 签名块前缀。这排除了“`sign` 是可由配置公钥直接恢复的普通 PKCS#1 签名”这一候选。静态调用链确认 `sign` 由配置中的 RSA 公钥加密每请求随机字符串生成；新构造的历史请求进一步真实确认加密填充为 PKCS#1 v1.5。
- eIM 的请求随机串生成器在当前进程启动后从 MSVC `rand` 的默认种子 `1` 开始，字符表为小写字母、大写字母、数字，每个随机串连续取 16 次 `rand() % 62`。离线生成的随机串能让当前抓包的所有 `signature` 精确命中，并能解开对应的 `data` 和 `objRes`；这同时确认该序列在当前版本中是确定性的。
- 一组 `jsonData` 完全相同的请求在约 1.1 秒内重复发送时，`data`、`sign`、`signature` 和响应 `objRes` 全部不同，确认协议至少包含每请求随机量。固定密钥加确定性封装不符合当前证据。
- eIM `8.16.020` 的静态调用链已确认普通 HTTP 请求采用以下封装：

```text
生成每请求 16 字节 ASCII 随机字符串
  -> 直接把该随机字符串作为 AES-128 密钥
  -> 使用 AES-128-ECB 和 PKCS#7 填充加密认证 JSON，结果经 Base64 编码后放入 data
  -> 使用配置中的 RSA 公钥加密原始随机字符串，结果经 Base64 编码后放入 sign
```

- 请求构建主路径位于重建版 `eIM.exe` 的 `0xBAC610`；随机字符串生成、AES 加密和 RSA 公钥加密分别进入 `0xBAC520`/`0xBA4060`、`0xBA3970` 和 `0xBA3CE0`。`0xBA3C00` 的 MD5 派生用于响应解密，不是请求 `data` 的 AES 密钥。地址只用于复核当前版本，不作为跨版本稳定接口。
- `jsonData` 是网络表单中的可读业务 JSON。`data` 解密后是独立的紧凑认证 JSON，对象键为 `deviceId`、`ssotoken`、`type`、`username`，当前字段均为字符串且 `type = "pc"`。13 个新样本的认证明文均为 110 字节，使用原始随机串作为 AES 密钥都能通过 PKCS#7、UTF-8 和 JSON 三重校验。
- 从被 Git 忽略的抓包在内存中恢复当前认证后，使用全新随机串和 PKCS#1 v1.5 构造的 `queryMsgSession` 查询请求已实际返回 HTTP 200、`intRes = 0`，响应可按本节规则解密。这同时确认认证位于 `data` 明文，而不是 Cookie、Token Header 或其他自定义 Header。
- 认证材料绑定登录账号、设备和当前登录。换号后使用旧抓包真实返回 `intRes = 1` 和设备不匹配业务错误；同一账号重新登录后使用旧进程抓包也真实返回设备已经变更。每次运行现场捕获当前历史查询，并比较捕获认证用户名与动态发现的当前账号目录；身份变化时获取新的现场样本。

### `signature` 与 JSON 序列化

- 当前安装的 `Qt5Core.dll` 文件版本为 `5.15.2.0`。Qt 5.15.2 官方 `qcryptographichash.h` 明确定义 `QCryptographicHash::Sha256 = 4`，正式确认当前版本在 `0x11E2D60` 传入的算法枚举 `4` 是 SHA-256。
- `0x11E2D60` 的调用链依次执行 `QCryptographicHash` 构造、`addData`、`result` 和 `QByteArray::toHex`；Qt 5.15.2 的 `toHex` 使用小写 `a-f`，因此该函数的稳定语义是 `lower_hex(SHA256(input_bytes))`。
- `0xBABF80` 的调用路径先把业务 `jsonData` 按数组或对象序列化，再把序列化结果与本次请求随机字符串拼接并交给 `0x11E2D60`。离线恢复随机串后，13 个新样本和此前 16 个样本全部精确确认公式为 `lower_hex(SHA256(serialized_jsonData + random_string))`，拼接顺序不是反向。
- 对 10 个 `queryMsgSession` 和 6 个 `queryRoamingDetail` 请求做离线复核，所有 `jsonData` 都能逐字节匹配无缩进、无分隔空格的紧凑 JSON；对象键在当前样本中均按字典序排列。当前样本只包含 ASCII 键和值，尚未用网络样本验证非 ASCII 字符的转义方式。

## 已确认调用链

### 启动后的漫游会话同步

- 客户端启动后调用内部 API `EHOME_API_GET_SESSION_INFO`；安装配置把会话分页路由定义为 `getSessionInfoPage`。
- 调用日志记录的输入包含当前角色 ID 和时间边界；当前观察到首次调用的时间边界为 `0`。
- 会话列表返回后，客户端会对部分会话继续调用 `queryRoamingDetail` 补取详情。
- 当前日志中的页码、游标和结束标志仍待补充现场样本，以确认该调用的会话覆盖范围。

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
- 新构造的分页请求已确认 `size = 50` 可用；这证明 50 是可用页大小，不证明它是服务端上限。
- 连续分页样本确认：首个 `sessionTime = 0`、`size = 5` 的响应最小消息时间为 `T`，下一页请求使用 `sessionTime = T`、`size = 16`，且下一页最大消息时间仍为 `T`。时间边界是包含式，邻页至少会重叠边界消息，消费端必须按 `message_id` 去重。
- 另有两次 `queryMsgSession` 均返回 16 个索引，但客户端分别请求 14 个和 1 个详情；日志中的详情响应数又分别等于 14 和 1。这确认详情批量对应“当前索引页中本地缺失的消息”，详情请求大小通过现场请求参数确定。
- 一个已验证群聊的首次 `size = 5` 索引页全部已存在于本地时，客户端没有调用 `queryRoamingDetail`，但仍正常完成索引范围更新。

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

- 当前 10 个网络样本中，字段顺序均与上表一致；`groupId` 的 JSON 类型为字符串，其余八个字段均为整数。
- 已验证 `sessionType = 0` 表示个人聊天，`sessionType = 1` 表示群聊。
- 个人聊天使用 `userIdMin` 和 `userIdMax` 表示会话双方；此时 `groupId = 0`。
- 群聊使用真实 `groupId` 定位会话。
- 首次请求通常使用 `sessionTime = 0`、`size = 5`。
- 向上翻页把前一页的最小消息时间写入 `sessionTime`；服务端会再次返回该边界时间上的消息。已观察 `size = 16`，也观察到 `size = 17`。这些值是客户端请求行为，不是服务端上限。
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
- `msgParams` 是消息索引数组；一次启动同步场景中观察到 35 个元素，确认详情接口支持批量请求，准确上限待参数确认。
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

- 当前 6 个网络样本中，顶层字段顺序均与上表一致，三个身份字段均为整数；`msgParams[].msgId` 是字符串，`msgParams[].msgTime` 是整数。
- 当前网络样本的 `msgParams` 批量数包括 1、9 和 15；结合日志中已观察的 35，批量上限待参数确认。
- 新构造请求中，单批 50 条详情返回 HTTP 500，拆成每批 20 条后稳定成功。当前导出器因此默认使用 20，35 仍只是客户端日志中观察到的成功批量，服务端准确上限未确认。
- 大规模导出中，三个连续会话的详情响应出现重复 `dwMsgId`。当前只能确认响应存在重复，尚未区分源头是索引页重复、服务端按重复参数返回，还是详情接口自身重复；消费端必须先按 `message_id` 去重，再确认请求 ID 集合没有任何缺失或意外新增。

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
  -> 取 MD5 原始 16 字节结果作为 AES 密钥
  -> AES-128-ECB 解密
  -> 标准 PKCS#7 去填充
  -> 明文 JSON
```

- 普通响应解密函数位于当前版本重建版 `eIM.exe` 的 `0xBA37A0`，通用响应包装位于 `0xBAC530`。底层依次调用 AES-128-ECB EVP 描述符、`EVP_CipherInit_ex`、`EVP_CipherUpdate` 和 `EVP_CipherFinal_ex`；初始化方向参数为 `0`，且未关闭 EVP 默认填充，因此确认是 AES-128-ECB 解密和标准 PKCS#7。
- API ID `0x64` 至 `0x6C` 会进入名为 `Ehome_AES256Decrypt` 的特殊响应路径 `0xBA3480`，使用 32 字节密钥和 16 字节 IV；具体模式和密钥派生尚未确认。当前消息漫游接口证据对应普通 AES-128-ECB 路径。
- 被动抓包保留网络上的 RSA 密文 `sign`；实时构造新的查询请求时，调用方可自选随机字符串，并据此解开对应的新响应。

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
- 真实解密样本确认响应中的 `sessionType`、`groupId` 和 `msgDetails[].msgId` 是字符串，`userId`、角色字段、双方用户字段、`sessionTime`、`size` 和 `msgDetails[].msgTime` 是整数，`end` 是布尔值。
- `end` 是当前漫游页的结束标志。`roamedBegin`、`roamedEnd`、`cloudBegin`、`cloudBeginMsgID` 被写入客户端的漫游范围状态；精确边界语义仍需用连续分页样本验证。
- 完整分页已在一个群聊和一个个人聊天中分别真实到达 `end = true`。群聊样本经 7 页得到 331 条唯一消息，个人样本得到 21 条唯一消息；两者详情均零缺失，邻页重复索引按 `message_id` 去重。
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

- `dwDstUserId` 是接收方用户 ID；个人会话 ID 通过请求中的 `userIdMin`、`userIdMax` 与详情共同规范化。
- `senderRoleType`、`senderRoleId` 与接收方对应字段保留角色身份，可用于同一用户不同角色的消歧。
- `aszMsgContent` 是 Base64 字符串，解码后的字节数与 `dwMsgLen` 一致；纯文本和已确认的结构化类型按下节解码。
- `dwSrcMsgId` 是源消息候选字段。真实撤回样本已确认它精确等于被撤回文本的 `dwMsgId`；真实引用与合并转发样本中该字段均为 `0`，不能据此恢复引用对象。
- 当前详情样本还出现静态字段清单之外的整数 `cterminalType`。详情中的用户、角色、消息、长度、时间、序号、批次、已读、类型和终端字段均实际表现为整数，`aszGroupId` 和 `aszMsgContent` 为字符串，`msgLimit` 为布尔值。
- 当前版本中，详情响应处理函数位于 `0xBC2080`，单条详情字段解析函数位于 `0xBB17C0`。地址只用于静态复核。
- 上述字段名与语义由同一条详情响应解析链确认。

## 消息类型与九字段 `text` 规范

2026-09-08 的真实云端详情已确认 `cmsgType`：`0` 文本、`1` 图片、`2` 语音、`4` 视频、`50` 撤回、`61` 引用、`64` 合并转发。导出的 `message_type` 原样保留该数字；除文本外，`text` 是无多余空格、保留 Unicode 的紧凑 JSON 字符串。键顺序按下表稳定输出。

| `cmsgType` | `text` 规范 | 已确认含义 |
| ---: | --- | --- |
| `0` | 普通 UTF-8 字符串 | 载荷为 10 字节零头、正文和可选尾部 NUL |
| `1` | `{"type":"image","file_name":"...","file_token":"...","file_size":123}` | 图片文件名、下载令牌和字节数 |
| `2` | `{"type":"voice","file_name":"...","file_token":"...","duration_seconds":4}` | 语音文件名、下载令牌和时长秒数 |
| `4` | `{"type":"video","file_name":"...","file_token":"...","file_size":123}` | 视频文件名、下载令牌和字节数 |
| `50` | `{"type":"recall","source_message_id":"...","source_sender_id":"...","source_sender_name":"...","source_message_type":0,"source_text":"..."}` | 撤回记录及云端回查到的原消息；源详情含发送人时追加 ID，并按目录映射追加名称；回查失败时只保留 `type` 与 `source_message_id` |
| `61` | `{"type":"quote","file_name":"...","file_token":"...","file_size":123,"reply_text":"..."}` | 引用 `.txt` 资源及本条回复正文；当前不能给出引用源消息 ID 或完整被引原文 |
| `64` | `{"type":"combined_forward","file_name":"...","file_token":"...","file_size":123,"title":"...","summary":"..."}` | 合并转发 `.txt` 资源、标题和服务端内嵌摘要 |

图片、语音、视频、引用和合并转发共享 346 字节头部：

```text
0..3      大端 uint32
4..304    301 字节 UTF-8 文件名槽，首个 NUL 终止
305..332  28 字节 ASCII fileToken
333..345  13 字节零保留区
346..     类型专有尾部
```

- 图片和视频首四字节是文件字节数；语音首四字节是时长秒数。
- 引用首四字节是 `.txt` 资源字节数；尾部由 10 字节零头、一个控制字节、回复正文和 NUL 组成。
- 合并转发首四字节是 `.txt` 资源字节数；尾部是以 NUL 终止的紧凑 JSON，对应 `simple -> summary`、`title -> title`。
- 撤回样本的 `aszMsgContent` 为 346 字节全零，原消息关系不在载荷中，只来自详情顶层 `dwSrcMsgId`。
- 结构校验失败、未知类型或缺少必需字段时 `text` 输出空字符串，不把本地 `msgContent` 或 `searchText` 当作云端回退。

客户端日志确认头部中的 28 字节值就是 `downloadV2` 实际使用的 `fileToken`。当前只确认令牌和候选路由，尚未确认真实 HTTP 参数、响应封装以及下载所得 `#EHome#...#EHome_EOF#` `.txt` 资源的解密链，因此九字段只导出已确认元数据，不声称已导出附件本体。

## 防撤回可行性

结论：可行，正文事实源为云端，不依赖本地 `msg.db`。

云端恢复流程已经闭合：`cmsgType = 50` 以独立详情存在，顶层 `dwSrcMsgId` 精确指向先前的文本 `dwMsgId`；撤回发生后，再使用该消息 ID 和索引中的消息时间调用 `queryRoamingDetail`，服务端仍返回原消息类型、发送人 ID 和真实正文。历史 Provider 在当前页已含原消息时直接复用详情，否则从 `queryMsgSession` 索引取得源消息时间并补查详情，最后把 `source_message_type`、`source_text` 和可用的 `source_sender_id` 写入撤回记录的结构化 `text`；Provider 可再按启动目录映射追加 `source_sender_name`。

产品 Runtime 已接入白名单个人/群聊的实时 `message_type = 50` 触发，默认开启并以 `[features].anti_recall_enabled = false` 手动关闭；对方 `remote` 与本人桌面手动发送或跨设备同步的 `operator` 都触发，自动回声排除。云端可能晚于 MSGNOTICE 可见，因此最新页最多重试 5 次、每次间隔 1 秒；优先按事件 ID 对齐，未命中时限制为同撤回者、120 秒内最近记录。恢复成功后只发送一条包含云端原文的防撤回提示；文案由 `[messages].anti_recall_notice` 配置，支持 `{sender}` 和 `{source_text}`，不调用额外内容接口或发送第二条消息。实时 MSGNOTICE 撤回事件 ID 是否恒等于云端撤回记录 `dwMsgId` 尚无真实配对样本，必须保留邻近匹配并完成真机验收后才能收紧。

Runtime 的历史功能开关位于 `[features].history_enabled`，默认 `false`；关闭时只禁用总结、龙王榜、潜水榜和普通 Agent 历史工具，不改变云端防撤回查询。万能查询开关位于 `[features].universal_query_enabled`，默认 `true`，与历史和防撤回独立。

阻塞边界：若当前查询页及可访问索引都找不到源消息时间，详情接口不能只凭 `dwSrcMsgId` 构造已确认请求，此时只能导出源消息 ID；云端保留期限、服务端删除策略和非文本撤回源仍需更多长期样本验证。实时事件只负责触发，不把本地落库速度或本地正文作为防撤回前提。

## 当前网络观察限制

- 当前系统连接表中，eIM 的远端地址表现为 `198.18.0.0/15` 范围内地址；该范围常用于虚拟网络或代理转发，业务服务器地址通过客户端日志、TLS SNI/DNS 或代理映射确认。
- 必须结合客户端日志中的 URL、TLS SNI/DNS 或代理映射确认真实主机。
- 当前 Windows 系统代理未启用，网络由名为 `Meta` 的虚拟接口承载；连接表提供映射地址，HTTPS 载荷通过 Local Capture 或代理观察取得。

## 待验证

- `getSessionInfoPage` 与 `queryRoamingByGroupId` 的完整 URL、HTTP 方法、请求和响应结构。
- `queryMsgSession` 中 `userId`、角色字段与个人/群会话身份的精确关系。
- `queryRoamingDetail` 的准确详情批量上限。
- `msgDetails` 索引的 JSON 标量类型、排序规则和连续分页结束条件，以及各漫游范围字段的精确边界语义。
- 尚未出现的云端类型及其 `aszMsgContent` 结构；已确认类型不再由本地编号推断。
- `ssotoken`、请求随机串和三个认证字段的服务端有效期。
- `jsonData` 含非 ASCII 字符时的具体转义形式，以及字段顺序是否始终由 Qt 对象键排序决定。
- API ID `0x64` 至 `0x6C` 特殊 AES-256 响应路径的具体模式、密钥派生和适用接口。
- `getSessionInfoPage` 是否能完整枚举所有个人会话、群聊和角色会话。
- `downloadV2` 的真实 HTTP 参数、响应封装和附件下载结果；在闭合前不把云端历史描述为可导出附件本体，也不凭 `fileToken` 拼接下载 URL。
- 引用及合并转发 `.txt` 资源的 `#EHome#...#EHome_EOF#` 解密规则。当前 `cmsgType = 61` 的 11 个样本和 `64` 的 3 个样本中 `dwSrcMsgId` 均为 `0`，只能导出回复正文或摘要，不能恢复引用对象或完整内部消息。

## 当前自动化入口

历史读取由 EhomeBot 的 Agent HistoryProvider 子功能和根目录 `python nanhang_history.py` 独立入口消费；机器人主入口仍为根目录 `python main.py`，两套产品路径共享协议事实但不共享生命周期：

1. `src/history/eim/capture_addon.py` 使用 `--mode local:eIM.exe` 等待 `queryMsgSession` 或 `queryRoamingDetail`，在实时 addon 内恢复并验证认证，通过受控 stdout 管道交给主进程内存；检测成功后等待用户按 Enter 再正常关闭 Local Capture。
2. `src/history/eim/directory.py` 从一致快照建立当前账号的会话、联系人和群成员上下文。
3. `history_export/xlsx.py` 使用 openpyxl 生成并读取五列会话目录；Excel 是可选筛选计划，默认文件名带日期时刻与 12 位唯一后缀；交互输入路径会剥掉成对引号/反引号。未提供 `--plan` 时独立入口默认选择当前账号全部会话且不设日期边界。
4. `src/history/eim/provider.py` 调用两个已确认历史接口，按公开时间和消息 ID 边界分页、跨页去重并规范化九字段记录；Agent 工具返回结构化证据或 artifact，根目录独立入口将全部或指定会话同步写入九字段 NDJSON 与可读 TXT。

消息类型取证脚本随 Skill 提交：`scripts/cloud/capture_cloud_message_types.py` 采集文本、图片、语音、视频和撤回，并支持撤回后云端复查；`scripts/cloud/probe_cloud_structured_messages.py` 以本地 ID 定位引用和合并转发候选后只向云端取详情。真实正文、真实 ID、完整 Base64 和二进制载荷仅写入被忽略的 `research-output/`。

入口使用当前现场捕获。认证材料按 EIM 当前进程会话隔离；确认的 `deviceId` 失配会触发一次重新捕获，不被误报为客户端退出登录。依赖缺失、捕获失败、当前登录变化和部分导出分别返回可操作状态；HTTP 401 记录请求来源并复核当前 eIM 状态，客户端进程仍在运行时继续任务。
