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

## 富媒体发送采样

`capture/probe_rich_media_send.py` / `.js` 是只读探针，用于人工发送样本时提取
SENDMSG 的消息类型、正文长度、正文 SHA-256、JSON 键名、资源字段名、扩展名/URL
特征，并同时记录 `send`/`WSASend` 是否被触发。它不会自动发送消息，也不会修改
客户端参数或控制流。完整 SENDMSG 结构和正文快照只写入 `research-output/`。

从仓库根目录运行：

```powershell
python -X utf8 .agents/skills/eim-protocol-send/scripts/capture/probe_rich_media_send.py --duration 300
```

看到终端输出 `{"event":"ready",...}` 后，在同一个已登录 eIM 客户端和固定目标
会话内按顺序发送：普通文本、图片、文件、语音、视频、引用消息、合并转发；最后可
发送一条文本并撤回，以确认撤回是否走同一条发送链。按客户端实际可用能力补充名片、
位置等类型。结束时按 `Ctrl+C`，脚本会写出一个 JSON 清单以及对应的 `.bin` 和
`.body` 私有快照。回传终端中的 `ready`、每种样本的 `message_type`/特征行、最后的
`summary` 行和 JSON 清单路径即可，不要提交快照、正文、Cookie 或凭据。

如果最终 `parsed_sendmsg_count=0` 或 `message_type_counts={}`，表示采样窗口内没有
捕获到人工发送，不代表客户端不支持富媒体；需要重新运行并确认每条样本都产生
`ParseJson` 的 `phase=leave` 记录。`WSASend` 背景事件只能证明传输边界活动，不能替代
SENDMSG 样本，也不能用于推断 `msgType` 或资源上传字段。

`protocol/probe_pipe_ui_send.py` 保存 EhomePC 会话唤起加 UIA 的历史复现方法。自动发送入口固定为 `src/channels/outbound/native/protocol.py/.js` 的原生 `command=61` 分派。
