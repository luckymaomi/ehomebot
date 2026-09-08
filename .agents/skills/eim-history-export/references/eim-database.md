# eIM 本地数据库事实

本文件记录本地数据库的已验证格式和字段映射。真实凭据和聊天正文不提交到 Git 仓库。

本文件只负责本地持久化格式、会话路由、候选定位和对账。消息正文、消息类型、附件标识和撤回关系的产品事实以云端 `queryMsgSession` / `queryRoamingDetail` 为准，见 `eim-cloud-api.md`；本地字段不得作为导出的权威回退。

## 已验证环境

- 程序路径：`D:\ehome\app\eIM.exe`。
- 已观察版本：`8.16.020`。
- 已观察组件：Qt `5.15.2`、QtWebEngine、CEF、OpenSSL、`websocket_mg.dll`。
- 用户数据根目录：`%LOCALAPPDATA%\Csair\eIM`。
- 账号数据布局：`<账号>\db\contact.db` 与 `<账号>\db\msg.db`。
- 两类数据库都存在 SQLite WAL 边车文件 `-wal` 和 `-shm`。

路径和版本只是当前观察结果，不是永久常量。运行时必须重新发现，目录或版本不匹配时明确报告。

## 已验证文件变换

当前观察到的 `msg.db`、`contact.db` 和 `user.db` 主文件不以明文 SQLite 文件头开头。每个已观察账号均可按以下方式在内存中还原：

1. 将主库前 16 个加密字节与 `b"SQLite format 3\x00"` 异或，得到当前账号的 16 字节变换值。
2. 从文件偏移 0 开始，用该 16 字节值循环异或整个主库。
3. 结果具有合法 SQLite 文件头，已观察页大小为 1024 字节。

对当前已授权账号的 `msg.db` 与 `contact.db` 分别执行该变换，并在内存反序列化前把 SQLite 文件头的读写版本字节由 WAL 模式临时改为回滚模式，两库的 `PRAGMA quick_check` 均返回 `ok`。

当前证据不支持把它称为 SQLCipher；已验证格式是标准 SQLite 页外包一层 16 字节循环异或变换。

## WAL 合并事实

- `-wal` 的 32 字节容器头和 24 字节帧头是标准 SQLite WAL 结构。
- WAL 页载荷使用与同账号主库相同的 16 字节循环异或；每个页载荷从密钥偏移 0 重新开始。
- 当前验证按 WAL 头 salt 筛选完整帧，找到最后一个 `db_size != 0` 的提交帧，只应用该帧及之前的页，并按提交帧声明的数据库页数调整快照。
- 上述合并后的消息库与联系人库 `PRAGMA quick_check` 均返回 `ok`，并能读取当前 WAL 中的表与行。
- WAL 帧 checksum 的独立校验仍待实现；在此之前，生产读取还需要通过读取前后元数据一致性和 `quick_check` 拒绝并发撕裂快照。

## Schema 事实来源

`D:\ehome\app\config\db_update.xml` 声明数据库版本与迁移。运行时以重建快照的 `sqlite_master` 为准，XML 用于字段语义证据；版本变化必须显式处理。

### 消息库

核心消息表：

```sql
t_msg_records(
  msgid_, uid_, sid_, sessionType, roleType, msgType, msgTime,
  senderID, senderRoleType, senderRoleID, readEcho, msgSendType,
  flag, parentID, foldType, searchText, msgContent
)
```

相关表包括 `t_file_info`、`t_file_msg_infos`、`t_service_records`、`t_grpsendmsg_records`、`t_store_msg` 和 `t_roam_info`。

### 联系人与会话库

- `t_session`：以 `(sid_, uid_)` 唯一标识会话，包含 `type`、`title`、更新时间、未读状态和群会话元数据。
- `t_session_emp`：把会话 `sid_` 映射到成员 `eid_`，并保存群昵称、成员身份和标志位。
- `t_emps`：把员工 `eid_` 映射到员工号和显示姓名。
- `t_service`：保存服务号元数据。

### 用户库

- `userdb\user.db` 的 `t_login_user` 保存内部员工 ID `eid_`、账号 `ucode` 和显示姓名 `name`。
- 账号目录名与 `t_login_user.ucode` 对应；消息中的当前用户身份使用内部 `eid_`，`senderID` 使用该内部标识。
- 用户库可包含多个历史登录账号；当前活动账号通过运行时账号上下文识别。

## 已验证会话与方向映射

- `t_msg_records.sessionType = 0` 且 `t_session.type = 0` 为个人聊天；个人会话的 `sid_` 可映射到对方的 `t_emps.eid_`，会话标题字段可能为空，需要使用对方员工姓名。
- `t_msg_records.sessionType = 1` 且 `t_session.type = 1` 为群聊；群名称来自 `t_session.title`。
- 单成员群真实样本中，客户端可见的连续纯文本消息与消息表记录逐条一致，没有发现数据库重复行。
- `msgSendType` 在当前登录员工发送的真实消息中出现过 `0` 和 `1`；消息方向以 `senderID` 与当前登录员工 `t_login_user.eid_` 的匹配结果判断。
- 角色会话可能使消息行的 `uid_` 不等于登录员工 `eid_`；关联 `t_session` 时必须使用消息行自己的 `(sid_, uid_)`。
- 同账号手机跨设备同步的私聊原始 MSGNOTICE `sessionType=3` 落库为个人 `sessionType=0`，群聊原始 `sessionType=4` 落库为群聊 `sessionType=1`；两类记录的发送者均为当前账号。原始同步类型只属于实时渠道边界，不写入统一历史合同。
- 手机同步视频原始 `messageType=4` 落库为视频 `msgType=3`。实时、云端和本地类型号不能互相直接替代；统一历史导出以云端 `cmsgType` 和云端载荷为准。

## 已验证时间与消息内容

- `msgTime` 是 Unix 秒时间戳；按 `Asia/Shanghai` 转换后与客户端截图显示时间一致。
- `msgContent` 是 JSON 数组，每个元素以 `msgUIName` 标识展示组件。
- 已观察 `msgType` 与组件映射：
  - `0`：`msgText` / `msgEmoji`，普通文本和表情组合。
  - `1`：`msgImg`，图片。
  - `3`：`msgVideo`，视频。
  - `4`：`msgFile`，文件。
  - `7`：`msgLongText`，长文本；当前样本的 `searchText` 已包含完整正文。
  - `11`：`msgGroupNotice`，群通知。
  - `50`：`msgRecall`，撤回提示。
  - `61`：`msgQuote` 与文本/表情组合，引用消息。
  - `62`：`msgCall`，通话状态。
  - `64`：`msgCombine`，合并转发。
- 普通文本内容可从 `msgContent[*].content` 按数组顺序还原；`searchText` 提供可读检索文本，并与结构化组件解析结合使用。

以上是本地持久化观察，不是统一导出的类型号。尤其是视频在本地使用 `msgType = 3`，而 MSGNOTICE 与云端详情使用类型 `4`；九字段 `message_type` 和 `text` 必须服从云端 `cmsgType` 及其载荷规则。

2026-09-08 只读全库统计进一步观察到：`msgType = 2` 为 `msgVoice`；`msgQuote` 包含 `fileID`、`fileName`、`filePath`、`fileSize`、`fileToken`、`msgSimple`，并与后续 `msgText` / `msgEmoji` 组件共同组成显示；`msgCombine` 包含相同文件字段及 `msgSimple`、`msgTitle`；`msgRecall` 包含提示 `content` 与撤回者字段。当前本地 `parentID` 未提供已验证的撤回或引用关系，不能替代云端 `dwSrcMsgId`。

## 已验证附件关联与本地文件

- `t_msg_records.msgContent` 的 JSON 组件在 `msgType = 1/3/4/7/64` 等类型中可包含 `fileID`、`fileName`、`filePath`、`fileSize`、`fileToken`；组件名称分别观察到 `msgImg`、`msgVideo`、`msgFile`、`msgLongText` 和 `msgCombine`。
- `t_file_info` 保存 `fileid_`、`msgid_`、`fileType`、`fileName`、`filePath`、`fileSize`、`md5`、`token`、下载时间等字段；当前已验证的消息样本可以用 `(fileID, msgid_)` 关联到对应文件行。
- 当前账号快照中，`filePath` 实际指向账号目录下按月份组织的 `Images/`、`Files/` 和 `Videos/` 文件；代表性图片、视频和文档路径均已存在，文件大小与数据库 `fileSize` 一致。
- `fileType` 不是 MIME 字符串：当前观察到图片为 `1`、视频为 `3`、文档包含 `102/104/107` 等整数；本地取证应保留原始数值并以文件扩展名/魔数判断实际格式，但该值不进入云端九字段类型合同。
- `md5` 在部分文件行中存在；附件导出记录本地文件的相对路径、大小和重新计算的 SHA-256。
- `t_file_msg_infos` 在当前快照为空；附件关联以消息 JSON 的 `fileID` 与 `t_file_info` 为主线。
- 当前证据只证明本地已落盘资产的复制路径；不证明所有云端历史详情都携带二进制附件，也不证明可以通过未观察的接口下载缺失文件。

## 本地使用边界

- 生产云端 Provider 可从一致快照建立当前账号、会话、联系人和群成员映射；这些字段负责请求路由与姓名补全。
- 龙王榜和潜水榜不读取本地消息表或历史导出文件；统计记录、消息类型和时间范围全部来自当前群的云端分页，本地快照只提供会话路由与发送人名称补全。
- 调查脚本可用本地消息 ID、会话 ID、时间和类型定位云端候选，但必须调用 `queryRoamingDetail` 后才能确认正文与类型结构。
- 防撤回不从 `msgRecall.content`、`parentID` 或本地邻近记录恢复正文；实时撤回事件触发后以云端 `dwSrcMsgId` 和详情回查为准。
- 本地文件存在只能证明客户端已经落盘，不能代替云端 `fileToken`、下载接口和附件正文事实。
- 输出字段以 `SKILL.md` 的统一消息合同为准。群内显示名的优先级尚未确认；候选来源是 `t_session_emp.nick_name` 与 `t_emps.name`，必须根据代表性真实行和客户端显示结果确认后再实现。

## 待继续验证

- WAL 帧 checksum 和并发读取的一致快照重试规则。
- 不依赖硬编码目录的当前活动账号识别方式。
- `t_session.type = 6` 的精确业务语义，以及是否属于个人/群历史导出范围。
- 群通知、通话、链接和其他未确认云端类型的对应关系。
- 本地语音附件未通过 `t_file_info.msgid_` 关联；云端语音元数据已经独立确认，不使用本地关联作为回退。
- WAL checkpoint 和 eIM 运行期间全量快照的一致性。

## 相关脚本

- `scripts/database/eim_sqlite_snapshot.py`：重建主库与已提交 WAL 的一致内存快照。
- `scripts/database/export_local_history.ps1` 与 `scripts/database/export_local_history.py`：全量导出本机已有个人和群聊历史。
- `scripts/database/export_local_context.py`：为云端全量导出建立当前会话与联系人上下文。
- `scripts/database/inspect_message_types.py`：只读输出类型、组件 schema、候选 ID 和附件关联证据；真实正文与 ID 只写入 `research-output/`。
