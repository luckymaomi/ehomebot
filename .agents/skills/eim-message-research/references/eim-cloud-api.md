# eIM 云端历史消息接口事实

本文件只记录在已授权本机环境中通过客户端配置、客户端日志或被动网络观察验证过的可复用事实。禁止写入真实员工号、姓名、聊天正文、Cookie、Token、派生认证材料、完整请求或完整响应样本。

本文件只负责云端漫游历史的 HTTP 查询、认证、分页和详情解码，不负责本地数据库。

## 调查边界

- 只研究 eIM 已有的网络通信，不读取或修改本地消息数据库，不读取进程内存，不注入、不 Hook。
- 优先使用客户端已有配置与日志，其次使用系统连接信息、被动抓包和已确认的历史查询；允许正常网络请求产生预期状态变化。
- 不安装根证书、不修改系统或客户端代理。owner 已常驻授权直接构造新的历史查询，无需按请求再次确认；不得复用过期或其他账号的认证材料。
- 接触客户端和发起请求前动态确认 `eIM.exe`、当前账号与登录状态；发现退出登录或 HTTP 401 时立即停止，并只报告“检测到退出登录，已停止”。
- 服务器地址、HTTP 方法、参数、响应字段和认证方式分别取证；不能用接口名称推测未观察到的部分。

## 网络观察方式

- Fiddler Classic 开启 HTTPS 解密后只能观察到当前客户端的 CEF/WebView 流量，未观察到原生消息漫游接口。搜索结果为空不能证明接口未调用。
- mitmproxy `12.2.3` 的 Windows Local Capture 模式 `--mode local:eIM.exe` 已实际捕获到 eIM 原生 Qt 消息流量，不需要修改 eIM 的代理配置。
- Local Capture 只按进程拦截；分析前后仍须检查 `eIM.exe` 是否保持登录。抓包文件和临时解析产物不得进入 Git，项目入口统一保存到被忽略的 `research-output/`。

## 已确认客户端路由

`D:\ehome\app\config\config.ini` 定义了以下相对路由：

```text
remote-message-client/message/getSessionInfoPage
remote-message-client/message/queryMsgSession
remote-message-client/message/queryRoamingDetail
remote-message-client/message/queryRoamingByGroupId
```

这些配置只证明客户端包含对应相对路由，尚不能单独证明服务器主机、HTTP 方法、调用条件、请求参数、分页规则、响应结构或认证方式。

同一 `config.ini` 还定义了 `file-download-server/web/file/app/downloadV2` 作为文件下载候选路由；目前只确认配置存在，尚未在真实网络样本中观察到该路由，因此不能据此构造请求或声明附件可下载。

## 已确认服务器与传输

- 客户端生产环境配置的 Web 根地址为 `https://ehm.csair.com/`。
- 被动网络观察确认以下历史消息接口均使用 HTTPS `POST`：

```text
https://ehm.csair.com/remote-message-client/message/queryMsgSession
https://ehm.csair.com/remote-message-client/message/queryRoamingDetail
```

- 两个接口的请求 `Content-Type` 均为 `application/x-www-form-urlencoded`。
- 表单均包含 `data`、`sign`、`jsonData`、`signature` 四个字段。
- 当前捕获的 16 个请求 Header 均只有 `Accept-Encoding`、`Accept-Language`、`Connection`、`Content-Length`、`Content-Type`、`Host` 和 `User-Agent`，未观察到 `Cookie`、`Authorization` 或自定义认证 Header。这只排除当前样本中的 Header 载体；不能据此声明请求不需要认证。
- 静态调用链与离线解密已经确认 `data`、`sign`、`signature` 和响应 `objRes` 的生成规则。`data` 明文含当前设备、单点登录令牌和用户名，是实际认证载体；四个网络字段及其明文真实值不得写入 skill、项目文件或 Git。

### HTTP 加密材料

- `config.ini` 的 `[HTTP]` 段包含 PEM 格式 `RSA_PUBLIC_KEY`。解析确认它是 1024 位 RSA 公钥，公开指数为 65537；skill 只记录规格，不复制真实公钥材料。
- 当前离线复核的 16 个请求样本中，`data` 均为 152 个 Base64 字符，解码后为 112 字节，正好是 7 个 16 字节块；`sign` 均为 172 个 Base64 字符，解码后为 128 字节，正好等于该 RSA 公钥的模长；`signature` 均为 64 个小写十六进制字符。
- 对捕获到的 `sign` 做 RSA 公钥运算后，没有得到 PKCS#1 签名块前缀。这排除了“`sign` 是可由配置公钥直接恢复的普通 PKCS#1 签名”这一候选。静态调用链确认 `sign` 由配置中的 RSA 公钥加密每请求随机字符串生成；新构造的只读请求进一步真实确认加密填充为 PKCS#1 v1.5。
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
- 从被 Git 忽略的抓包在内存中恢复当前认证后，使用全新随机串和 PKCS#1 v1.5 构造的 `queryMsgSession` 只读请求已实际返回 HTTP 200、`intRes = 0`，响应可按本节规则解密。这同时确认认证位于 `data` 明文，而不是 Cookie、Token Header 或其他自定义 Header。
- 认证材料绑定登录账号、设备和当前登录。换号后使用旧抓包真实返回 `intRes = 1` 和设备不匹配业务错误；同一账号重新登录后使用旧进程抓包也真实返回设备已经变更。因此公开入口不接受抓包路径，每次运行都现场捕获当前历史查询；导出器仍会比较捕获认证用户名与动态发现的当前账号目录，发现不一致时在发出任何云端请求前拒绝。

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
- 新构造的只读分页请求已确认 `size = 50` 可用；这证明 50 是可用页大小，不证明它是服务端上限。
- 连续分页样本确认：首个 `sessionTime = 0`、`size = 5` 的响应最小消息时间为 `T`，下一页请求使用 `sessionTime = T`、`size = 16`，且下一页最大消息时间仍为 `T`。时间边界是包含式，邻页至少会重叠边界消息，消费端必须按 `message_id` 去重。
- 另有两次 `queryMsgSession` 均返回 16 个索引，但客户端分别只请求 14 个和 1 个详情；日志中的详情响应数又分别等于 14 和 1。这进一步确认详情批量是“当前索引页中本地缺失的消息”，不能用索引页大小推导详情请求大小。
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

- 当前 6 个网络样本中，顶层字段顺序均与上表一致，三个身份字段均为整数；`msgParams[].msgId` 是字符串，`msgParams[].msgTime` 是整数。
- 当前网络样本的 `msgParams` 批量数包括 1、9 和 15；结合日志中已观察的 35，只能确认接口支持不同批量数，仍不能据此确定上限。
- 新构造请求中，单批 50 条详情返回 HTTP 500，拆成每批 20 条后稳定成功。当前导出器因此默认使用 20，35 仍只是客户端日志中观察到的成功批量，服务端准确上限未确认。
- 大规模只读导出中，三个连续会话的详情响应出现重复 `dwMsgId`。当前只能确认响应存在重复，尚未区分源头是索引页重复、服务端按重复参数返回，还是详情接口自身重复；消费端必须先按 `message_id` 去重，再确认请求 ID 集合没有任何缺失或意外新增。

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

- `dwDstUserId` 是接收方用户 ID；个人会话 ID 仍应结合请求中的 `userIdMin`、`userIdMax` 规范化，不能只依赖单条详情。
- `senderRoleType`、`senderRoleId` 与接收方对应字段保留角色身份，可用于同一用户不同角色的消歧。
- `aszMsgContent` 是消息正文或附件引用的原始载荷。纯文本类型能否直接作为正文，以及图片、文件、引用、通知等类型的二次 JSON/结构化编码，必须按 `cmsgType` 验证，不能把所有类型都当普通文本或文件本体。
- 真实解密样本确认 `aszMsgContent` 是 Base64 字符串，解码后的字节数与 `dwMsgLen` 一致。当前 `cmsgType = 0` 样本以 10 个零字节开头，余下内容去除末尾零字节后是 UTF-8 正文；图片类型 `1` 的样本解码后约 347 字节，包含 3 字节头部、两段 ASCII 标识和大量零填充，未检测到 JPG/PNG/GIF 等文件魔数，因此不能直接保存为图片本体。
- 对已授权抓包的 `cmsgType = 1` 样本，Base64 解码结果的可打印段长度约为 38 和 28 字节，且主体存在大量 `0x00`；这只能证明载荷包含图片相关引用/元数据，不能从该字段单独恢复原始图片。
- 已观察的 `cmsgType = 50` 载荷结构并不完全一致，当前不能用单一文本规则还原；未知和二进制类型保留为空文本，避免把任意二进制误报为正文。
- 当前详情样本还出现静态字段清单之外的整数 `cterminalType`。详情中的用户、角色、消息、长度、时间、序号、批次、已读、类型和终端字段均实际表现为整数，`aszGroupId` 和 `aszMsgContent` 为字符串，`msgLimit` 为布尔值。
- 当前版本中，详情响应处理函数位于 `0xBC2080`，单条详情字段解析函数位于 `0xBB17C0`。地址只用于静态复核。
- 上述字段名与语义由同一条详情响应解析链确认；字段的 JSON 标量类型、时间单位、群 ID 编码和空值规则仍需用真实只读响应验证。

## 当前网络观察限制

- 当前系统连接表中，eIM 的远端地址表现为 `198.18.0.0/15` 范围内地址；该范围常用于虚拟网络或代理转发，不能据此确认业务服务器地址。
- 必须结合客户端日志中的 URL、TLS SNI/DNS 或代理映射确认真实主机。
- 当前 Windows 系统代理未启用，网络由名为 `Meta` 的虚拟接口承载；直接读取连接表只能看到映射地址，HTTPS 载荷仍不可见。

## 待验证

- `getSessionInfoPage` 与 `queryRoamingByGroupId` 的完整 URL、HTTP 方法、请求和响应结构。
- `queryMsgSession` 中 `userId`、角色字段与个人/群会话身份的精确关系。
- `queryRoamingDetail` 的准确详情批量上限。
- `msgDetails` 索引的 JSON 标量类型、排序规则和连续分页结束条件，以及各漫游范围字段的精确边界语义。
- 详情字段的 JSON 标量类型、`dwSendTime` 单位、`aszGroupId` 编码与空值规则；还需按 `cmsgType` 验证 `aszMsgContent` 的纯文本和结构化正文还原方式。
- `ssotoken`、请求随机串和三个认证字段的服务端有效期。
- `jsonData` 含非 ASCII 字符时的具体转义形式，以及字段顺序是否始终由 Qt 对象键排序决定。
- API ID `0x64` 至 `0x6C` 特殊 AES-256 响应路径的具体模式、密钥派生和适用接口。
- `getSessionInfoPage` 是否能完整枚举所有个人会话、群聊和角色会话。
- 尚未确认任何云端附件下载路由、请求参数或响应格式；在获得新的只读网络证据前，不能声称云端历史可以导出图片/文件本体，也不能凭 `fileToken` 或标识拼接下载 URL。

## 当前自动化入口

根目录 `python -X utf8 start.py` 是唯一产品入口，内部流程如下：

1. `src/nanhang_history/capture_addon.py` 使用 `--mode local:eIM.exe` 等待 `queryMsgSession` 或 `queryRoamingDetail`，在实时 addon 内恢复并验证认证，通过受控 stdout 管道交给主进程内存；检测成功后等待用户按 Enter 再正常关闭 Local Capture。
2. `src/nanhang_history/directory.py` 从只读一致快照建立当前账号的会话、联系人和群成员上下文。
3. `src/nanhang_history/xlsx.py` 使用 openpyxl 生成并读取五列会话目录；用户只给需要导出的行填写日期。
4. `src/nanhang_history/cloud.py` 调用两个已确认只读接口，按 Excel 行分页补齐、跨行去重并按页刷新；CLI 为每个会话写入分类目录下的独立九字段 NDJSON，并在导出根目录生成总 `summary.json`。

入口不会主动寻找或重用旧 `.mitm`。依赖缺失、捕获失败、当前登录变化和部分导出分别返回可操作状态；HTTP 401 或 eIM 退出登录立即停止。
