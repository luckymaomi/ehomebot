<div align="center">

# ehome2api

把南航 E 家聊天历史，按人、按群、按日期整理成清晰可用的数据文件。

[项目主页](https://github.com/luckymaomi/ehome2api) · [下载源码](https://github.com/luckymaomi/ehome2api/archive/refs/heads/master.zip)

<p>
  <img alt="Windows" src="https://img.shields.io/badge/Platform-Windows-0078D4?logo=windows11&logoColor=white">
  <a href="https://www.python.org/"><img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white"></a>
  <img alt="Command line" src="https://img.shields.io/badge/Interface-CLI-0f766e">
  <a href="https://openpyxl.readthedocs.io/"><img alt="openpyxl 3.1" src="https://img.shields.io/badge/openpyxl-3.1-1F6B3A"></a>
  <img alt="NDJSON output" src="https://img.shields.io/badge/Output-NDJSON-6B7280">
  <a href="./LICENSE"><img alt="MIT License" src="https://img.shields.io/github/license/luckymaomi/ehome2api?color=0f766e"></a>
</p>
</div>

## 能做什么

- **自动找到会话**：读取当前账号的全部单聊和群聊，不用手动整理名单。
- **用 Excel 选择范围**：自动生成会话目录，只需为想要的会话填写开始和结束日期。
- **每个会话独立保存**：个人和群聊分类存放，一人一文件、一群一文件，后续查找和处理更方便。
- **大量消息边取边写**：分页获取并持续写入磁盘，数千条聊天记录也不需要先全部积在内存中。

## 开始使用

需要 Windows、已登录的南航 E 家客户端和 `mitmdump.exe`。在项目目录中运行：

```powershell
python -m pip install -r requirements.txt
python -X utf8 start.py
```

接下来跟着命令行向导走即可：

1. 保持 E 家登录，在任意聊天中向上加载一次历史，完成健康检查。
2. 按 Enter 读取单聊和群聊，生成一份“会话目录 Excel”。
3. 在 `导入数据` 工作表中填写需要导出的日期范围，然后将该 Excel 输入向导。
4. 再次通过健康检查，选择一个新文件夹，等待导出完成。

Excel 中的会话 ID、名称和类别都已自动填好。日期使用 `YYYY-MM-DD`，结束日期包含当天；开始和结束日期都留空的会话会自动跳过。

## 导出结果

每次导出都是一个独立目录：

```text
历史消息导出-20260831-120000/
├─ summary.json
├─ 个人/
│  └─ 会话名称__会话ID.ndjson
└─ 群聊/
   └─ 会话名称__会话ID.ndjson
```

`summary.json` 会列出每个会话的消息数量和完整状态。会话文件使用 NDJSON，适合继续导入 Python、数据库或其他数据工具。

## 数据安全

工具只查询历史，不发送消息，不修改 E 家客户端的数据和状态。认证材料只在当前进程内存中使用；检测到退出登录时会立即停止。仓库内以 `历史消息导出` 开头的结果默认被 Git 忽略。

## 开源协议与贡献

本项目遵循 [MIT License](./LICENSE) 开源协议。

欢迎提交 Issue 或 Pull Request 改进工具、修复问题、补充文档。贡献前请先阅读 [贡献指南](./CONTRIBUTING.md)。

## 目前

面向已授权的 Windows 南航 E 家环境，当前提供个人聊天和群聊历史的命令行只读导出。
