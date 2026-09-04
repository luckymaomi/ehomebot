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

需要 Windows、南航 E 家客户端和 `mitmdump.exe`。EhomeBot 在项目目录中运行：

```powershell
python -m pip install -r requirements.txt
python -X utf8 main.py
```

1. 复制 `config/ehomebot.example.json` 为本机配置，设置模型和策略。
2. 保持 E 家登录，在授权组合根接入实时入站和原生发送适配器。
3. 使用 `/总结 3天` 或历史子功能查询指定会话的消息。

Excel 中的会话 ID、名称和类别都已自动填好。日期使用 `YYYY-MM-DD`，结束日期包含当天；开始和结束日期都留空表示导出该会话的全部可用历史，单端留空表示不限制该端。云端实际范围受 E 家服务提供的历史上限约束。工作表可以改名，保留五个表头即可导入。

### EhomeBot Runtime

项目同时提供轻量的 EhomeBot 消息运行时。它把 MSGNOTICE 入站、会话上下文、短期 Memory、策略/关键词、Provider/Model、Agent Loop、Skill 索引、历史工具和 SQLite 投递队列组合成一条可恢复链路；协议细节仍留在 E家适配器中。

代码按变化原因直接分布在 `src/` 下：`app` 负责唯一入口和生命周期，`core` 负责消息合同与 Runtime，`channels/inbound`、`channels/outbound` 负责 E 家收发，`history` 负责近期/云端/本地历史与总结，`ai/models`、`ai/providers`、`ai/prompt`、`ai/context`、`ai/memory`、`ai/agent`、`ai/skills`、`ai/tools` 和 `ai/transports` 分别负责模型目录、Provider、提示词、上下文预算、短期记忆、Agent Loop、Skill、工具注册和协议传输，`policy` 负责规则，`delivery` 负责 outbox，`scheduler` 负责定时推送，`observability` 负责状态事件。E 家历史底层位于 `history/eim`，由 HistoryFeature 统一调用。

先复制并编辑 [config/ehomebot.example.json](./config/ehomebot.example.json) 为 `config/ehomebot.json`。运行时只读取这份 JSON 中的模型、端点和 `api_key` 字段；`key.txt` 不参与配置解析。默认模型为 SiliconFlow 的 `deepseek-ai/DeepSeek-V3`，上下文预算默认 `128000` token，历史总结最多读取 `10000` 条消息。DeepSeek 模型使用官方标识 `deepseek-v4-flash`、`deepseek-v4-pro` 和实验性 `deepseek-v4-flash-vision-exp`：

```powershell
python -X utf8 main.py --check
python -X utf8 main.py --config .\config\ehomebot.json
python -X utf8 main.py --demo --config .\config\ehomebot.example.json
```

机器人支持 `/help`、`/status`、`/stop`、`/new`、`/clear` 和 `/总结 3天`。总结会按当前个人或群会话读取指定天数（最多 180 天）的统一历史，再交给当前 AI Provider；关键词回复优先于 AI。群聊可配置是否必须 @，白名单、黑名单、管理员和 AI 开关均在同一份配置中维护。图片与文件通过统一 AI 请求传递，不支持的附件会返回明确错误。

输入 `舔狗日记` 会通过 `features/phrases.py` 请求 `https://api.pearapi.ai/api/jdyl/qinghua.php` 并将纯文本结果送入统一投递队列；请求超时或空响应会记录为明确失败。

### 测试分层

日常自动测试按职责放在 `tests/architecture_tests`、`tests/ai_tests`、`tests/runtime_tests`、`tests/channel_tests`、`tests/delivery_tests`、`tests/history_tests` 和 `tests/stress_tests`，使用 fake Provider、历史源和发送器。需要在线 E 家和人工授权的刘玉琨真实验收脚本位于 `tests/real_tests/run_liuyukun.py`，不会被日常测试自动执行。

### 历史子功能

历史读取、筛选、导出和总结属于 EhomeBot 的 HistoryFeature。通过 `main.py history` 指定个人或群聊、发送人和时间范围：

```powershell
python -X utf8 main.py history search --input .\out --conversation-type group --conversation-id g-01 --start 2026-01-01 --end 2026-01-31
python -X utf8 main.py history summary --input .\out --conversation-type group --conversation-id g-01 --days 3 --sender-name 张三
python -X utf8 main.py history export --input .\out --conversation-type personal --conversation-id 0012 --output .\selected.ndjson --limit 1000
```

`history search` 返回结构化消息；`history export` 输出标准 NDJSON；`history summary` 复用当前 Provider 生成主题、结论、待办和未解决问题。`/总结 3天 @张三` 与 `sender=用户ID` 支持会话内按发送人筛选。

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

当前支持南航 E 家 `eIMSetupWindows_8.16.020`，提供个人聊天和群聊云端最多 180 天历史导出，实时入站监听覆盖所有个人和群聊，不设白名单；个人和群聊文本消息均已通过 MSGNOTICE 业务事件真实验证。
