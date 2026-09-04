---
name: eim-protocol-send
description: 研究、维护并验证已授权 Windows eIM 客户端的原生协议发送。涉及 SENDMSG、command=61、Frida 进程内分派、消息 ID、发送 ACK、CEF 或命名管道发送候选时使用。
---

# eIM 原生协议发送

通过当前登录客户端的真实业务链发送消息，并用精确客户端回执验证结果。

## 当前稳定路径

当前发送器通过 Frida 附加 `eIM.exe`，在客户端原线程取得分派器对象并调用原生 `command=61`。已验证路径是：

```text
Frida 附加 eIM.exe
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
- 真实发送仅限 owner 明确授权的目标；当前验证白名单仍为私聊“陈明旺”、私聊“刘玉琨”和群聊“杂多”。
- 当前账号、目标 ID、群会话 ID 和消息 ID 状态在每次运行时动态恢复，不固化真实 ID。
- 只有目标消息 ID 各自取得唯一 `buildSendMsgReq` 和 `SendMsgAck result:0` 才报告成功。
- 真实正文从 Git 忽略的 `research-output/` 读取；结构体、网络帧、凭据和正文不得提交。

## 实现入口

- `scripts/runtime/send_authorized_message.py/.js`：当前稳定发送器。
- `scripts/runtime/capture_sendmsg_dispatch.py/.js`：只读关联分派、builder、加密、外层封装和网络发送。
- `scripts/capture/capture_sendmsg_runtime.py/.js`：人工发送时采集 SENDMSG 调用。
- `scripts/ipc/` 与 `scripts/protocol/`：历史候选入口和桥接边界验证。

发送器依赖 `eim-history-export` 的只读 SQLite/WAL 快照能力完成账号、路由和消息 ID 映射，消息投递由原生分派器完成。
使用 `--target 刘玉琨` 可将一次人工验证限定为该授权私聊；不指定时保留三目标完整验证。

## 人工协作

需要人工消息样本时，先完成脚本自检，再一次性说明运行命令、目标、步骤、样本数量、成功状态和回传范围，并结束本轮等待 owner 操作。
