<div align="center">

# 南航 E 家机器人

### EhomeBot

[![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
![E 家版本](https://img.shields.io/badge/eIM-8.16.020-FF6B57)
![Version](https://img.shields.io/badge/EhomeBot-0.0.1-16A085)
[![License](https://img.shields.io/github/license/luckymaomi/ehome2api)](./LICENSE)

运行在南航 E 家客户端旁边的自动回复机器人。

</div>

EhomeBot 使用 Python 接入客户端消息事件，再通过 E 家原生消息链路完成回复。它可以在私聊和群聊中调用大模型、查询历史消息、生成总结、执行关键词回复和定时推送。

## 功能

- 私聊自动回复
- 群聊 @机器人 回复
- 独立会话上下文和近期历史
- 指定天数或全部消息总结
- SiliconFlow、智谱、DeepSeek 多模型切换
- 文本、图片和文件输入
- 关键词回复和舔狗日记
- 定时提醒和定时推送
- 长回复自动分段
- 发送 ACK、失败重试和重启恢复
- 个人会话和群聊白名单

## 支持版本

当前验证版本：南航 E 家 `eIMSetupWindows_8.16.020`。

## 开始使用

需要 Windows、Python 3.12 和南航 E 家客户端。

```powershell
python -m pip install -r requirements.txt
python -X utf8 main.py --check
```

首次自检会生成 `.ehomebot/settings.json`。在其中填写大模型 API Key 后启动：

```powershell
python -X utf8 main.py
```

E 家尚未登录时，终端会提示登录并等待确认；已经登录时会自动识别当前账号。消息监听就绪后，终端会显示收到的消息、本人命令、AI 处理、生成回复和发送 ACK。

## 白名单

首次识别账号时可以按提示导出会话列表，也可以单独运行：

```powershell
python -X utf8 main.py --export-allowlist
```

列表保存在 `.ehomebot/accounts/<账号ID>/allowlist.json`：

- `personal` 保存个人会话。
- `groups` 保存群聊会话。
- `id` 是 E 家稳定会话 ID，用于消息匹配。
- `name` 和 `note` 用于识别联系人、群聊和人工备注。
- `enabled` 设为 `true` 后启用该会话。

个人白名单收到消息即可回复；群聊白名单在 @ 当前账号时回复。

## 设置

`.ehomebot/settings.json` 按分区保存运行参数、投递、历史、大模型、提示词和功能配置。可提交模板位于 `.ehomebot/templates/`，本机设置、账号资料、白名单、运行数据库和日志由 Git 忽略。

默认模型为 SiliconFlow DeepSeek。切换模型只需修改 `models.active_model`，对应 Provider 的端点、模型名和密钥位于 `models.definitions`。

定时提醒通过 `/ work <自然语言>` 创建、查看和删除。日程会保存在当前登录账号的数据目录中，关闭机器人或重启电脑后仍会保留；提醒到期后自动进入统一发送队列。

## 常用命令

```text
/ help                          查看帮助
/ status                        查看当前会话、模型和日程状态
/ stop                          停止当前会话正在生成的回复
/ clear                         清空当前会话上下文
/ 总结3天                        总结当前会话最近 3 天的消息
/ 总结 X天                       总结当前会话最近 X 天的消息
/ 总结 全部                      总结当前会话的全部可用历史
/ work 1分钟后提醒我提交报告       创建自然语言提醒
/ work 查看当前日程                查看当前会话的提醒
/ work 删除日程 <任务ID>           删除当前会话的提醒
舔狗日记                          获取一句随机情话
```

斜杠命令以 `/ ` 开头，也就是斜杠后先输入一个空格。当前账号手动发送这些命令时同样可以触发；普通本人消息只在终端显示。

## 历史子功能

历史读取、查询、总结和导出均从机器人入口执行：

```powershell
python -X utf8 main.py history --help
python -X utf8 main.py history export --plan 导出计划.json --output 历史消息导出
python -X utf8 main.py history search --input 历史消息导出 --conversation-type group --conversation-id 群ID
python -X utf8 main.py history summary --input 历史消息导出 --conversation-type personal --conversation-id 联系人ID --days 30
```

## 开源协议

本项目使用 [MIT License](./LICENSE)。贡献前请阅读 [CONTRIBUTING.md](./CONTRIBUTING.md)，安全问题请通过 [SECURITY.md](./SECURITY.md) 联系维护者。
