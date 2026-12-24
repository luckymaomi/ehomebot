<div align="center">

# 南航 E 家机器人

### EhomeBot

[![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
![E 家版本](https://img.shields.io/badge/eIM-8.16.020%20%2B%208.17.010-FF6B57)
![Version](https://img.shields.io/badge/EhomeBot-0.0.2-16A085)
[![License](https://img.shields.io/github/license/luckymaomi/ehomebot)](./LICENSE)

</div>

<p align="center">
南航 E 家机器人，让你的账号从人工变成人工智能！支持私聊和群聊自动回复、消息总结、群聊发言榜和防撤回。<br>
<a href="https://luckymaomi.github.io/ehomebot/">项目主页</a>
</p>

| EhomeBot 版本 | E 家客户端版本 | 支持平台 | 更新时间 | 更新说明 |
| --- | --- | --- | --- | --- |
| `0.0.2` 当前 | `8.17.010`、`8.16.020` | Windows 10/11 | 2026-12-24 | 新增 `8.17.010` 独立适配器，客户端按版本自动匹配，`8.16.020` 保持兼容。 |
| `0.0.1` | `8.16.020` | Windows 10/11 | 2026-08-31 | 打通 E 家原生收发链路，建立机器人运行基座。 |

macOS 和 Linux 暂未支持。

## 快速开始

需要 Windows 10/11、Python 3.12 和已登录的南航 E 家客户端。首次运行前，在项目目录的 PowerShell 中安装依赖并启动：

```powershell
python -m pip install -r requirements.txt
python -X utf8 main.py
```

## 功能与使用

在已启用的私聊或群聊中发送“菜单”，查看当前可用功能。

### AI 对话

发送 `问 你的问题` 开始对话。发送 `状态` 查看运行状态，`停止` 取消当前回复，`清空` 清除当前会话上下文。

### 查询与办理

- `查 背景 姓名` 查询人员背景
- `查 我的OA` 查看 OA 待办，使用 `OA 已阅X条` 或 `OA 全部已阅` 标记已读
- 发送 `锁` 查看锁班帮助，按提示填写人员、类型和日期并确认

万能查询依赖已启动的 csn2api。背景和锁班查询还需要本机机组花名册。

### 历史与群聊统计

- `总结 X天` 总结指定时间范围，`总结 全部` 总结当前可用历史
- `龙王统计` 和 `潜水统计` 查看群聊发言情况
- 运行 `python -X utf8 nanhang_history.py` 按会话查询或导出历史记录

历史机器人命令默认关闭，可在 `.ehomebot/settings.toml` 的 `[features].history_enabled` 中开启。

### 防撤回

防撤回默认开启，在符合会话白名单的范围内尝试恢复已撤回消息并发送提示。

## 常见问题

机器人没有回复时，先确认当前会话已加入白名单。普通 AI 对话需要以“问”开头，固定命令可直接发送。
