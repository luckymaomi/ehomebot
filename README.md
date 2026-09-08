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

## 功能介绍

私聊自动回复，群聊 @机器人 后回复

白名单消息同步到机器人本人会话，避免遗漏上下文

按最近 X 天或全部历史生成详细总结

白名单群聊实时查询云端历史，生成龙王榜和潜水榜

可选防撤回，在白名单个人或群聊中从云端恢复被撤回原文，并另发一条随机情话

提供舔狗日记、倒数日、疯狂星期四和“吃什么”娱乐内容

长回复自动分段，发送失败自动重试，重启后继续处理未完成投递

可选发送“收到，正在思考”和真实资料能力加载进度

每个 E 家账号使用自己的会话白名单和运行数据

## 快速开始

### 1. 准备环境

准备这些：

Windows 10 或 Windows 11

Python 3.12，可用 `python --version` 检查

南航 E 家 Windows 客户端 `eIMSetupWindows_8.16.020`

一个可以正常登录的 E 家账号

一个大模型 API Key；普通 AI 回复和历史总结会用到

目前只验证了 E 家 `8.16.020`。客户端版本不同会停止启动，等待项目完成对应版本适配。

### 2. 下载并安装

打开 PowerShell：

```powershell
git clone https://github.com/luckymaomi/ehomebot.git
cd ehomebot
python -m pip install -r requirements.txt
```

部署或复现已验证环境时使用 `python -m pip install -r pylock.toml`；新增或升级依赖后以 `python -m pip lock -r requirements.txt -o pylock.toml` 同时更新完整锁文件。

已经下载 ZIP 的用户，解压后在项目目录打开 PowerShell，从安装依赖这一步开始即可。

### 3. 生成设置

先跑一次自检：

```powershell
python -X utf8 main.py --check
```

自检通过后，打开 `.ehomebot/settings.toml`。设置模板在 [config/settings.toml.example](https://github.com/luckymaomi/ehomebot/blob/master/config/settings.toml.example)，模型模板在 [config/models.toml.example](https://github.com/luckymaomi/ehomebot/blob/master/config/models.toml.example)。把 API Key 填入 `.ehomebot/models.toml` 对应模型的 `api_key`，切换模型修改 `active_model`。

### 4. 登录并启动

打开南航 E 家并完成登录，回到 PowerShell：

```powershell
python -X utf8 main.py
```

启动后 EhomeBot 自动检测 E 家登录状态、客户端连接、消息收发通道和 AI API 端点；全部通过后再接收消息。终端会显示当前机器人账号、模型和消息通道状态，最后列出实际启用的私聊/群聊白名单，并明确提示可以开始使用。

AI 处理期间，终端会按唯一事实链显示真实活动：模型请求等待、工具开始、工具完成或失败、回复生成以及 E 家 ACK。模型返回会显示本次真实耗时；固定历史总结会显示每个已读取分页、本页与累计记录数、时间范围和最终服务端结束状态。“正在思考中”只表示模型请求真实进行中，不展示虚构的思考文本。

启动时如果发现遗留消息，终端会让你选择：`Y` 直接清除，`N` 保留并在机器人就绪后发送。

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

每次启动在检查完成的末尾会横向显示当前实际启用的白名单，例如 `私聊：刘玉琨 | 群聊：运行群 值班群`；没有启用项会显示“无”。

重新导出或更新会话列表：

```powershell
python -X utf8 main.py --export-allowlist
```

## 使用帮助

在已经启用的会话中发送“菜单”查看所有功能：

```text
欢迎使用EHOMEBOT！

基础功能：
查看BOT所有功能：菜单
查看运行状态：状态
停止当前回复：停止
清空上下文：清空

历史功能：
总结 X天
总结 全部
龙王统计
潜水统计

娱乐功能：
关键词：舔狗日记、舔狗、舔我；倒数日；疯狂星期四、疯狂星期4、肯德基、KFC、kfc；吃什么；
```

菜单、状态、停止和清空按整条消息精确匹配，不再使用斜杠命令。历史总结的命令名和参数之间输入一个空格，例如：

```text
总结 3天
```

当前账号可以从电脑端或同账号手机在白名单会话中手动发送这些命令。普通本人消息只会显示在终端，不会让机器人回复自己；机器人自动发出的内容也不会再次触发回复。

在白名单群聊中整条发送“龙王统计”或“潜水统计”无需 @。机器人按 `history.group_stats_days` 指定的最近天数实时读取当前群的云端历史，分别输出发言数最多或最少的 10 位发送人；默认统计 7 天。潜水榜只覆盖这段时间内至少发过一条消息的人，云端消息历史不能证明未发言的完整群成员名单。

白名单会话收到远端消息后，机器人还会把“谁在什么时间发了什么”同步到当前账号自己的个人会话；同步消息只用于查看，不会再次触发机器人回复。

关键词：舔狗日记、舔狗、舔我；倒数日；KFC、kfc、疯狂星期四、疯狂星期4、肯德基；吃什么。

## 常用设置

运行设置都在 `.ehomebot/settings.toml`，模板见 [config/settings.toml.example](https://github.com/luckymaomi/ehomebot/blob/master/config/settings.toml.example)。大模型单独放在 `.ehomebot/models.toml`，模板见 [config/models.toml.example](https://github.com/luckymaomi/ehomebot/blob/master/config/models.toml.example)：

`history.recent_history_messages`：设置带入 AI 的上下文消息数量；设为 `0` 就不带历史，设为 `1`、`2`、`3` 等就只带对应数量。

`history.group_stats_days`：设置龙王榜和潜水榜的云端统计窗口，范围 1 到 180 天，默认 7 天。

根级 `anti_recall_enabled`：防撤回开关，默认 `false`。设为 `true` 后，白名单个人或群聊中对方及机器人本人产生的撤回事件都会触发云端短时回查；只有取得原消息正文后才在原会话先发送防撤回提示，再从独立情话接口取得内容并发送第二条消息。第一条发送失败时不请求情话；情话接口失败时已发出的防撤回提示保持有效。本人可从电脑端或同账号手机撤回已发送消息进行验收。

`prompt.personality`：设置 AI 的人格、语气和输出要求；`prompt.skill_policy`：设置 Skill 命中后的模型工作规则。Prompt 按命名区块组装，默认要求只要问题命中 Skill 适用范围就先调用 `skill_load`，之后由模型自行选择取证方式；模型实际输出按原文发送，不做机器清洗。Skill frontmatter 使用标准 `name` 和 `description`，路由条件写在 description 和正文中。

`.ehomebot/models.toml` 的 `active_model`：选择当前模型；`definitions` 中填写模型地址、模型名和 API Key。

`messages.ai_reply_prefix`：给普通 AI 回复加自定义开头；留空则不添加。

`messages.ai_thinking_notice`：普通 AI 开始请求模型前发送的回执；留空即关闭。

`messages.skill_loading_notice`：真实调用 Skill 时发送的提示模板，`{skill}` 会替换为 `messages.skill_names` 中配置的中文名；留空即关闭。没有中文映射时不会显示内部英文 Skill 名称。

`features.keywords`：添加普通关键词回复。

`features.ai_enabled` 控制普通消息是否交给 AI。`features.keywords` 是固定关键词规则：`exact` 要求整条消息完全相同，`contains` 只要消息里包含关键词就触发；它们只处理自定义固定回复，不影响内置的舔狗日记、倒数日、疯狂星期四和“吃什么”。普通“舔狗日记”使用 `https://v2.xxapi.cn/api/dog`；防撤回第二条情话独立使用 `https://api.pearapi.ai/api/jdyl/qinghua.php`，两者不是同一功能；“吃什么”使用 `https://api.pearapi.ai/api/today/food.php`。

例如，把下面内容放进 `.ehomebot/settings.toml`：

```toml
anti_recall_enabled = false

[history]
group_stats_days = 7

[messages]
ai_reply_prefix = ""
ai_thinking_notice = "收到，正在思考。（我的主人正在做其他事情，本条对话暂时由 EhomeBot 托管。）"
skill_loading_notice = "正在加载skill：{skill}"

[messages.skill_names]
flight-manual = "《飞行技术管理手册》和《飞行人员训练大纲》"

[[features.keywords]]
keyword = "你好"
response = "你好，我是 EhomeBot。"
mode = "exact"
```

AI 回复会按设置中的人格提示词生成，默认要求使用详细、清楚的纯文本段落。长回复按段落、句末和空白边界分段发送，尽量不在一句话中间截断。

## 历史消息

机器人中的 Agent 可以按需调用 `history_query` 和 `history_export`。根目录独立入口默认导出当前账号全部个人和群聊会话的全部可用历史；它不启动 Agent，也不依赖机器人 Runtime：

```powershell
python -X utf8 nanhang_history.py --output 历史消息导出
```

需要缩小会话或日期范围时，先用 `--session-workbook 会话目录.xlsx` 生成 Excel，再以 `--plan 会话目录.xlsx` 导出。留空日期表示该会话的全部可用历史。`总结 全部` 会先读取当前会话的全部可用分页并显示最早时间、最晚时间与记录数；完整记录放得下时只请求模型一次，放不下时按连续时间范围切段。每段模型返回即作为独立消息发送，不会用前段摘要覆盖早期历史，也不会再请求模型合并。龙王榜、潜水榜和防撤回同样直接查询当前云端 Provider，不读取本地导出文件。云端可用范围以服务端实际返回为准。两套入口共享当前 E 家登录会话的云端认证和已验证历史协议，但相互独立运行。

## 常见问题

**启动时提示 E 家客户端未运行或尚未登录**

先打开并登录南航 E 家，再回到终端按回车重新检测。窗口被关闭、最小化、标题为空或显示通用标题不会单独判定为退出；只有明确登录页、账号快照或 Frida 消息会话不可用时才会停止运行。

**机器人收到消息但没有回复**

检查当前会话是否已经在 `allowlist.toml` 中启用。群聊的普通 AI 对话需要 @ 当前 E 家账号；龙王统计、潜水统计、内置娱乐关键词和 `features.keywords` 中的固定关键词会直接回复，无需 @。防撤回还要求 `.ehomebot/settings.toml` 根级 `anti_recall_enabled = true`。AI 功能需要正确填写 `.ehomebot/models.toml` 中所选模型的 API Key。

**提示客户端版本尚未适配**

当前版本只支持 `eIMSetupWindows_8.16.020`。不要强行跳过版本检查，等待项目适配新客户端。

**E 家退出、重启或切换账号后机器人停止**

这是正常的生命周期保护。确认 E 家重新登录后，再运行一次 `python -X utf8 main.py`。

## 开源协议

本项目使用 [MIT License](./LICENSE)。参与开发看 [CONTRIBUTING.md](./CONTRIBUTING.md)，安全问题走 [SECURITY.md](./SECURITY.md)。
