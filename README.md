# ehome2api

在 owner 授权的 Windows 本机环境中，只读提取南航 E 家个人聊天与群聊历史，并输出适合 AI 摘要消费的规范化 NDJSON。

## 当前能力

- 只读重建 eIM 加密 SQLite 主库及已提交 WAL，并校验一致性。
- 枚举当前个人/群会话，映射会话名称、发送人和群内昵称。
- 通过只读 SQLite/WAL 一致快照近实时监听个人和群聊新增消息，逐条刷新规范化 NDJSON。
- 被动分析历史接口流量，在内存中恢复当前认证，并仅调用已确认的 `queryMsgSession`、`queryRoamingDetail` 只读接口。
- 以包含式时间游标完整分页，按 `message_id` 去重，批量取得详情并输出九字段 NDJSON。
- 普通文本已可还原；图片、文件和未确认的二进制类型不会被误当作正文。

## 开始使用

前提：Windows、已登录且保持运行的 eIM、Python 3、Python `cryptography` 包，以及安装在默认路径的 mitmproxy。抓包必须位于仓库外；历史导出默认写入根目录中被 Git 忽略的 `research-output/`。

先启动只针对 eIM 消息路由的被动抓包，在客户端打开任意会话触发一次历史查询后按 `Ctrl+C` 停止：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .agents\skills\eim-message-research\scripts\capture_cloud_api.ps1
```

再使用生成的 `.mitm` 文件导出当前本地快照中全部个人和群聊：

```powershell
$capture = "$env:TEMP\eim-cloud-<时间戳>.mitm"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .agents\skills\eim-message-research\scripts\export_cloud_history.ps1 `
  -CapturePath $capture -PageSize 50 -DetailBatchSize 20 -MaxPages 0
```

脚本先打印实际 `EIM_HISTORY_OUTPUT` 路径。NDJSON 每完成一页就写入并刷新，可在运行期间直接查看；完整成功时最后一行状态为 `completed` 且 `all_reached_end` 为 `true`。`.context.json` 和 `.summary.json` 会写在输出文件旁边；`research-output/` 已被 Git 忽略，三者仍不得强制加入 Git。

换账号后必须重新抓包；旧抓包的认证绑定原账号与设备，导出器会在发请求前拒绝不匹配的抓包。

持续监听当前账号启动后新增的个人和群聊消息：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .agents\skills\eim-message-research\scripts\watch_local_messages.ps1
```

脚本先打印 `EIM_LIVE_OUTPUT` 路径，之后每条新消息都会立即追加并刷新到该 NDJSON。按 `Ctrl+C` 停止。此能力来自本地只读 WAL 轮询，不依赖云端抓包，也不发送消息。

## 验证

当前最短静态验证：

```powershell
$pythonFiles = Get-ChildItem .agents\skills\eim-message-research\scripts -Filter *.py -File | ForEach-Object FullName
python -m py_compile @pythonFiles
$env:PYTHONUTF8 = '1'
python C:\Users\Administrator\.codex\skills\.system\skill-creator\scripts\quick_validate.py .agents\skills\eim-message-research
git diff --check
```

真实完整性仍需在 eIM 登录期间运行上述只读导出，并审计外部 `.summary.json`；静态检查不能替代真实个人/群聊结果。

## 授权

本项目默认采用 MIT License，详见 `LICENSE`。贡献要求见 `CONTRIBUTING.md`，安全问题见 `SECURITY.md`。
