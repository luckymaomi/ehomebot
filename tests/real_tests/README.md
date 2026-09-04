# 刘玉琨真实验收

本目录只保存需要人工授权和在线 E 家客户端的验收脚本，不会被日常 `unittest discover` 自动执行。

运行前提：E 家客户端已登录、当前只有一个 `eIM.exe`、`config/ehomebot.json` 已填写模型密钥，且历史 NDJSON 已导出到 `research-output/`。

脚本覆盖 SiliconFlow 工具调用总结（3/30/100 天）、“舔狗日记”接口和定时推送，并把每条结果交给 `command=61` 授权发送脚本。手机端可见消息是最终用户验收事实。
