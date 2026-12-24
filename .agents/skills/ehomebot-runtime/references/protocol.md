# EhomeBot 协议层事实

本 reference 只描述 E 家客户端、进程内协议事件和原生发送边界。修改 Prompt、Agent、投递队列或业务策略时不要读取本文件；只有任务确实触及协议适配或生命周期边界时才加载。

## 责任边界

`channels` 是 E 家协议事实的唯一 owner。它负责客户端检测、账号快照、Frida 会话、MSGNOTICE/SENDMSG 字段映射、客户端原线程分派和发送 ACK 关联。`core`、`policy`、`ai` 和 `delivery` 只消费稳定的消息、发送请求和结果合同，不读取 Frida、结构体偏移、数据库路径或模型供应商字段。

生产只创建一个 `channels.eim.session.EimSession`。它一次 attach/load 统一脚本，承载 MSGNOTICE、SENDMSG 观察和客户端原线程 `command=61` 分派；入站源和出站发送器共享该会话，不创建协议子进程，也不各自卸载客户端上下文。

## 入站事件

实时来源是客户端进程内的 `MSGNOTICE` 业务事件。远端个人和群聊 `sessionType=0/1` 映射为 `inbound + remote`。同账号手机同步的 `sessionType=3/4` 不是天然入站，必须同时核验 `senderID`、`receiverID` 和 `senderRoleID` 为当前账号，再分别规范化为个人或群聊的 `outbound + operator`；手机同步消息 ID 只用于去重和因果记录，不推进桌面 SENDMSG 高水位。

协议监听器只发布协议事件。`channels.inbound.eim.message_from_msgnotice` 负责转换为稳定 `MessageEvent`，并由 Runtime 决定白名单、@ 规则和是否进入 AI。SQLite/WAL 和云端历史只用于快照、补全和事后对账，不能替代实时事件合同。

## 原生发送

生产自动发送路径固定为：

```text
DeliveryQueue
-> EimSession 入队
-> 客户端原线程消息泵
-> command=61
-> SENDMSG 构造与序列化
-> IM AES / Qt socket / WSASend
-> 唯一 SendMsgAck result:0
```

RPC 只负责把请求交给已捕获的客户端线程；通过 `PostThreadMessageW(WM_NULL)` 唤醒消息泵后，必须在客户端原线程的完整消息泵返回边界调用分派器。只有同一目标消息 ID 同时取得唯一 `buildSendMsgReq` 和 `SendMsgAck result:0`，才报告发送成功。

账号、目标会话和桌面消息 ID 状态在启动时动态恢复；恢复序列和角色仅使用当前账号 `msgSendType=0` 的桌面记录，该账号全部已知 ID 用于防撞检查，手机同步记录不参与序列投票。运行中只由真实桌面 SENDMSG 事件推进高水位。客户端版本、偏移、ABI、协议字段和研究脚本均属于渠道或 Skill 事实，不得泄漏到 Runtime。

成功 ACK 不保证本机聊天窗口显示或本地消息行已插入。已确认有手机能收到回复而电脑端缺少本地记录的情况，不能据此自动重发已取得唯一成功 ACK 的消息。

## 生命周期与验证

启动先检测唯一 `eIM.exe`、版本、登录账号和 `EimSession` ready 状态，协议与原线程分派全部 ready 后才向上层报告可用。退出先停止新任务并等待在途工作，再关闭唯一会话；不得主动创建第二套发送 Runtime。

协议修改必须以当前客户端真实证据为依据。优先做只读采集和字段对账，再做受控发送；真实凭据、消息正文、结构体快照和网络材料只能留在 Git 忽略目录或仓库外。当前正式验收版本为 `eIMSetupWindows_8.16.020` 和 `eIMSetupWindows_8.17.010`。版本分派事实由 `channels/eim/adapters.py` 持有，按版本与 EXE SHA-256 选择独立适配器，Frida 细节仍限定在 `channels`。离线测试不能替代真实 ACK 和客户端稳定性验证。
