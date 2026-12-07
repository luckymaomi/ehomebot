<div align="center">

# 南航 E 家机器人

### EhomeBot

[![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
![E 家版本](https://img.shields.io/badge/eIM-8.16.020-FF6B57)
![Version](https://img.shields.io/badge/EhomeBot-0.0.1-16A085)
[![License](https://img.shields.io/github/license/luckymaomi/ehomebot)](./LICENSE)

南航 E 家机器人，让你的账号从人工变成人工智能！支持私聊和群聊自动回复、消息总结、群聊发言榜和防撤回。

[项目主页](https://luckymaomi.github.io/ehomebot/)

</div>

## 作者的话

本项目写于2026年秋天的花都，一年四季最舒服的季节。以此项目，致敬友谊，纪念在飞行部的三周年！

## 快速开始

### 登录并启动

打开南航 E 家并完成登录，回到 PowerShell：

```powershell
python -X utf8 main.py
```

## 使用帮助

在已经启用的会话中发送“菜单”查看所有功能：

欢迎使用EHOMEBOT！查看BOT所有功能：菜单

AI功能：
AI对话：问+空格+问题（问 XXX）；查看运行状态：状态；停止当前回复：停止；清空上下文：清空

万能查询：
查 飞行经历 姓名 YYYY/MM/DD-YYYY/MM/DD；
年度统计 姓名 YYYY；
飞了多少班 姓名 YYYY、YYYY/M 或 YYYY/M-YYYY/M；
查 背景 姓名；
查 技术等级 姓名；
查 运行资格 姓名；
查 资质 资格代码（如 RAMA）；
查 资质 CAP（全部机长/教员名单）；
查 资质 FO（全部副驾驶名单）；
查 资质 A+B-C（+并集，-差集，结果去重）；
查 CAAC 注册人员；
查 CAAC 语言 姓名（执照备注）；
查 CAAC 机长航线 姓名；
查 CAAC 应急；
查 我的OA；
OA 已阅X条；
OA 全部已阅；
锁班（查看可用类型）；
锁班 姓名 锁班类型 YYYY/MM/DD-YYYY/MM/DD [备注内容]；
统计 航线检查

历史功能：
总结 X天；总结 全部；龙王统计；潜水统计

资质查询支持任意代码组合：`+` 表示并集，`-` 表示差集，结果自动去重并先显示总人数；`CAP` 表示全部机长、返聘机长和飞行教员技术等级，`FO` 表示全部副驾驶技术等级。

万能查询只确认 csn2api 中目标服务是否就绪；服务未就绪时直接提示重新载入。

## 历史消息

机器人中的 Agent 可以按需调用 `history_query` 和 `history_export`。根目录独立入口 `python -X utf8 nanhang_history.py` 会先展示个人/群聊会话名单，按 Enter 生成带时间戳与唯一后缀的会话目录 Excel；填写日期后可粘贴带引号的 Excel 路径，再次确认匹配名单，最后按 Enter 开始导出。每个会话会同步写出 NDJSON 与可读 TXT。自动化运行必须显式提供 `--plan`，不会静默全量导出。

`ai_enabled` 只控制普通 AI 对话和依赖模型生成的历史总结；设为 `false` 后，菜单、万能查询、历史统计以及状态、停止、清空仍然可用。开关在启动时读取，修改 `.ehomebot/settings.toml` 后重启机器人生效。历史命令默认关闭，需要设置 `history_enabled = true` 才启用；关闭时仍保留菜单和命令识别，但会明确回复“历史功能已关闭。”。`anti_recall_enabled` 默认开启并独立控制云端防撤回，手动设为 `false` 即关闭；防撤回提示可通过 `[messages].anti_recall_notice` 自定义，支持 `{sender}` 和 `{source_text}`。

入站消息本机播报由 `[inbound_tts]` 控制，默认开启：远端纯文本会朗读“谁说：完整正文”；图片、文件等非文本只说“谁发来图片/文件”，不读 JSON 或乱码。当前登录账号自己发出的消息（含自己发给自己）不播报。`scope` 可选 `personal`（默认，任意个人）、`personal_and_group`、`allowlist`；`voice` 默认 `zh-CN-YunxiNeural`。不播报出站消息。

`.ehomebot/settings.toml` 的 `[ai].execution_mode` 可设置 `agent` 或 `direct_chat`：`agent` 使用完整 AgentLoop、动态上下文、Skill 和工具；`direct_chat` 每次只请求当前问题，回复后立即丢弃该轮输入输出，不注入运行事实、Skill 或工具。初始化配置默认 `direct_chat`。修改后重启机器人生效。

航线检查统计使用本机 csn2api 的训练安排应用，发送 `统计 航线检查` 后先返回查询范围，再按 11 个类型逐条返回周、月、年度人次与通过率；其中“航线一检”会合并三个底层科目。训练安排接口地址和轮询参数位于 `[training_arrangement]`。

## 常见问题

**启动时提示 E 家客户端未运行或尚未登录**

先打开并登录南航 E 家，再回到终端按回车重新检测。窗口被关闭、最小化、标题为空或显示通用标题不会单独判定为退出；只有明确登录页、账号快照或 Frida 消息会话不可用时才会停止运行。

**机器人收到消息但没有回复**

检查当前会话是否已经在 `allowlist.toml` 中启用。私聊和群聊的普通 AI 对话均必须以“问 内容”发送，本人与对方均适用，不需要 @ 机器人。龙王统计、潜水统计、万能查询和 `features.keywords` 中的固定关键词会直接回复，无需“问”。防撤回还要求 `.ehomebot/settings.toml` 的 `[features].anti_recall_enabled = true`。默认讯飞星火 Lite 不需要 API Key；其他模型按 `.ehomebot/models.toml` 中对应 Provider 的要求填写。

**提示客户端版本尚未适配**

当前版本只支持 `eIMSetupWindows_8.16.020`。不要强行跳过版本检查，等待项目适配新客户端。

**E 家退出、重启或切换账号后机器人停止**

这是正常的生命周期保护。确认 E 家重新登录后，再运行一次 `python -X utf8 main.py`。

## 开源协议

本项目使用 [MIT License](./LICENSE)。参与开发看 [CONTRIBUTING.md](./CONTRIBUTING.md)，安全问题走 [SECURITY.md](./SECURITY.md)。
