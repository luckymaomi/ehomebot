# ehome2api 当前产品事实

## 产品定位

`ehome2api` 在 owner 授权的 Windows 本机环境中，只读提取南航 E 家个人聊天和群聊历史，输出规范化 NDJSON。唯一产品入口是 `python start.py` 命令行向导。

## CLI 流程

1. 启动第一次健康检查，确认当前 E 家登录态并启动 `mitmdump.exe` 现场捕获。
2. 用户在任意聊天向上加载一次历史；捕获到有效历史响应后提示按 Enter 继续。
3. 按 Enter 读取全部单聊，再按 Enter 读取全部群聊，实时显示进度。
4. 按 Enter 生成会话目录 Excel，自动填入会话 ID、名称和类别，日期留空。
5. 用户填写 Excel 后输入路径；程序只读取 `导入数据` 工作表，按 ID 和类别匹配当前会话。
6. 开始正式导出前再次现场健康检查；通过后在新的导出文件夹中按会话逐个导出。

## Excel 合同

工作表固定为 `导入数据`，列固定为 `会话ID`、`会话名称`、`开始日期`、`结束日期`、`类别`。类别只允许 `个人` 和 `群聊`。会话 ID 以文本处理，正式匹配优先使用 ID，名称只用于人工核对。开始和结束日期都留空的目录行不参与导出；已填写的每行拥有独立日期范围，开始日 00:00 包含，结束日次日 00:00 不包含。

## 云端导出

只调用已确认的 `queryMsgSession` 和 `queryRoamingDetail`。一次导出使用一个根文件夹，根目录保存 `summary.json`，会话文件分别位于 `个人/` 和 `群聊/`；每个会话只有一个以名称和稳定 ID 命名的 NDJSON 文件。索引分页、详情批次和 NDJSON 写入均为流式，每页完成后刷新；同一会话跨 Excel 日期行按稳定 `message_id` 去重。输出固定九字段：

`conversation_type`、`conversation_id`、`conversation_title`、`sender_id`、`sender_name`、`sent_at`、`message_id`、`message_type`、`text`。

详情缺失或会话失败时 summary 报告 `partial`，不得伪装成完整成功。HTTP 401 或检测到退出登录时立即停止并提示“检测到退出登录，已停止”。

## 安全边界

- 不发送消息、不调用写接口、不修改客户端数据库、配置、状态或二进制。
- 不读取进程内存，不 Hook、不注入。
- 认证由实时 `mitmdump.exe` addon 在内存中恢复并校验，通过受控 stdout 管道交给当前 Python 进程，不写入磁盘或用户终端；检测成功后保持 Local Capture，用户按 Enter 才正常关闭。
- 抓包、认证、聊天正文和导出结果不得进入 Git。
- 本地数据库快照只读并执行 `PRAGMA quick_check`；本地解析不进入 CLI 菜单。
