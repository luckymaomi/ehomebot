+++
title = "E家消息协议"
supported_client = "eIMSetupWindows_8.16.020"
description = "按人、按群、按日期拉取最多 180 天云端消息，输出结构化记录，便于接入内容总结、聊天分析与任务汇总。"
+++

## 协议实现

本技术文档描述当前已验证并由导出工具实际使用的通信链路。内容不包含真实账号、认证值、密钥、会话 ID 或聊天正文。

### 传输与接口

历史查询使用 HTTPS POST，请求体类型为 `application/x-www-form-urlencoded`。当前实现调用两个已确认的历史接口：

- `queryMsgSession`：按会话和时间游标查询消息索引。
- `queryRoamingDetail`：按消息 ID 与消息时间批量查询消息详情。

表单包含 `data`、`sign`、`jsonData` 和 `signature`。`jsonData` 保存当前接口的紧凑业务 JSON，其余字段用于当前请求的认证封装与完整性校验。

### 请求封装

每次请求生成独立的 16 字节 ASCII 随机串。认证 JSON 使用随机串作为 AES 密钥；随机串本身使用客户端配置中的 RSA 公钥加密。

```text
random = ASCII(16)
data = Base64(
  AES-128-ECB-PKCS7(authentication_json, random)
)
sign = Base64(
  RSA-1024-PKCS1-v1_5(random)
)
```

认证 JSON 的结构字段为 `deviceId`、`ssotoken`、`type` 和 `username`。文档只记录字段合同，不保存或输出字段真实值。

### 请求签名

业务 JSON 使用无缩进、无分隔空格的紧凑序列化结果。`signature` 是业务 JSON 字节与本次随机串拼接后的 SHA-256 小写十六进制摘要。

```text
signature = lower_hex(
  SHA-256(compact_jsonData + random)
)
```

### 响应解密

服务端将业务结果放入响应信封的 `objRes`。成功响应的业务状态为 `intRes = 0`；`objRes` 经 Base64 解码后仍是应用层密文。

本次请求的随机串经过 MD5 后生成 16 字节响应密钥，再以 AES-128-ECB 解密并移除 PKCS#7 填充。

```text
encrypted = Base64.decode(objRes)
response_key = MD5(random)
payload = AES-128-ECB-PKCS7-DECRYPT(
  encrypted,
  response_key
)
result = JSON.parse(payload)
```

### 消息索引分页

`queryMsgSession` 使用 `sessionTime` 作为时间游标。当前导出器每页请求 50 条索引；下一页沿当前页最早消息时间继续向前。

时间边界是包含式，邻页可能重复返回边界消息。导出器使用稳定 `message_id` 去重；只有服务端返回 `end = true`，该会话才被视为到达云端历史末尾。

```text
page = queryMsgSession(
  size=50,
  sessionTime=cursor
)
cursor = min(page.msgDetails[].msgTime)
complete = page.end
```

### 消息详情

消息索引只包含消息 ID 与消息时间。导出器将索引拆为每批 20 条，再调用 `queryRoamingDetail` 获取正文和发送人等详情。

```text
details = queryRoamingDetail(
  msgParams=batch(indexes, 20)
)
```

每批响应都核对请求 ID 与返回 ID。详情缺失、会话失败或未到达 `end = true` 时，导出状态标记为 `partial`。

### 流式输出

每个会话写入独立 NDJSON 文件，个人聊天与群聊分别保存。索引分页、详情批次和文件写入均为流式处理，每页完成后刷新磁盘。

每条规范化记录包含：

```text
conversation_type
conversation_id
conversation_title
sender_id
sender_name
sent_at
message_id
message_type
text
```

当前云端非文本消息不导出附件本体；记录保留 `message_type`，`text` 为空。查询/派生工具可在不改写原始九字段记录的前提下补充 `payload_status` 和规则标签。

### 授权边界

- 消息发送验证面向三个授权对象：私聊“陈明旺”、群聊“杂多”和私聊“刘玉琨”；刘玉琨同时作为入站样本来源。
- 发送使用客户端现有协议或 IPC，成功以 `SendMsgAck result:0` 为准。
- 认证材料在本地测试环境可查看，但不得提交到技术文档或 Git 仓库。
- 检查登录状态并记录 HTTP 401 的请求来源。
- 未确认的字段语义和协议分支不写成当前实现。
