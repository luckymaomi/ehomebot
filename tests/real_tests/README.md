# 刘玉琨真实验收

本目录保存需要明确授权、在线 E 家客户端和真实模型服务的验收脚本，不由日常 `unittest discover` 执行。

运行前应退出其他 EhomeBot 实例，登录唯一的 `eIM.exe`，并在 `.ehomebot/settings.json` 配置 SiliconFlow。执行：

```powershell
python -X utf8 tests/real_tests/run_liuyukun.py --send
```

脚本将目标严格限定为唯一匹配的私聊“刘玉琨”，启动实时监听和正式 Runtime，然后依次验证 `/ help`、本人普通消息、舔狗日记、3/30/100 天及全部历史总结、`/ work` 一分钟提醒、`/ status`、`/ clear` 和空闲 `/ stop`。每条本人命令与机器人回复均走原生 `command=61`；历史与日程必须产生真实工具调用，定时提醒必须进入当前账号 SQLite outbox 并取得 ACK。最终还会检查 E 家客户端响应状态。

完整输出、消息正文和 ACK 证据写入已忽略的 `research-output/real-liuyukun/`。使用 `--skip-all-history` 可以跳过全量历史压力项；不带 `--send` 时使用替身发送器进行模型和 Runtime 预检。

协议或关联窗口变更后，可只发送一条长文本复核自动投递识别：

```powershell
python -X utf8 tests/real_tests/verify_outbound_correlation.py
```
