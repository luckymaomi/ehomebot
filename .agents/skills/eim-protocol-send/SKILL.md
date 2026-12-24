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

- 已确认事实：[eIM 原生协议发送与候选入口事实](references/eim-protocol-send.md)
- 进行中取证：[调研历史](references/调研历史.md)

CEF `ehomePCSendMsg`、`ehome://` 与本地 IPC 分别记录其已确认的入口职责。

## 发送约束

- 自动发送路径固定采用原生 `command=61` 分派；参数、密钥和协议字段均以运行证据为依据。
- 当前生产发送只闭合 `msgType=0` 文本。桌面 UI 手动发图已确认走 SENDMSG `msgType=1` 且附件头与接收侧一致并可取得唯一成功 ACK，但上传 HTTP 合同与机器人自动发图尚未闭合；不得报告机器人已支持发图。
- 产品发送会话只由当前账号工作区白名单控制，不按姓名硬编码；受控真实测试使用测试脚本自己的固定目标边界，不得把测试对象写成产品权限。
- 当前账号、目标 ID、群会话 ID 和消息 ID 状态在每次运行时动态恢复，不固化真实 ID。
- 只有目标消息 ID 各自取得唯一 `buildSendMsgReq` 和 `SendMsgAck result:0` 才报告成功。
- 真实正文从 Git 忽略的 `research-output/` 读取；结构体、网络帧、凭据和正文不得提交。

## 实现入口

- `src/channels/eim/session.py` 与 `native/listener.js`、`native/runtime.js`：生产常驻收发会话和原线程分派。
- `scripts/runtime/verify_production_adapter.py`：按固定私聊和群聊测试会话验证当前生产适配器与唯一 ACK。
- `scripts/runtime/verify_send_compatibility.py`：按本机版本证据转到对应取证验证器；8.17.010 仅使用固定验证文本。
- `src/channels/eim/send.py`：授权路由、消息 ID、SENDMSG 参数和客户端日志 ACK 精确核验。
- `src/channels/outbound/native/protocol.py/.js`：独立研究验证工具，不由生产入口调用。
- `scripts/runtime/capture_sendmsg_dispatch.py/.js`：只读关联分派、builder、加密、外层封装和网络发送。
- `scripts/capture/capture_sendmsg_runtime.py/.js`：人工发送时采集 SENDMSG 调用。
- `scripts/capture/capture_image_send.py/.js`：图片/富媒体人工发送综合只读探针；过程写入调研历史。
- `scripts/ipc/` 与 `scripts/protocol/`：历史候选入口和桥接边界验证。

常驻发送器启动时通过 `history.eim.snapshot` 的只读 SQLite/WAL 快照能力一次性预热账号、路由和桌面消息 ID 映射，运行中只通过 SENDMSG 观察更新桌面 ID 高水位。同账号手机同步事件的 ID 与桌面 SENDMSG 属于不同设备序列，只用于事件去重和 Runtime 因果记录，不写入桌面高水位。RPC 只负责入队，再以 `PostThreadMessageW(WM_NULL)` 唤醒已经捕获的客户端消息泵，最终在该客户端原线程的完整消息泵返回边界调用分派器。只有 ACK 核验结束后才释放请求引用，不固定等待 5 秒。运行时按会话类型和会话 ID 投递一条消息；真实测试目标由专用测试脚本单独限制。

## 人工协作

需要人工消息样本时，先完成脚本自检，再执行人工协作硬暂停：不得启动需要 owner 同步操作的计时或常驻采集进程，也不得假设 owner 会盯着终端。必须先结束本轮工具调用，再一次性说明运行命令、目标会话、确切发送内容或操作顺序、样本数量、客户端可见成功状态和回传范围，并结束本轮等待 owner 操作。收到回传后才能恢复解析和验证；若误启动，立即停止并报告。

## 证据闸门

本 Skill 的调查必须分两个阶段。第一阶段只允许在本 Skill 的 `scripts/` 内创建或修复探针，并运行 `--help`、编译等自检；探针自检通过不代表协议已确认。第二阶段由 owner 在已登录客户端中按步骤产生真实样本并回传摘要。

文档分流：

- 进行中的轮次、中间观察、阻塞项、下一轮计划：更新 `references/调研历史.md`
- 只有样本满足该能力所需的结构/调用链/唯一成功 ACK（及上传等前置合同）且 owner 明确确认后，才把稳定结论写入 `references/eim-protocol-send.md`，并同步生产代码、测试、`README.md`、`spec.md`、配置或生成物
- 未闭合时不得把猜测性能力写进事实文档或产品说明，不得提交或推送；只在调研历史记录阻塞项

研究采集默认保留完整证据：owner 授权的本机探针应打印并保存其能读取的完整正文、发送者、会话标识、消息 ID、事件 JSON、结构字段、媒体元数据、日志关联和原始载荷，不得为了脱敏而删除调研必要信息。完整证据只能写入 Git 忽略的 `research-output/` 或当前终端，绝不写入跟踪文件、产品文档或提交；对外回复只给结论和本地证据路径。无法读取的字段要明确标记缺失，不能以脱敏摘要替代。

## 失败历史

2026-09-10 已放弃 E 家“发送原文/发送 PDF”长文本链路作为生产方案。细节见调研历史；不得恢复本次删除的失败脚本。超出普通文本容量时继续由投递层按当前分段策略发送。

富媒体发送研究已于 2026-11-20 重新启动，过程见调研历史。当前事实文档只确认 UI 手动发图的 SENDMSG/`msgType=1`/ACK 形态；不要据此报告机器人已支持发图。
