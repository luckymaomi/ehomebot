<div align="center">

# ehome2api

云端获取南航 E 家个人聊天与群聊历史

<p>
  <img alt="Windows" src="https://img.shields.io/badge/Windows-11-0078D4?logo=windows11&logoColor=white">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white">
  <a href="./LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-0f766e"></a>
</p>
</div>

## 能做什么

| 功能 | 数据范围 | 使用场景 |
| --- | --- | --- |
| 云端全量历史 | 当前账号云端保存的个人聊天和群聊 | 补齐本机没有保存的历史 |
| 本地数据库历史 | 当前电脑已经保存的个人聊天和群聊 | 快速导出本机现有消息 |

## 本地历史

在项目根目录运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\ehome2api.ps1 local
```

## 云端历史

在项目根目录运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\ehome2api.ps1 cloud
```

看到等待提示后，只需要：

1. 切换到南航 E 家客户端。
2. 打开任意一个聊天。
3. 在消息列表中向上滚动一次，让客户端加载更早的消息。
4. 回到 PowerShell，按一次 Enter。

脚本会检查本次数据是否有效，有效后继续导出；没有检测到有效数据时会继续等待，你可以重新操作后再次按 Enter。整个过程没有等待时限。每次运行都会重新取得当前登录信息，不会使用上次登录留下的旧抓包。

## 输出在哪里

所有结果都在项目根目录的 `research-output\` 中。

## 开源协议

项目采用 [MIT License](./LICENSE)。贡献说明见 [CONTRIBUTING.md](./CONTRIBUTING.md)，安全问题见 [SECURITY.md](./SECURITY.md)。
