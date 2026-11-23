# eIM 原生协议发送脚本目录

本目录保存 SENDMSG、原生分派、协议候选入口和运行时证据脚本。所有脚本从仓库根目录启动；真实账号数据、消息正文、抓包、密钥和二进制快照写入 Git 忽略的 `research-output/`。

当前稳定发送入口是仓库 `src/channels/outbound/native/protocol.py/.js`。它在客户端原线程取得分派器对象，调用 `command=61`，并按精确消息 ID 验证 `buildSendMsgReq` 与 `SendMsgAck result:0`。账号、路由和消息 ID 映射使用正式的客户端检测与历史快照接口。

## 目录

| 目录 | 用途 | 代表脚本 |
| --- | --- | --- |
| `capture/` | 人工发送样本的 SENDMSG / 富媒体只读采集 | `capture_sendmsg_runtime.py/.js`、`capture_image_send.py/.js`、`locate_upload_entry.py/.js` |
| `ipc/` | CEF、本地 IPC 和外部协议入口探测 | `probe_cef_external.py`、`probe_named_pipes.ps1`、`replay_protocol_pipe.ps1` |
| `protocol/` | EhomePC 协议构造和历史路径复核 | `probe_forward_protocol.py`、`probe_pipe_ui_send.py` |
| `runtime/` | Frida 调用链、网络封装和崩溃证据 | `capture_sendmsg_dispatch.py/.js`、`inspect_runtime_code.py/.js`、`capture_im_crypto_state.py/.js`、`analyze_sendmsg_frames.py`、`analyze_eim_crash.py` |
| `ghidra/` | 静态引用和地址分析 | `GhidraFindReferences.java`、`GhidraDumpMatches.java`、`ghidra_dump_matches.py` |

## 富媒体与长文本研究

- 已确认事实见 `../references/eim-protocol-send.md`
- 进行中取证见 `../references/调研历史.md`
- 图片观测：`capture_image_send.py`（人工发图，采 SENDMSG/上传 HTTP）
- 上传入口定位（维护性路线，不深钩网络）：

```text
python -X utf8 .agents/skills/eim-protocol-send/scripts/capture/locate_upload_entry.py --mode locate
python -X utf8 .agents/skills/eim-protocol-send/scripts/capture/locate_upload_entry.py --mode watch-callers --duration 120
```

  只读；长文本 / 旧上传深钩已废弃，不要恢复旧脚本。

`protocol/probe_pipe_ui_send.py` 保存 EhomePC 会话唤起加 UIA 的历史复现方法。自动发送入口固定为 `src/channels/outbound/native/protocol.py/.js` 的原生 `command=61` 分派。
