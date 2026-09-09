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

欢迎使用EHOMEBOT！

基础功能：
查看BOT所有功能：菜单
查看运行状态：状态
停止当前回复：停止
清空上下文：清空

万能查询：
查 飞行经历 姓名 YYYY/MM/DD-YYYY/MM/DD
查 背景 姓名
查 资质 资格代码
查 CAAC 注册人员
锁班（查看可用类型）
锁班 姓名 锁班类型 YYYY/MM/DD-YYYY/MM/DD [备注内容]

历史功能：
总结 X天
总结 全部
龙王统计
潜水统计

娱乐功能：
关键词：舔狗日记、舔狗、舔我；倒数日；疯狂星期四、疯狂星期4、肯德基、KFC、kfc；吃什么；

## 历史消息

机器人中的 Agent 可以按需调用 `history_query` 和 `history_export`。根目录独立入口默认导出当前账号全部个人和群聊会话的全部可用历史。

历史命令默认关闭。需要在 `.ehomebot/settings.toml` 的 `[features]` 中设置 `history_enabled = true` 才启用“总结 X天”“总结 全部”“龙王统计”和“潜水统计”；关闭时仍保留菜单和关键词，但会明确回复“历史功能已关闭。”。娱乐功能默认开启，可用 `entertainment_enabled = false` 关闭内置娱乐关键词。`anti_recall_enabled` 默认开启并独立控制云端防撤回，手动设为 `false` 即关闭。

万能查询默认开启，可在 `.ehomebot/settings.toml` 的 `[features]` 中设置 `universal_query_enabled = false` 关闭，设置为 `true` 开启。它依赖本机运行的 csn2api `/api/universal-query/v1` 服务和已载入的云端会话。启动时会读取根目录 `机组花名册.xlsx`，自动生成被忽略的 `.ehomebot/crew_roster.json`；也可以手动运行 `python -X utf8 scripts/sync_crew_roster.py` 同步。固定命令使用姓名，例如 `查 飞行经历 姓名 2025/1/1-2026/1/1` 返回全部云端表格并分段，`查 背景 姓名` 把非空字段清洗为一个连续段落，`查 资质 RAMA` 默认查询 777 和全部人员状态，只返回姓名，`查 CAAC 注册人员` 只返回人数数字。`锁班` 读取动态锁班类型；具体锁班先提交为待审批，再自动执行通过并回查已锁，只有两步都确认后才返回成功，冲突不执行通过，第二步失败会保留待审批事实。成功、冲突或部分失败的最后都附实际备注，省略备注时显示门户动态默认备注。每次执行前先通过 csn2api 会话接口确认对应凭据，并发送“飞行门户凭据有效，正在查询。”或“CAAC凭据有效，正在查询。”；凭据无效时直接提示重新载入，不发送错误的有效提示。姓名必须在花名册中唯一匹配；不存在或重名时不会调用云端。真实凭据、人员名单和聊天正文不写入 Git，查询业务数据仍以 csn2api 云端为唯一来源。

## 常见问题

**启动时提示 E 家客户端未运行或尚未登录**

先打开并登录南航 E 家，再回到终端按回车重新检测。窗口被关闭、最小化、标题为空或显示通用标题不会单独判定为退出；只有明确登录页、账号快照或 Frida 消息会话不可用时才会停止运行。

**机器人收到消息但没有回复**

检查当前会话是否已经在 `allowlist.toml` 中启用。群聊的普通 AI 对话需要 @ 当前 E 家账号；龙王统计、潜水统计、万能查询、内置娱乐关键词和 `features.keywords` 中的固定关键词会直接回复，无需 @。防撤回还要求 `.ehomebot/settings.toml` 的 `[features].anti_recall_enabled = true`。AI 功能需要正确填写 `.ehomebot/models.toml` 中所选模型的 API Key。

**提示客户端版本尚未适配**

当前版本只支持 `eIMSetupWindows_8.16.020`。不要强行跳过版本检查，等待项目适配新客户端。

**E 家退出、重启或切换账号后机器人停止**

这是正常的生命周期保护。确认 E 家重新登录后，再运行一次 `python -X utf8 main.py`。

## 开源协议

本项目使用 [MIT License](./LICENSE)。参与开发看 [CONTRIBUTING.md](./CONTRIBUTING.md)，安全问题走 [SECURITY.md](./SECURITY.md)。
