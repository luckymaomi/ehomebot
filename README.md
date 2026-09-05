<div align="center">

# 南航 E 家机器人

### EhomeBot

[![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
![E 家版本](https://img.shields.io/badge/eIM-8.16.020-FF6B57)
![Version](https://img.shields.io/badge/EhomeBot-0.0.1-16A085)
[![License](https://img.shields.io/github/license/luckymaomi/ehomebot)](./LICENSE)

南航 E 家机器人，让你的账号从人工变成人工智能！支持私聊和群聊自动回复、消息总结、定时推送。

[项目主页](https://luckymaomi.github.io/ehomebot/)

</div>

## 功能介绍

- 私聊自动回复，群聊 @机器人 后回复
- 白名单消息同步到机器人本人会话，避免遗漏上下文
- 按最近 X 天或全部历史生成详细总结
- 用自然语言创建定时任务，直接查看和取消定时任务
- 提供舔狗日记、倒数日和疯狂星期四娱乐内容
- 长回复自动分段，发送失败自动重试，重启后继续处理未完成投递
- 每个 E 家账号使用自己的会话白名单和运行数据

## 快速开始

### 1. 准备环境

准备这些：

- Windows 10 或 Windows 11
- Python 3.12，可用 `python --version` 检查
- 南航 E 家 Windows 客户端 `eIMSetupWindows_8.16.020`
- 一个可以正常登录的 E 家账号
- 一个大模型 API Key；普通 AI 回复、历史总结和自然语言提醒会用到

目前只验证了 E 家 `8.16.020`。客户端版本不同会停止启动，等待项目完成对应版本适配。

### 2. 下载并安装

打开 PowerShell：

```powershell
git clone https://github.com/luckymaomi/ehomebot.git
cd ehomebot
python -m pip install -r requirements.txt
```

已经下载 ZIP 的用户，解压后在项目目录打开 PowerShell，从安装依赖这一步开始即可。

### 3. 生成设置

先跑一次自检：

```powershell
python -X utf8 main.py --check
```

自检通过后，打开 `.ehomebot/settings.toml`。设置示例在 [.ehomebot/settings.toml.example](https://github.com/luckymaomi/ehomebot/blob/master/.ehomebot/settings.toml.example)，模型设置示例在 [.ehomebot/models.toml.example](https://github.com/luckymaomi/ehomebot/blob/master/.ehomebot/models.toml.example)。把 API Key 填入 `.ehomebot/models.toml` 对应模型的 `api_key`，切换模型修改 `active_model`。

### 4. 登录并启动

打开南航 E 家并完成登录，回到 PowerShell：

```powershell
python -X utf8 main.py
```

启动后 EhomeBot 自动检测 E 家登录状态、客户端连接、消息收发通道和 AI API 端点；全部通过后再接收消息。终端会显示当前机器人账号、模型和消息通道状态。

AI 处理期间，终端会按唯一事实链显示真实活动：模型请求等待、工具开始、工具完成或失败、回复生成以及 E 家 ACK。工具会以“历史查询”“日程工具”等可读名称显示实际范围和结果数量；“正在思考中”只表示模型请求真实进行中，不展示虚构的思考文本。

启动时如果发现遗留普通消息，终端会让你选择：`Y` 直接清除，`N` 保留并在机器人就绪后发送。定时任务记录不会被清除。

### 5. 第一次使用

第一次识别到 E 家账号时，终端会询问是否导出个人和群聊列表。按回车或输入 `Y`，打开终端提示的 `allowlist.toml`：

```toml
[[personal]]
id = "E 家会话 ID"
name = "联系人或群聊名称"
enabled = true
note = "可选备注"
```

把要启用的会话 `enabled` 改为 `true`，保存文件，回到终端按回车。个人会话收到消息后直接处理；群聊只有 @ 当前 E 家账号时才处理。

重新导出或更新会话列表：

```powershell
python -X utf8 main.py --export-allowlist
```

## 使用帮助

在已经启用的会话中发送 `/help` 查看菜单：

```text
欢迎使用EHOMEBOT：

基本功能：
查看菜单：/help
查看运行状态：/status
停止当前回复：/stop
清空上下文：/clear

消息总结功能：
总结 X天
总结 全部

定时任务功能：
创建任务：定时任务 <自然语言>
查看任务：定时任务 查看我的任务
取消任务：定时任务 取消任务 <任务ID>

娱乐功能：
关键词：舔狗日记、舔狗、舔我
关键词：倒数日
关键词：疯狂星期四、疯狂星期4、肯德基、KFC、kfc
```

斜杠必须紧接命令名。命令需要参数时，只在命令名和参数之间输入一个空格，例如：

```text
总结 3天
定时任务 1分钟后提醒我提交报告
```

当前账号可以从电脑端或同账号手机在白名单会话中手动发送这些命令。普通本人消息只会显示在终端，不会让机器人回复自己；机器人自动发出的内容也不会再次触发回复。

白名单会话收到远端消息后，机器人还会把“谁在什么时间发了什么”同步到当前账号自己的个人会话；同步消息只用于查看，不会再次触发机器人回复。

关键词：舔狗日记、舔狗、舔我；倒数日；KFC、kfc、疯狂星期四、疯狂星期4、肯德基。

## 常用设置

运行设置都在 `.ehomebot/settings.toml`，示例见 [.ehomebot/settings.toml.example](https://github.com/luckymaomi/ehomebot/blob/master/.ehomebot/settings.toml.example)。大模型单独放在 `.ehomebot/models.toml`，示例见 [.ehomebot/models.toml.example](https://github.com/luckymaomi/ehomebot/blob/master/.ehomebot/models.toml.example)：

- `history.recent_history_messages`：设置带入 AI 的上下文消息数量；设为 `0` 就不带历史，设为 `1`、`2`、`3` 等就只带对应数量。
- `prompt.personality`：设置 AI 的人格、语气和输出要求。默认语气温和、专业、自然，并要求纯文本；模型实际输出按原文发送。
- `.ehomebot/models.toml` 的 `active_model`：选择当前模型；`definitions` 中填写模型地址、模型名和 API Key。
- `messages.scheduled_prefix`：修改定时任务消息开头；留空则只发送提醒内容。
- `messages.ai_reply_prefix`：给普通 AI 回复加自定义开头；留空则不添加。
- `features.keywords`：添加普通关键词回复。

`features.ai_enabled` 控制普通消息是否交给 AI。`features.keywords` 是固定关键词规则：`exact` 要求整条消息完全相同，`contains` 只要消息里包含关键词就触发；它们只处理自定义固定回复，不影响内置的舔狗日记、倒数日和疯狂星期四。

例如，把下面内容放进 `.ehomebot/settings.toml`：

```toml
[messages]
scheduled_prefix = "EHOMEBOT 定时任务"
ai_reply_prefix = "本条消息来自自动回复\n此刻事情可能比较多，本条对话暂时在托管中。"

[[features.keywords]]
keyword = "你好"
response = "你好，我是 EhomeBot。"
mode = "exact"
```

定时任务会保存在当前 E 家账号的数据中。关闭机器人或重启电脑后，尚未到期的任务仍会保留；到期消息默认以 `EHOMEBOT 定时任务（会话名称）：` 开头，开头文案可在 `messages.scheduled_prefix` 中修改。

AI 回复会按设置中的人格提示词生成，默认要求使用详细、清楚的纯文本段落。长回复按段落、句末和空白边界分段发送，尽量不在一句话中间截断。

任务归属于发起命令的人。你从电脑端或同账号手机发送，任务就属于当前登录账号；其他白名单用户发送，任务就属于该用户，不会把聊天对象当成任务所有者。

## 历史消息工具

历史导出、搜索和已有消息总结都从 `main.py` 进入：

```powershell
python -X utf8 main.py history --help
```

单独导出聊天记录时，先生成会话计划，再按计划执行导出：

```powershell
python -X utf8 main.py history export --plan 导出计划.json --output 历史消息导出
```

## 常见问题

**启动时提示 E 家客户端未运行或尚未登录**

先打开并登录南航 E 家，再回到终端按回车重新检测。客户端进程可达不等于已经登录，登录成功后才会连接消息流。

**机器人收到消息但没有回复**

检查当前会话是否已经在 `allowlist.toml` 中启用。群聊还需要 @ 当前 E 家账号；AI 功能需要正确填写 `.ehomebot/models.toml` 中所选模型的 API Key。

**提示客户端版本尚未适配**

当前版本只支持 `eIMSetupWindows_8.16.020`。不要强行跳过版本检查，等待项目适配新客户端。

**E 家退出、重启或切换账号后机器人停止**

这是正常的生命周期保护。确认 E 家重新登录后，再运行一次 `python -X utf8 main.py`。

## 开源协议

本项目使用 [MIT License](./LICENSE)。参与开发看 [CONTRIBUTING.md](./CONTRIBUTING.md)，安全问题走 [SECURITY.md](./SECURITY.md)。
