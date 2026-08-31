# ehome2api

南航 E 家个人聊天和群聊历史的只读命令行导出工具，运行在 Windows 本机，不启动浏览器或本地 HTTP 服务。

## 安装

```powershell
python -m pip install -r requirements.txt
```

同时需要已安装 E 家客户端和 `mitmdump.exe`。程序会优先使用 PATH 中的 `mitmdump`，也会检查 `C:\Program Files\mitmproxy\bin\mitmdump.exe`。

## 使用

```powershell
python -X utf8 start.py
```

向导按 Enter 分阶段执行：

1. 第一次健康检查。保持 E 家登录，在任意聊天向上加载一次历史；检测到有效请求后 Local Capture 会保持运行，按 Enter 后正常关闭并继续。
2. 按 Enter 分别读取全部单聊和群聊，会实时显示读取进度。
3. 按 Enter 生成“会话目录 Excel”。程序自动填入 `会话ID`、`会话名称`、`类别`，日期列留空。
4. 在工作表 `导入数据` 中只给需要导出的会话填写 `开始日期`、`结束日期`；日期都留空的行会被跳过。类别只能是 `个人` 或 `群聊`，然后在终端输入文件路径。
5. 程序按会话 ID 匹配当前目录，名称只用于核对；再次进行健康检查。
6. 按 Excel 行逐个导出。消息分页、详情批次和 NDJSON 都是流式写入，跨行按 `message_id` 去重。

检查入口和依赖：

```powershell
python -X utf8 start.py --check
```

## Excel 合同

工作表固定为 `导入数据`，首行固定为：

| 会话ID | 会话名称 | 开始日期 | 结束日期 | 类别 |
| --- | --- | --- | --- | --- |

会话 ID 以文本格式写入，避免前导零丢失。日期使用 `YYYY-MM-DD`，结束日期包含当天。

## 输出

终端会询问最终 NDJSON 路径，同时生成同目录的 `<文件名>.summary.json`。NDJSON 每行固定包含九个字段：

`conversation_type`、`conversation_id`、`conversation_title`、`sender_id`、`sender_name`、`sent_at`、`message_id`、`message_type`、`text`。

抓包、认证材料和消息结果只写入用户指定位置或被 Git 忽略的 `research-output/`，不会进入仓库。

## 开源协议

项目采用 [MIT License](./LICENSE)。
