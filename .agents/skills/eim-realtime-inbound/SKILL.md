---
name: eim-realtime-inbound
description: 调研、实现并验证已授权 Windows eIM 客户端的实时入站消息监听。涉及 MSGNOTICE、parseMsgNotice、getNoticeFromIm、进程内事件流、个人或群聊实时接收时使用。
---

# eIM 实时入站监听

从当前 eIM 进程正在处理的实时事件流捕获新消息，结构化为后续 AI 决策可消费的数据。底层监听覆盖所有个人和群聊；是否进入机器人回复链路由产品白名单和群聊规则决定。

## 事件合同

- 实时触发源固定为客户端进程内事件流；需要可靠正文、附件标识或防撤回时，以会话和消息 ID 回查云端 `queryMsgSession` / `queryRoamingDetail`。SQLite/WAL 只用于路由和事后对账。
- 优先使用只读、低侵入的事件订阅；Frida 监听只挂接完整稳定函数入口并保持参数、内存、返回值和客户端控制流原样。
- 本地验证允许显示和保存正文；正文、真实 ID、凭据和二进制样本写入 `research-output/` 或仓库外路径。
- 对外稳定模式至少输出时间、会话类型、会话 ID、发送人 ID、消息 ID、消息类型和正文；可同时提供正文哈希。
- 按稳定 `message_id` 去重；字段未由真实样本确认前必须标为候选，不能写成协议事实。
- 机器人运行时通过 `channels.inbound.eim.message_from_msgnotice` 将监听器的 `message_notice` JSON 转换为显式方向和来源的 `MessageEvent`；监听器只发布协议事件，不把 MSGNOTICE 等同于业务入站。
- 生产监听由 `channels.eim.session.EimSession` 持有，与 SENDMSG 观察和 `command=61` 发送共享同一份长期 Frida 脚本；入站源不创建或卸载进程。
- 远端个人/群聊 `sessionType=0/1` 映射为 `inbound + remote`；同账号手机私聊/群聊同步 `sessionType=3/4` 必须核验当前账号身份后映射为 `outbound + operator`。手机同步 ID 只用于事件去重和 Runtime 因果记录，不推进桌面 SENDMSG 高水位。
- `message_type = 50` 是防撤回实时触发条件。Runtime 必须先通过当前账号 `allowlist.toml`，再按事件会话回查云端；对方 `remote` 和本人桌面手动发送或跨设备同步的 `operator` 均触发，`automation` 回声不触发。实时撤回事件 ID 与云端撤回记录 ID 的等值关系尚待真机样本确认，产品因此同时保留撤回者与 120 秒时间邻近约束，不能仅取最新一条撤回。

## 候选优先级

开始实现或继续研究前阅读 [eIM 实时入站事件事实](references/eim-realtime-inbound.md)。当前优先级是：

1. `eIMCommon.dll!MSGNOTICE::ntoh` 或其上层 `parseMsgNotice` 进程内业务事件。
2. CEF 页面内部注册的 `getNoticeFromIm`，仅在能取得稳定外部订阅上下文时采用。
3. 命名管道已确认承载外部协议或子系统心跳；通用 Winsock/WebSocket 探针用于传输层元数据复核。

`scripts/runtime/probe_transport_metadata.py` 和配套 JavaScript 是历史失败探针，只用于复核“通用传输挂点未覆盖实际链路”，不得当作完成的监听器。

## 验收

- 不读取数据库即可实时捕获客户端收到的新消息。
- 使用同一监听器分别以个人和群聊消息真实验证，不配置发送人或群会话白名单。
- 事件字段与同时间的 `parseMsgNotice` / `buildMsgNoticeAckReq` 日志对齐。
- 同一消息只输出一次，监听停止后客户端仍在线并响应。

正式生产适配器位于 `src/channels/eim/session.py`、`stream.py` 和 `native/listener.js`、`runtime.js`；`native/listener.py` 是独立监听研究工具。研究探针保留在本 Skill 的 `scripts/`。

手机端跨设备同步样本使用 `scripts/runtime/capture_mobile_sync.py` 采集私聊，使用 `scripts/runtime/capture_mobile_group_sync.py --group-name <群名>` 采集指定群聊。两类文字、图片、语音、视频样本已经分别完成 4/4 捕获和数据库对账：私聊原始 `sessionType=3`，会话取 `receiverRoleID`；群聊原始 `sessionType=4`，会话取固定 `sessionID`。群聊脚本动态唯一解析当前账号会话；可回传的 `summary.json` 只保存字段相等关系和哈希，完整正文与结构快照留在 `research-output/`。

云端群榜与防撤回真机验收使用 `scripts/runtime/verify_cloud_history_features.py`。先通过 `main.py` 在同一白名单群完成龙王统计、潜水统计，并从电脑端或同账号手机发送一条文本后由本人撤回，再由脚本读取 `.ehomebot/logs` 的事实事件；防撤回只有第一条原文提示和第二条独立情话都取得发送成功事件才算完成。脚本本体随 Skill 提交，包含真实正文和 ID 的 `verification-private.json` 只写入 `research-output/`。

## 人工协作

需要 owner 配合时，必须先准备并自检可运行脚本，然后给出唯一命令、登录时机、发送方动作、样本数量、可见成功状态和回传范围。发出说明后结束本轮，不在后台继续等待或追加回复。
