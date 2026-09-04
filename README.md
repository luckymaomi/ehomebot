<div align="center">

# E家消息协议

按人、按群、按日期拉取最多 180 天云端消息，输出结构化记录，便于接入内容总结、聊天分析与任务汇总。

[项目主页](https://luckymaomi.github.io/ehome2api/) · [GitHub](https://github.com/luckymaomi/ehome2api)

<p>
  <img alt="Windows" src="https://img.shields.io/badge/Platform-Windows-0078D4?logo=windows11&logoColor=white">
  <img alt="eIM 8.16.020" src="https://img.shields.io/badge/eIM-8.16.020-FF6B57">
  <a href="https://www.python.org/"><img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white"></a>
  <img alt="Command line" src="https://img.shields.io/badge/Interface-CLI-0f766e">
  <a href="https://openpyxl.readthedocs.io/"><img alt="openpyxl 3.1" src="https://img.shields.io/badge/openpyxl-3.1-1F6B3A"></a>
  <img alt="NDJSON output" src="https://img.shields.io/badge/Output-NDJSON-6B7280">
  <a href="./LICENSE"><img alt="MIT License" src="https://img.shields.io/github/license/luckymaomi/ehome2api?color=0f766e"></a>
</p>

当前支持的 E 家客户端版本：`eIMSetupWindows_8.16.020`
</div>

## 开始使用

需要 Windows、南航 E 家客户端和 `mitmdump.exe`。客户端可以在向导启动后再打开或登录；程序会等待首次有效历史请求。在项目目录中运行：

```powershell
python -m pip install -r requirements.txt
python -X utf8 start.py
```

1. 保持 E 家登录，在任意聊天中向上加载一次历史，完成健康检查；也可以先启动向导，再打开或重新登录 E 家。
2. 程序自动读取单聊和群聊，生成一份“会话目录 Excel”。
3. 在会话目录中填写需要导出的日期范围，然后将该 Excel 输入向导。
4. 选择一个新文件夹，等待导出完成。一次运行只需首次健康检查；导出过程中若返回 401 会立即停止。

Excel 中的会话 ID、名称和类别都已自动填好。日期使用 `YYYY-MM-DD`，结束日期包含当天；开始和结束日期都留空表示导出该会话的全部可用历史，单端留空表示不限制该端。云端实际范围受 E 家服务提供的历史上限约束。工作表可以改名，保留五个表头即可导入。

### Agent/批量调用

除交互向导外，也可以使用 JSON 计划批量导出：

```powershell
python start.py export --plan .\plan.json --output .\out --events ndjson --non-interactive
```

计划格式：

```json
{
  "schema_version": "1.0",
  "sessions": [
    {"conversation_type": "personal", "conversation_id": "0012", "start_date": "2026-01-01", "end_date": "2026-01-31"},
    {"conversation_type": "group", "conversation_id": "g-01"}
  ]
}
```

JSON 计划中 `start_date`、`end_date` 可以省略或填空；两者都空表示该会话的全部可用历史。

`--dry-run` 只校验计划和会话匹配；`--auth refresh` 显式要求重新捕获认证。`--events ndjson` 输出带 `schema_version`、`event`、`stage`、`status`、`run_id` 和时间戳的机器事件，便于 Agent 逐行处理。

历史目录还可以被查询命令处理：

```powershell
python start.py sessions list --input .\out
python start.py messages search --input .\out --text 关键词 --offset 0 --limit 100 --format ndjson
python start.py stats --input .\out
python start.py derive --input .\out --output .\out --rules .\rules.json
```

非文本消息不下载附件，保留 `message_type`，并在派生结果中标记 `message_kind`、`payload_status` 和 `source`。`derive` 会生成带会话、时间范围、`message_ids`、`message_count`、消息类型、规则标签和文本的 AI 输入文件。查询 JSON 结果包含 `items` 与 `page`（`offset`、`limit`、`returned`、`has_more`）；`--format ndjson` 每行输出一条记录。参数和运行错误统一从 stderr 返回 `code`、`message`、`retryable`、`stage` 和 `details`。

规则文件示例：

```json
{"schema_version":"1.0","rules":[{"contains":["关键词"],"start":"2026-01-01T00:00:00+08:00","end":"2026-02-01T00:00:00+08:00","tags":["重点"]}]}
```

## 实时入站监听

以下命令附加当前唯一的 `eIM.exe`，通过 `eIMCommon.dll!MSGNOTICE::ntoh` 同时监听所有个人和群聊，不配置联系人或群白名单：

```powershell
python -X utf8 .agents/skills/eim-realtime-inbound/scripts/runtime/listen_msgnotice.py
```

事件实时输出到终端，并同步保存到被 Git 忽略的 `research-output/realtime-msgnotice-*.ndjson`；按 `Ctrl+C` 停止。个人和群聊文本消息均已通过真实样本验证。

[下载通用导入模板](./downloads/conversation-import-template.xlsx)

## API 文档

项目主页右上角提供“导出API文档”。下载内容由 [历史消息导出](./.agents/skills/eim-history-export/SKILL.md)、[原生协议发送](./.agents/skills/eim-protocol-send/SKILL.md) 和 [实时入站监听](./.agents/skills/eim-realtime-inbound/SKILL.md) 三个 Skill 及其 references 自动合并生成；站点元数据来自 [protocol-metadata.toml](./scripts/templates/protocol-metadata.toml)。修改来源后运行：

```powershell
python -m pip install -r requirements-docs.txt
python -X utf8 scripts/sync_protocol_docs.py
python -X utf8 scripts/sync_protocol_docs.py --check
```

## 导出结果

```text
历史消息导出-20260831-120000/
├─ summary.json
├─ 个人/
│  └─ 会话名称__会话ID.ndjson
└─ 群聊/
   └─ 会话名称__会话ID.ndjson
```

## 开源协议与贡献

本项目遵循 [MIT License](./LICENSE) 开源协议。

欢迎提交 Issue 或 Pull Request 改进工具、修复问题、补充文档。贡献前请先阅读 [贡献指南](./CONTRIBUTING.md)。

## 目前

面向已授权的 Windows 南航 E 家环境，当前支持 `eIMSetupWindows_8.16.020`，提供个人聊天和群聊云端最多 180 天历史导出，以及面向“陈明旺”（个人）、“杂多”（群聊）和“刘玉琨”（个人）的原生协议发送验证。实时入站监听覆盖所有个人和群聊，不设白名单；个人和群聊文本消息均已通过 MSGNOTICE 业务事件真实验证。
