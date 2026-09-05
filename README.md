<div align="center">

# 南航 E 家机器人

### EhomeBot

[![Windows](https://img.shields.io/badge/Windows-10%2F11-0078D4?logo=windows11&logoColor=white)](https://www.microsoft.com/windows)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
![E 家版本](https://img.shields.io/badge/eIM-8.16.020-FF6B57)
![Version](https://img.shields.io/badge/EhomeBot-0.0.1-16A085)
[![License](https://img.shields.io/github/license/luckymaomi/ehomebot)](./LICENSE)

EhomeBot，让南航 E 家账号拥有自动回复、消息总结和定时提醒能力。

</div>

## 功能介绍

- 私聊自动回复，群聊 @机器人 后回复
- 按最近 X 天或全部历史生成详细总结
- 用自然语言创建、查看和删除定时提醒
- 提供舔狗日记、倒数日和疯狂星期四娱乐内容
- 长回复自动分段，发送失败自动重试，重启后继续处理未完成投递
- 每个 E 家账号使用自己的会话白名单和运行数据

## 快速开始

### 1. 准备环境

开始前需要准备：

- Windows 10 或 Windows 11
- Python 3.12，可用 `python --version` 检查
- 南航 E 家 Windows 客户端 `eIMSetupWindows_8.16.020`
- 一个可以正常登录的 E 家账号
- 一个大模型 API Key；普通 AI 回复、历史总结和自然语言提醒会用到

目前只验证了 E 家 `8.16.020`。客户端版本不同会停止启动，等待项目完成对应版本适配。

### 2. 下载并安装

打开 PowerShell，执行：

```powershell
git clone https://github.com/luckymaomi/ehomebot.git
cd ehomebot
python -m pip install -r requirements.txt
```

已经下载 ZIP 的用户，解压后在项目目录打开 PowerShell，从安装依赖这一步开始即可。

### 3. 生成设置

先运行一次自检：

```powershell
python -X utf8 main.py --check
```

看到“南航 E 家机器人自检通过”后，打开 `.ehomebot/settings.json`。默认模型是 SiliconFlow DeepSeek，在对应模型的 `api_key` 中填入自己的密钥；需要切换模型时，修改 `models.active_model` 即可。

### 4. 登录并启动

先打开南航 E 家并完成登录，再回到 PowerShell 运行：

```powershell
python -X utf8 main.py
```

如果 E 家尚未登录，EhomeBot 会等待登录，完成后按回车继续。连接成功后，终端会显示当前机器人账号、模型和消息通道状态。

### 5. 第一次使用

第一次识别到一个 E 家账号时，终端会询问是否导出个人和群聊列表。直接按回车或输入 `Y`，然后打开终端提示的 `allowlist.json`：

```json
{
  "id": "E 家会话 ID",
  "name": "联系人或群聊名称",
  "enabled": true,
  "note": "可选备注"
}
```

把需要使用机器人的会话 `enabled` 改为 `true`，保存文件，再回到终端按回车。个人会话收到消息后会直接处理；群聊只有在 @ 当前 E 家账号时才会处理。

以后需要重新导出或更新会话列表，可以运行：

```powershell
python -X utf8 main.py --export-allowlist
```

## 使用帮助

在已经启用的会话中发送 `/help`，可以随时查看菜单：

```text
欢迎使用EhomeBot：
基本功能：
查看菜单：/help
查看运行状态：/status
停止当前回复：/stop
清空上下文：/clear
消息总结功能：
/总结 X天
/总结 全部
定时提醒功能：
/work <自然语言>
娱乐功能：
舔狗日记 / 舔狗 / 舔
倒数日
疯狂星期四 / 疯狂星期4 / 肯德基 / KFC
```

斜杠必须紧接命令名。命令需要参数时，只在命令名和参数之间输入一个空格，例如：

```text
/总结 3天
/work 1分钟后提醒我提交报告
```

当前账号可以从电脑端或同账号手机在白名单会话中手动发送这些命令。普通本人消息只会显示在终端，不会让机器人回复自己；机器人自动发出的内容也不会再次触发回复。

娱乐功能使用精确关键词。舔狗日记可以发送“舔狗日记”“舔狗”或“舔”，倒数日发送“倒数日”，疯狂星期四可以发送“疯狂星期四”“疯狂星期4”“肯德基”或“KFC”。它们来自免费的公开内容接口，遇到临时网络或接口故障时，稍后重新发送即可。

## 常用设置

主要设置都在 `.ehomebot/settings.json`：

- `models.active_model`：选择当前模型。
- `models.definitions`：填写各模型的地址、名称和 API Key。
- `runtime`：调整上下文长度。
- `delivery`：调整长回复分段和失败重试。
- `history`：调整近期上下文和总结消息数量。
- `features.keywords`：添加普通关键词回复。

定时提醒会保存在当前 E 家账号的数据中。关闭机器人或重启电脑后，尚未到期的提醒仍会保留。

## 历史消息工具

历史导出、搜索和已有消息总结都从 `main.py` 进入：

```powershell
python -X utf8 main.py history --help
```

需要单独导出聊天记录时，可以先生成会话计划，再按计划执行导出：

```powershell
python -X utf8 main.py history export --plan 导出计划.json --output 历史消息导出
```

## 常见问题

**启动时提示 E 家尚未登录**

先正常登录南航 E 家，再回到终端按回车。

**机器人收到消息但没有回复**

检查当前会话是否已经在 `allowlist.json` 中启用。群聊还需要 @ 当前 E 家账号；AI 功能需要正确填写所选模型的 API Key。

**提示客户端版本尚未适配**

当前版本只支持 `eIMSetupWindows_8.16.020`。不要强行跳过版本检查，等待项目适配新客户端。

**E 家退出、重启或切换账号后机器人停止**

这是正常的生命周期保护。确认 E 家重新登录后，再运行一次 `python -X utf8 main.py`。

## 开源协议

本项目使用 [MIT License](./LICENSE)。参与开发前请阅读 [CONTRIBUTING.md](./CONTRIBUTING.md)，安全问题请通过 [SECURITY.md](./SECURITY.md) 联系维护者。
