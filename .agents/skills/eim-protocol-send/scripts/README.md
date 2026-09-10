# eIM 原生协议发送脚本目录

本目录保存 SENDMSG、原生分派、协议候选入口和运行时证据脚本。所有脚本从仓库根目录启动；真实账号数据、消息正文、抓包、密钥和二进制快照写入 Git 忽略的 `research-output/`。

当前稳定发送入口是仓库 `src/channels/outbound/native/protocol.py/.js`。它在客户端原线程取得分派器对象，调用 `command=61`，并按精确消息 ID 验证 `buildSendMsgReq` 与 `SendMsgAck result:0`。账号、路由和消息 ID 映射使用正式的客户端检测与历史快照接口。

## 目录

| 目录 | 用途 | 代表脚本 |
| --- | --- | --- |
| `capture/` | 人工发送样本的 SENDMSG 调用采集 | `capture_sendmsg_runtime.py/.js` |
| `ipc/` | CEF、本地 IPC 和外部协议入口探测 | `probe_cef_external.py`、`probe_named_pipes.ps1`、`replay_protocol_pipe.ps1` |
| `protocol/` | EhomePC 协议构造和历史路径复核 | `probe_forward_protocol.py`、`probe_pipe_ui_send.py` |
| `runtime/` | Frida 调用链、网络封装和崩溃证据 | `capture_sendmsg_dispatch.py/.js`、`inspect_runtime_code.py/.js`、`capture_im_crypto_state.py/.js`、`analyze_sendmsg_frames.py`、`analyze_eim_crash.py` |
| `ghidra/` | 静态引用和地址分析 | `GhidraFindReferences.java`、`GhidraDumpMatches.java`、`ghidra_dump_matches.py` |

## 暂停的富媒体与长文本研究

语音、图片、文件和 E 家“发送原文/发送 PDF”长文本方案目前暂停。现有取证只闭合普通
文本的原生 `command=61`；长文本上传/合并入口不稳定，相关探针曾导致客户端退出，且
没有形成发送侧 builder、上传协议和唯一成功 ACK 的完整证据。因此相关探针已经删除，
不要运行或恢复旧脚本。超出普通文本容量时继续由投递层按当前分段策略发送。

未来若重新研究，必须在证据闸门下创建新的最小只读探针，并在真实样本同时取得结构、
builder、`command=61`、加密、网络和目标消息 ID 对应的唯一 `SendMsgAck result:0` 后，
才能考虑产品实现。

`protocol/probe_pipe_ui_send.py` 保存 EhomePC 会话唤起加 UIA 的历史复现方法。自动发送入口固定为 `src/channels/outbound/native/protocol.py/.js` 的原生 `command=61` 分派。
