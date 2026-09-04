# eIM 实时入站事件事实

## 目标与范围

监听当前账号收到的所有个人和群聊新消息，范围覆盖全部联系人和群会话。当前 owner 可以提供个人入站样本，因此个人消息是本轮最低验收范围；群聊在具备真实样本后补充验证。

实时监听来源固定为客户端正在处理的进程内事件流。SQLite/WAL 与云端历史用于事后字段对账。验证期间可在 Git 忽略的 `research-output/` 中保留正文和真实字段；可提交文档记录协议布局、脱敏证据和结论。

## 历史实现复核

历史提交 `17b6147` 曾实现 Npcap 被动消费 eIM TCP 长连接、按 TCP 序号重组、从登录抓包恢复会话 AES 密钥并实时解密 NDJSON。短测成功解出自然控制帧，确认网络传输层具备被动实时消费能力；个人或群聊真实 `MSGNOTICE` 样本仍待确认。该工具随后在 `8c3accb` 中删除。

同一时期的 `watch_local_messages.py` 是 SQLite/WAL 变更检测器，可发现个人和群聊新增记录，现作为历史字段映射与结果对账材料。

## 当前候选

### MSGNOTICE 原生事件

历史客户端日志稳定记录每条入站消息依次经过：

```text
eIMRecvWorker::parseMsgNotice
eIMDBTaskBase::MsgNoticeToDB
eIMSendWorker::buildMsgNoticeAckReq
```

当前 `eIMCommon.dll` 动态导出包括：

```text
MSGNOTICE::Assignment(QByteArray const&)
MSGNOTICE::ntoh()
MSGNOTICE::len()
MSGNOTICE::GetHeadAddr()
```

`MSGNOTICE::len()` 返回 `0x758`。`ntoh()` 是完整稳定导出，已完成只读挂载自检。当前优先在 `ntoh()` 返回后读取结构体，并通过真实 `parseMsgNotice` 日志校准消息 ID、发送人、会话类型、会话 ID、消息类型、正文长度和正文。

### CEF getNoticeFromIm

缓存页面通过 `window.ehomePCBridge.registerJsFunc` 注册 `getNoticeFromIm`，载荷类型 `msgNotice` 进入页面消息处理。当前 eIM/CefViewWing 的 remote debugging 端口处于关闭状态，`getNoticeFromIm` 由现有内嵌页面接收。该路径适合在获得稳定页面执行上下文后作为订阅入口。

### 命名管道与传输探针

`com.csair.ehome.protocal` 承载原始 UTF-8 `ehome:///...` 外部协议。其余已见管道分别服务小鱼、截图和文字拾取子系统，当前观测帧为长度前缀 JSON 心跳。

通用 Winsock/WebSocket 元数据探针在已有人工入站样本期间产生挂接记录；实际 IM 网络写入由 Qt socket 完成。`scripts/runtime/probe_transport_metadata.py` 保留用于传输边界复核。

## 待验证结构

在真实样本对齐前，`MSGNOTICE` 偏移作为候选：

```text
0x00..0x4e  标量、会话和消息元数据候选
0x45        正文有效长度候选
0x4f        正文缓冲区候选，最大约 0x708 字节
0x757       末尾辅助字节
```

采集器动态发现当前唯一 `eIM.exe`、模块和导出，按模块偏移处理 ASLR。异常字段输出诊断事件并跳过，所有读取保持在 `0x758` 结构边界内。
