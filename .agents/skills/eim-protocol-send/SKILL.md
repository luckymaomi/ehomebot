---
name: eim-protocol-send
description: 研究、维护并验证已授权 Windows eIM 客户端的原生协议发送。涉及 SENDMSG、command=61、Frida 进程内分派、消息 ID、发送 ACK、CEF 或命名管道发送候选时使用。
---

# eIM 原生协议发送

通过当前登录客户端的真实业务链发送消息，并用精确客户端回执验证结果。

## 当前稳定路径

生产发送器复用 EhomeBot 启动时唯一附加的 `EimSession`，在客户端原线程取得分派器对象并调用原生 `command=61`。已验证路径是：

```text
EimSession 一次附加并加载统一脚本
-> 与 MSGNOTICE/SENDMSG 监听共享上下文
-> 在客户端原线程取得当前分派器对象
-> 调用原生 command=61
-> SENDMSG 构造与序列化
-> IM AES 封装
-> Qt socket
-> WSASend
-> SendMsgAck result:0
```

阅读 [eIM 原生协议发送与候选入口事实](references/eim-protocol-send.md) 后再修改发送器或判断候选通道。CEF `ehomePCSendMsg`、`ehome://` 与本地 IPC 分别记录其已确认的入口职责。

## 发送约束

- 自动发送路径固定采用原生 `command=61` 分派；参数、密钥和协议字段均以运行证据为依据。
- 当前生产发送只闭合 `msgType=0` 文本。图片、语音、视频、撤回、引用和合并转发的云端接收/历史结构已经确认，但不等于对应 SENDMSG 构造、上传、撤回命令或 ACK 已确认；在逐类型取得真实 builder 与 ACK 前不得报告机器人支持发送这些类型。
- 产品发送会话只由当前账号工作区白名单控制，不按姓名硬编码；受控真实测试使用测试脚本自己的固定目标边界，不得把测试对象写成产品权限。
- 当前账号、目标 ID、群会话 ID 和消息 ID 状态在每次运行时动态恢复，不固化真实 ID。
- 只有目标消息 ID 各自取得唯一 `buildSendMsgReq` 和 `SendMsgAck result:0` 才报告成功。
- 真实正文从 Git 忽略的 `research-output/` 读取；结构体、网络帧、凭据和正文不得提交。

## 实现入口

- `src/channels/eim/session.py` 与 `native/listener.js`、`native/runtime.js`：生产常驻收发会话和原线程分派。
- `src/channels/eim/send.py`：授权路由、消息 ID、SENDMSG 参数和客户端日志 ACK 精确核验。
- `src/channels/outbound/native/protocol.py/.js`：独立研究验证工具，不由生产入口调用。
- `scripts/runtime/capture_sendmsg_dispatch.py/.js`：只读关联分派、builder、加密、外层封装和网络发送。
- `scripts/capture/capture_sendmsg_runtime.py/.js`：人工发送时采集 SENDMSG 调用。
- `scripts/ipc/` 与 `scripts/protocol/`：历史候选入口和桥接边界验证。

常驻发送器启动时通过 `history.eim.snapshot` 的只读 SQLite/WAL 快照能力一次性预热账号、路由和桌面消息 ID 映射，运行中只通过 SENDMSG 观察更新桌面 ID 高水位。同账号手机同步事件的 ID 与桌面 SENDMSG 属于不同设备序列，只用于事件去重和 Runtime 因果记录，不写入桌面高水位。RPC 只负责入队，再以 `PostThreadMessageW(WM_NULL)` 唤醒已经捕获的客户端消息泵，最终在该客户端原线程的完整消息泵返回边界调用分派器。只有 ACK 核验结束后才释放请求引用，不固定等待 5 秒。运行时按会话类型和会话 ID 投递一条消息；真实测试目标由专用测试脚本单独限制。

## 人工协作

需要人工消息样本时，先完成脚本自检，再一次性说明运行命令、目标、步骤、样本数量、成功状态和回传范围，并结束本轮等待 owner 操作。

## 富媒体探针事实

使用 `scripts/capture/probe_rich_media_send.py` 采样时，必须在输出
`{"event":"ready",...}` 之后，保持同一登录客户端和固定目标会话，逐条发送样本。
只有出现 `sendmsg_call` 且 `function=ParseJson`、`phase=leave` 的记录，才算采到一条
可解析的发送样本；最终 `parsed_sendmsg_count` 为零时，不能据此推断任何富媒体的
`msgType`、正文 JSON、资源 token 或上传协议。

2026-09-10 的一次采样实际只挂接成功并观察到 Qt5Network 的 `WSASend` 背景流量，
`parsed_sendmsg_count=0`、`message_type_counts={}`、没有 `.bin` 或 `.body` 快照，因而
没有形成新的富媒体协议事实。该次 `WSASend` 的参数布局也未验证；探针只把它作为
传输边界指示，不再输出未经验证的 buffer count。下一次采样必须回传每种样本对应的
`ParseJson` 特征行和最终 `summary`，否则只记录为“未采到样本”。
