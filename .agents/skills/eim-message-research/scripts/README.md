# eIM 研究脚本目录

脚本按职责分目录，所有采集和探测脚本都应从仓库根目录启动。真实账号数据、消息正文、抓包和二进制快照只写入被 Git 忽略的 `research-output/`。

`runtime/capture_sendmsg_dispatch.py` 经 owner 授权可采集 SENDMSG 结构体、参数浅快照和 `WSASend` 原始负载；`runtime/capture_im_crypto_state.py` 只读保存当前进程的 IM AES 会话状态，`runtime/analyze_sendmsg_frames.py` 用它验证已采集的明密文对应关系。终端只输出捕获文件路径和数量，原始字节不进入 Git。

## 目录

| 目录 | 用途 | 代表脚本 |
| --- | --- | --- |
| `capture/` | 人工操作配合的采集脚本 | `capture_sendmsg_runtime.py`、`capture_cloud_auth.py` |
| `database/` | 本地 SQLite/WAL 快照和历史导出 | `eim_sqlite_snapshot.py`、`export_local_history.py` |
| `cloud/` | 云端漫游协议与历史导出 | `eim_cloud_protocol.py`、`export_cloud_history.py` |
| `ipc/` | 命名管道、CEF 桥接和外部协议探测 | `probe_named_pipes.ps1`、`probe_cef_external.py` |
| `protocol/` | EhomePC 协议构造与历史验证 | `probe_forward_protocol.py`、`probe_pipe_ui_send.py` |
| `runtime/` | Frida、运行时模块和网络边界探测 | `eim_runtime.py`、`probe_frida_send_calls.py`、`inspect_sendmsg_callsite.py`、`inspect_runtime_code.py`（按模块偏移只读反汇编）、`capture_sendmsg_dispatch.py`（SENDMSG 导出/候选入口/IPC/网络关联）、`send_authorized_message.py/.js`（授权目标非 UIA 发送与精确 ACK 验收）、`analyze_eim_crash.py`（只读解析 minidump/栈/异常模块）、`capture_im_crypto_state.py` 与 `analyze_sendmsg_frames.py`（IM AES 明密文验证） |
| `ghidra/` | Ghidra headless 分析脚本 | `GhidraDumpMatches.java`、`ghidra_dump_matches.py` |

`protocol/probe_pipe_ui_send.py` 保留为既有路径的历史复现材料；当前发送协议调研不使用 UIA 自动化。
