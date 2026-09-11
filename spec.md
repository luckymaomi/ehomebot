# EhomeBot 当前产品事实

AI 开关事实：`ai_enabled` 只控制普通 AI 回复和依赖模型生成的历史总结；关闭后菜单、万能查询、历史统计、娱乐关键词以及状态、停止、清空仍然直接执行。该开关在启动时读取，修改设置后重启 Runtime 生效。

当前万能查询还支持 `查 技术等级 姓名` 与 `查 运行资格 姓名`：两条命令均通过姓名映射员工号后调用 csn2api 云端接口，结果只保留有值字段并压缩为紧凑单行。

固定命令 `统计 航线检查` 使用本机 csn2api 训练安排应用，先发送截止日期和默认范围，再按 11 个展示类型逐条发送周、月、年度人次与通过率；“航线一检”在查询层合并三个底层科目。训练安排服务地址和轮询参数由 `[training_arrangement]` 配置。

万能查询新增 `年度统计 姓名 YYYY` 和 `飞了多少班 姓名 YYYY/M[-YYYY/M]`。前者调用飞行经历统计 operation，按固定字段输出年度汇总；后者先查询日期范围汇总，再逐自然月读取航班明细，按日期、航班号和航段合并起飞、巡航、着陆等阶段后输出班数与明细。

娱乐 Provider 的网络请求超时由 `[entertainment].timeout_seconds` 控制，默认 60 秒，以覆盖“历史上的今天”等响应较慢的接口。

## 产品

EhomeBot 运行于 owner 授权的 Windows 本机环境。根目录 `main.py` 是机器人产品入口，负责启动机器人并挂载 Agent 历史查询、总结和导出能力；根目录 `nanhang_history.py` 是不启动 Agent 的独立历史查询与 Excel 兜底入口。版本为 `0.0.1`，当前适配南航 E 家 `eIMSetupWindows_8.16.020`。

EhomeBot 的主链路为：

```text
E 家消息事件
-> MessageEvent
-> PolicyEngine / KeywordRouter
-> Conversation / HistoryProvider
-> AIService / AgentLoop / ToolRegistry
-> DeliveryQueue
-> EimOutboundSender
-> SendMsgAck result:0
```

## 目录职责

`src/` 直接按职责组织代码：

| 目录 | 事实 owner |
| --- | --- |
| `core/` | 稳定合同、会话状态、活动回复 Turn 和 Runtime 编排 |
| `channels/inbound/` | MSGNOTICE 到统一消息的字段映射 |
| `channels/outbound/` | SENDMSG 映射、自动投递关联和原生发送 |
| `channels/eim/` | 客户端检测、授权路由、常驻 Frida 收发会话和精确 ACK 核验 |
| `history/` | 云端历史 Provider、认证、筛选、导出、群聊榜、防撤回恢复和 Agent 历史工具合同；根目录独立入口负责兜底查询和 Excel 导出 |
| `universal_query/` | csn2api 云端万能查询客户端、命令解析、机器人操作目录、按领域工作流和结果格式化；不复制 csn2api 的 HTTP 请求目录 |
| `ai/` | 模型目录、Provider、提示词、直接聊天上下文、Memory、Skill、Tool 和 Agent Loop |
| `policy/` | 白名单、群聊 @ 规则、AI 开关、关键词和固定命令 |
| `delivery/` | SQLite outbox、分段、幂等、ACK、重试和恢复 |
| `features/` | 独立的确定性内容功能、外部内容源解析和娱乐功能注册表 |
| `observability/` | 完整本机事件日志和运行状态 |
| `app/` | 配置装配、账号工作区、生命周期、终端和 CLI |

包级 `__init__.py` 只声明包。模块通过 `core/contracts.py` 的稳定数据合同或明确 Protocol 通信。

## 消息合同

`MessageEvent` 使用 `direction` 和 `origin` 明确消息来源：

| direction | origin | 语义 | 行为 |
| --- | --- | --- | --- |
| `inbound` | `remote` | 对方发给当前账号 | 进入白名单、群聊规则、关键词和 AI 链路 |
| `outbound` | `operator` | 当前账号从电脑端或手机端手动发送 | 白名单通过后，仅精确命令和内置娱乐关键词触发 |
| `outbound` | `automation` | 机器人自动投递 | 展示发送和 ACK 状态 |

个人会话键为 `personal:<联系人ID>`，群会话键为 `group:<群会话ID>`。入站幂等键由会话键和消息 ID 组成。每个会话持有独立锁、短期 Memory、上下文和活动 Turn。

固定命令为 `菜单`、`状态`、`停止`、`清空`、`总结 X天`、`总结 全部`、`龙王统计` 和 `潜水统计`。四个基础命令按整条消息精确匹配，不再接受 `/help`、`/status`、`/stop` 或 `/clear`；总结命令名后必须有空格和参数。总结天数范围为 1 到 180 天。两个统计命令仅支持群聊，按 `history.group_stats_days`（默认 7 天，范围 1 到 180 天）实时读取当前群全部云端分页并按发送人 ID 聚合；龙王榜按条数降序、潜水榜按条数升序稳定输出 Top 10，排除触发命令和 `message_type = 50` 撤回控制记录。潜水榜只覆盖窗口内至少发过一条消息的人。`停止` 直接设置当前活动 Turn 的取消信号；模型、工具、回复生成和入队边界都会检查该信号。

`状态` 只返回“模型服务：可用”或对应不可用状态，不回显供应商、模型名称、端点或密钥相关标识。

## 策略与上下文

白名单按当前账号保存在 `personal` 和 `groups` 两组。白名单私聊和群聊的普通 AI 都只接受“问 内容”，本人 `outbound + operator` 与对方 `inbound + remote` 均适用，进入模型前剥离“问”前缀；不带该前缀的普通消息只记录为未触发，群聊不要求 @ 当前账号。龙王统计、潜水统计和既有固定关键词无需“问”。通过白名单的普通远端消息同时同步到当前账号个人会话，供自己查看；撤回控制事件由防撤回专用分支消费，不作为普通正文同步或交给 AI。未白名单会话不会同步。关键词优先于 AI，`ai_enabled` 控制普通 AI 回复。

内置娱乐关键词使用整条消息精确匹配，带参数的命令只接受关键词后由空白分隔的一个参数。舔狗日记接受“舔狗日记”“舔狗”“舔我”，倒数日只接受“倒数日”，疯狂星期四接受“疯狂星期四”“疯狂星期4”“肯德基”“KFC”“kfc”，“吃什么”“今日新闻”“历史上的今天”均只接受精确关键词；“热榜”返回平台列表，“热榜 平台名”返回对应榜单；“运势”返回可查询星座，“运势 星座”返回当日运势。`features/content.py` 只定义内容 Provider 合同和统一错误；各 Provider 模块分别拥有自己的公开接口、响应解析和错误语义；`features/registry.py` 只负责 route、有序别名、显示名称、参数前缀和 Provider 注册，同一功能的全部别名只指向一个 Provider。新增娱乐功能时新增独立模块并注册，不向现有模块添加跨接口分支。

舔狗日记使用 `https://v2.xxapi.cn/api/dog`，接受 `code=200` 的 JSON `data` 字符串；倒数日接口使用 `code=200`，真实 `data` 为字符串数组，同时兼容接口文档声明的字符串；疯狂星期四正文来自 `text`，接受已实测的 `code=200` 和接口文档声明的 `0/1` 成功码；“吃什么”使用 `https://api.pearapi.ai/api/today/food.php`，接受 `code=200` 的 JSON `food` 字符串。今日新闻使用 `https://api.pearapi.ai/api/60s/` 的 `code=200` JSON `data` 字符串列表；历史上的今天使用 `https://api.pearapi.ai/api/lsjt/` 的 UTF-8 纯文本；热榜使用 `https://api.pearapi.ai/api/dailyhot/`，无参数读取 `data.platforms`，平台参数读取列表、`title`、`type` 与 `total`；星座运势使用 `https://api.pearapi.ai/api/xzys/` 的 `xz` 参数及 `data` 中的综合、爱情、事业、财运、健康、幸运色、幸运数字和速配星座字段。网络、JSON、状态和内容错误返回对应功能的友好提示，不转交 AI 猜测。

`settings.toml` 的 `[ai].execution_mode` 声明唯一执行方式：`agent` 按 Provider 的真实容量预算构造 canonical transcript，由 AgentLoop 使用 Skill 和 Tool；`direct_chat` 不运行 AgentLoop、不注入运行事实、Skill 或 Tool，每次请求只保留当前用户消息，回复后不读取或写入 transcript。普通对话中的历史工具证据只在 Agent 自主调用后进入 transcript；固定总结命令由 Runtime 机械读取明确范围内的所有云端分页。完整证据能放入当前模型输入容量时，只在独立的临时摘要回合请求模型一次；放不下时按连续时间范围切成实际可容纳的段，每段不携带前段摘要、也不做最终合并。原始历史和摘要不写入真实会话 transcript。首轮不自动注入 E 家原始历史。每个会话的 transcript、上下文和工作锁均以 `ConversationKey` 隔离。

## AI 与历史

资质别名 `CAP` 展开为全部机长、返聘机长和飞行教员技术等级，`FO` 展开为全部副驾驶技术等级；两者均参与后续资质并集、差集和去重。

万能查询是独立的确定性 Runtime 子功能，唯一业务数据源为本机 csn2api 的云端万能查询接口，不读取本地历史导出文件。命令 `查 飞行经历`、`查 背景`、`查 资质`、`查 CAAC 注册人员` 和 `锁班` 在 AI 前解析。EhomeBot 不修改 csn2api 的 `/sessions`、`/operations`、`/options`、`/executions` 协议；机器人只在 `universal_query/catalog.py` 维护自然语言命令到稳定 operation ID 的路由和员工号字段映射，HTTP 会话与轮询仍由 `client.py` 统一负责。飞行经历、背景、技术等级、运行资格和 CAAC 命令共享目录路由；资质集合运算由 `qualification_workflow.py` 独立负责；锁班动态选项、提交和通过两步状态机由 `lock_workflow.py` 独立负责；`service.py` 只负责解析后的编排、会话检查和回复结果交给 Runtime。查询职责按三层归属：`catalog.py` 负责“机器人命令属于哪个系统、调用哪个云端 operation”，`client.py` 负责“会话、HTTP 和渐进任务轮询”，领域 workflow 负责“跨 operation 的集合运算或状态机”；Runtime 只负责开关和投递。有效凭据不单独发送进度消息；会话检查返回 csn2api 的脱敏 `identity.name` 时，将服务操作者附在真实查询结果末尾，缺少身份时不显示操作者。飞行门户、CAAC、OA 和 SOC 使用各自的系统标签，未来增加功能时仍沿用同一规则。未来增加功能时，优先在 csn2api 的 Catalog/adapter 中登记真实业务 operation，再在机器人侧增加对应命令解析、目录条目、领域工作流或格式化器，不把底层请求 URL、Cookie 或协议字段复制到 EhomeBot。

资质命令支持任意大写字母数字代码组成的左结合表达式，`+` 为并集、`-` 为差集，例如 `查 资质 CAP+RAMA-RWAS`；每个代码独立查询云端后按姓名去重，减法右侧集合人数大于当前集合时拒绝执行并说明原因。单一资质和表达式结果统一先输出“总计X人”，再按查询顺序输出姓名。`CAP` 是 csn2api 提供的技术等级友好别名，会展开为门户当前 13 项机长、返聘机长和飞行教员等级，随后与其他代码同样参与集合运算。每次执行先从 csn2api `/sessions` 确认对应 `flight-portal` 或 `caac-fsop` 会话为 ready；有效凭据不单独发送进度消息，若会话身份存在则把服务操作者附在真实结果末尾；未 ready 时只返回重新载入提示，不执行查询。飞行经历按云端 `tables` 全量保留并分段；背景信息过滤空字段、不添加行序号，并折叠所有空白为一个连续段落；资质默认机型 777，并查询 ZAIZHI、WAIBU、TUIXIU、LIZHI 四种人员状态，通过门户原生人员清单导出读取全部数据行后只按顺序输出去重姓名；CAAC 只返回 `summary.total` 的数字。飞行经历、背景和具体锁班命令使用姓名，Runtime 通过启动时由根目录 `机组花名册.xlsx` 生成的私有 `.ehomebot/crew_roster.json` 精确解析员工号；姓名不存在或重名时不调用云端。花名册同步也可手动运行 `python -X utf8 scripts/sync_crew_roster.py`，本地文件只承担输入映射，不覆盖云端业务事实。单独发送“锁班”把当前动态类型压成不含内部代码的单行编号名称；具体锁班必须精确匹配当前云端类型、姓名和日期，备注可省略，省略时由 csn2api 使用当前门户录入页的动态默认原因。Runtime 先调用提交并只在云端状态为待审批时继续第二步；第一步冲突或失败时立即返回该结果，第二步失败时只返回失败原因，两步都成功时只返回最终锁班成功结果。成功、冲突和部分失败的最终结果均在末尾显示实际备注，不展示内部类型代码或记录 ID。EhomeBot 不保存 Cookie，锁班写操作继续由 csn2api 原有适配器和共享协议执行。万能查询由 `[features].universal_query_enabled` 控制，默认 `true`，手动设为 `false` 时保留命令识别但返回关闭提示。所有明确的“XX服务暂时不可用”用户提示统一追加“发送‘菜单’查看所有功能”。

CAAC 详情命令使用同一 `caac-pilot-export.pilot-detail` 云端工作流：`查 CAAC 语言 姓名` 只输出详情中的“执照备注”，由英语/汉语语言等级、无线电通信资格、有效期和 `licenseLimit` 原文组成；`查 CAAC 机长航线 姓名` 只输出 `jzhxinfos` 详情表中的检查航段、检查员、检查日期、到期日期和检查状态，不暴露内部检查记录 ID。CAAC 返回的毫秒时间戳统一转换为北京时间日期。两条命令均按 CAAC 姓名精确归属，执行前检查 `caac-fsop` 会话，不读取本地导出文件。

Runtime 功能开关位于 `settings.toml` 的 `[features]`：`history_enabled` 默认 `false`，控制机器人内置的历史总结、龙王榜和潜水榜；`universal_query_enabled` 默认 `true`，控制万能查询；`entertainment_enabled` 默认 `true`，控制内置娱乐 Provider；`anti_recall_enabled` 默认 `true`，控制云端防撤回。关闭时命令和菜单仍可识别并返回对应的关闭提示，不执行对应的云端查询；根目录 `nanhang_history.py` 独立历史入口不受 Runtime 开关限制。

`AIService` 按模型目录选择 Provider，默认使用无需 API Key 的讯飞星火 Lite（PearAPI `xfai`）；也支持 SiliconFlow、智谱和 DeepSeek。`[ai].execution_mode` 只接受 `direct_chat` 与 `agent`，初始化配置默认前者。讯飞端点使用单一 GET `message` 参数，Provider 负责投影稳定 system 层和 canonical transcript；其无 `message` 的 `code=203` 响应用作不产生模型调用的启动健康检查。该端点不支持函数调用，Provider 只投影既有工具结果且不伪造 ToolCall。过长上下文可能被该 GET 服务拒绝；当前 Runtime 将模型 HTTP、网络、响应和上下文错误统一投影为不含 Provider 或 HTTP 细节的友好提示，不在本轮拆分或截断上下文。模型端点、供应商字段和模型名称由 AI 模块持有；Runtime 只提交 `AIRequest`。

出站文案由 `messages.ai_reply_prefix` 控制普通 AI 回复的可选前缀。`messages.ai_thinking_notice` 控制普通 AI Turn 在第一次模型请求前发送的回执，`messages.skill_loading_notice` 和 `messages.skill_names` 控制真实调用 `skill_load` 时发送的中文资料能力提示；三个文案设置为空即关闭对应显示。前缀和进度提示都只在 Runtime 投递边界处理，不写入模型上下文，也不影响命令、总结或娱乐回复。未配置中文展示名的 Skill 不发送加载提示，不能向聊天使用者回退显示内部英文标识。`prompt.personality` 控制 AI 的人格、语气和输出格式，默认要求称呼用户为“大王”、温和、专业、自然并使用纯文本；Runtime 不改写模型返回内容，模型输出的 Markdown 会按原文投递。

普通对话的 `AgentLoop` 仅在 `[ai].execution_mode = "agent"` 时执行有界的模型与工具循环。普通 Agent 对话中，模型拥有回复内容和工具调用的决策权，所有模型回合使用 `tool_choice=auto`，并完整暴露已注册 Tool schema；Prompt 由命名的 `PromptBlock` 按 static、persona、runtime、skills 层组装，在 Provider 请求边界稳定渲染为一条完整 system message。`direct_chat` 只组装 static 与 persona 两层，并使用空 Tool schema。Skill 路由政策与标准 name/description 索引位于同一个 skills 区块，正文按需通过 `skill_load` 获取；当用户问题命中某项 Skill 的适用范围时，模型必须先加载对应 Skill，但加载后使用哪些资料和工具由模型根据任务决定，不规定固定的搜索、读取或回答顺序。`history_query` 按当前会话、时间范围和发送人查询统一历史，并排除触发总结的命令消息。固定历史总结机械读取对应范围的全部分页并按消息 ID 去重，程序记录页数、记录数、最早/最晚时间和服务端结束状态；若必须分段，每个无 Tool、无 Skill 的独立临时模型回合返回后立即投递一条消息，绝不把多个模型结果拼接或再次交给模型合并。程序生成的回复外壳包含实际时间范围与记录数，模型只决定对应证据的总结表达。`prompt.system` 和 `prompt.personality` 明确要求绝对禁止输出 Markdown 格式，但 Runtime 不删除、改写或清洗模型返回内容。知识库、更多 Skill、更多 Tool 和复杂 Agent 能力通过现有注册接口扩展。

历史总结和普通 AI 的默认提示词都要求输出详细、具体、温和而专业的纯文本段落，保留关键人物、事件、时间、决定、原因、结果和待办等重要细节，不使用 Markdown、标题、列表、编号或分段；这是模型约束，不做投递后清洗。

历史正文、消息类型、附件标识和撤回关系以 E 家云端漫游历史为事实源；本地 SQLite/WAL 一致快照只负责账号、会话、发送人路由、候选定位和对账，实时 MSGNOTICE 只负责及时触发。云端当前最多查询约 180 天。原始导出固定九字段：

`conversation_type`、`conversation_id`、`conversation_title`、`sender_id`、`sender_name`、`sent_at`、`message_id`、`message_type`、`text`。

`message_type` 保留云端 `cmsgType`。文本 `0` 的 `text` 为普通字符串；图片 `1`、语音 `2`、视频 `4`、撤回 `50`、引用 `61` 和合并转发 `64` 的 `text` 为紧凑 JSON，保存已确认的文件名、`file_token`、大小或时长、回复正文、标题、摘要和撤回源关系。撤回记录的 `dwSrcMsgId` 已真实确认指向原消息，撤回后云端仍可回查原类型和正文；找不到源索引时只保留源 ID。引用和合并转发的云端详情尚无源消息 ID，其加密 `.txt` 资源下载/解密未闭合，只导出已确认元数据。当前机器人原生发送仅闭合文本，接收与历史可解析附件不代表附件发送已实现。

`[features].anti_recall_enabled` 默认 `true`。手动设为 `false` 时关闭；开启后，白名单个人与群聊中对方的 `inbound + remote` 及本人桌面手动发送或跨设备同步的 `outbound + operator` 类型 `50` 实时事件都会触发云端最新页短时有界重试，便于本人直接撤回消息验收；`outbound + automation` 始终排除。处理时优先按事件消息 ID 匹配撤回详情，未命中时只在同撤回者且 120 秒邻近范围内匹配。源消息不在最新页时，按 `srcMsgId` 继续检索最近一天的云端分页。取得原文后只在原会话发送一条防撤回提示，文案由 `[messages].anti_recall_notice` 配置，支持 `{sender}` 和 `{source_text}`；不请求额外内容接口或发送第二条消息。原发送人取云端源详情的 `source_sender_id` 并按目录补全名称；查询失败或未找到原文时不虚构原文。该链路不读取本地历史导出文件或本地消息正文。

Agent 通过 `history_query` 和 `history_export` 使用当前会话历史。根目录 `nanhang_history.py` 是独立的历史查询与 Excel 导出入口：交互模式先展示个人/群聊会话名单，按 Enter 确认并生成会话目录 Excel；填写日期后重新读取并展示匹配名单，最后按 Enter 确认导出。非交互模式必须显式提供 `--plan`，不会静默全量导出。它不启动 Agent，也不依赖机器人 Runtime。两套入口共享当前 E 家登录会话的认证和协议 Provider，但拥有独立的产品生命周期。

## 投递

`DeliveryQueue` 使用当前账号的 `runtime.sqlite3` 保存入站幂等状态和出站 outbox。普通 AI 前置回执和真实 Skill 加载提示与最终回复使用同一队列及确定性来源键，但不计入最终回复合同；发送失败不阻断模型继续工作。长回复按段落、句末标点和空白边界分段，找不到语义边界时才使用字符上限；发送失败按指数退避重试；达到次数上限后记录失败；进程重启时将中断于 `sending` 的记录恢复为 `queued`。

`EimSession` 在机器人生命周期内只附加并加载一次客户端脚本；`EimOutboundSender` 把投递请求交给该会话，通过 `WM_NULL` 唤醒已捕获的客户端消息泵，并在客户端原线程调用原生 `command=61`。生产发送不创建独立进程、不重复附加，也不固定等待 5 秒。账号、会话路由和桌面消息 ID 状态在启动时完成一次只读快照预热，运行中由 SENDMSG 事件持续更新桌面 ID 高水位；手机同步 ID 只用于去重和因果记录，不混入桌面发送序列。每条消息只有同时唯一取得目标消息 ID 的 `buildSendMsgReq` 和 `SendMsgAck result:0` 才成功。

白名单远端消息会额外生成一条 `EHOMEBOT 消息同步：` 纯文本通知，包含会话（群聊时）、发送者姓名、北京时间和正文，目标固定为当前登录账号的个人会话。渠道层优先从个人通讯录或群成员昵称补全发送者姓名，找不到时才显示发送人 ID。同步使用 `mirror:<原会话>:<消息 ID>` 作为来源键，经同一 DeliveryQueue 和原生发送器投递；本人出站、自动出站和同步目标自身不会再次同步。

## 账号与生命周期

`.ehomebot/` 是唯一应用数据目录：

```text
.ehomebot/
├─ settings.toml
├─ models.toml
├─ accounts/<账号ID>/
│  ├─ profile.json
│  ├─ allowlist.toml
│  ├─ runtime.sqlite3
│  └─ sessions/<EIM会话ID>/cloud-authentication.json
└─ logs/

根目录 `config/` 保存首次运行复制到 `.ehomebot/` 或账号工作区的初始化模板；它不保存运行数据。
```

当前登录的 E 家账号同时是机器人身份。启动时先检测唯一的 `eIM.exe` 进程和版本，再读取当前账号名称、账号 ID 和会话目录，随后绑定持久账号工作区。窗口关闭、最小化、标题为空或通用标题不会单独视为退出；只有明确登录页、账号快照、Frida 或协议会话不可用才构成运行门禁。每个 EIM 进程生命周期以 PID 和启动时间派生隔离的认证目录，账号工作区的白名单、投递队列和上下文数据库不会随登录会话重建。应用创建唯一 `EimSession`，一次安装 MSGNOTICE、SENDMSG 和原线程分派能力；收发通道 ready 后执行当前模型的认证端点检查，全部通过才订阅 Runtime 和恢复 outbox。启动前可选择清除遗留 outbox。退出登录、账号变化、客户端 PID 变化、Frida detach、脚本错误或终端停止只记录一个终止原因；关闭时先取消活动 Turn 并停止接收新消息，等待已经进入 Runtime 的任务和 ACK 有界收口，再卸载唯一客户端会话，未发送 outbox 保留到下次恢复。

E 家客户端和常驻会话的首次检测自动执行。客户端未登录、版本不符、账号识别失败、attach 失败或 ready 超时时，程序只在失败分支提示“按 Enter 重新检测，输入 Q 退出”；每次重试重新读取客户端状态并创建新的 `EimSession`，不复用失败会话。正常检测通过后不等待回车。

产品会话范围只由当前账号工作区的 `allowlist.toml` 控制，不按联系人或群聊名称硬编码。消息会话和 AI 检查完成后，启动末尾以单行横向概览显示实际 `enabled = true` 的私聊和群聊名称，条目以空格分隔，名称为空时显示会话 ID，随后明确显示“所有功能均正常，可以开始使用”或 AI 不可用但其余功能正常的结论。白名单私聊和群聊的普通 AI 文本必须以“问 内容”发送；群聊中的龙王统计、潜水统计、万能查询和固定关键词（内置娱乐路由及 `features.keywords`）优先直接回复且不要求“问”。防撤回复用同一白名单且默认开启，可独立关闭。真机验收由 owner 在真实客户端界面人工完成，离线测试不替代真实 ACK 或现场使用体验。

终端使用 `pyfiglet` 的粗体 `EhomeBot` 字标；TTY 环境使用 Rich/ANSI 颜色，其他环境输出纯文本。终端呈现账号、连接、收发消息、AI 处理、工具结果、生成回复、ACK、重试、失败和停止事件。

Runtime 活动使用唯一的 `RuntimeEvent` 事实链。`AgentLoop` 在真实 Provider 请求前后发布 `model_wait_started/model_wait_finished`，完成事件记录真实单调时钟耗时；在真实工具执行前后发布 `tool_started/tool_finished/tool_failed`，其中开始事件携带本次调用参数；固定历史总结的每个已读取分页另发布 `history_page_read`。Runtime 的处理、回复、投递和取消事件也进入同一链路。`EventLogger` 和 `ConsolePresenter` 都是该链路的投影；BotRuntime 只把真实 `tool_started(skill_load)` 投影为可选聊天提示，不从 observability 反向发送。终端的“正在思考中”和可选聊天回执都只表示真实模型请求即将开始或正在等待，不生成或伪造模型思维内容；模型返回显示实际耗时，历史工具显示每页/累计记录、时间范围和最终服务端结束状态，不输出原始参数 JSON。

## E 家适配事实

- 实时个人和群聊入站来源为 `eIMCommon.dll!MSGNOTICE::ntoh` 返回后的 `0x758` 结构体，已用真实个人和群聊文本完成字段对账。
- 同账号手机私聊和群聊发送会分别同步为原始 `MSGNOTICE sessionType=3/4`。渠道层核验 `senderID`、`receiverID` 和 `senderRoleID` 均为当前账号后，将私聊的 `receiverRoleID` 或群聊的固定 `sessionID` 规范化为会话键，并映射为 `outbound + operator`。
- 手机同步事件不会推进桌面 SENDMSG 消息 ID 高水位；两类设备序列分别维护，避免跨设备 ID 数值族阻塞发送。原始视频类型 `4` 落库为视频类型 `3`，该协议差异不泄漏为 Runtime 会话语义。
- 本人手动出站来源为 `eIMCommon.dll!SENDMSG::ParseJson` 返回后的 SENDMSG 结构体，统一监听器将其映射为 `outbound + operator`。
- 自动投递在发送前登记会话和正文摘要；匹配的 SENDMSG 事件映射为 `outbound + automation`。
- 原生发送路径为客户端原线程分派器、`command=61`、SENDMSG、IM AES、Qt socket 和 `WSASend`。
- 入站、本人出站观察和自动出站分派共享一个常驻 Frida 脚本；生产发送路径不调用 `listener.py` 或 `protocol.py` 子进程。
- 原生发送已通过受控测试对象的真实验收，每条消息均取得精确 `SendMsgAck result:0`；测试目标限定仅用于控制验收写入，不参与产品路由。
- 已在受控私聊测试会话真实验证本人状态命令的完整 Runtime 链路：终端依次显示本人命令、生成回复、自动发送和唯一 `SendMsgAck result:0`，自动发送未再次触发 Runtime，停止机器人后客户端继续在线响应。
- 已在受控私聊测试会话使用 SiliconFlow 完整验证帮助、普通本人消息、舔狗日记、3/30/100 天与全部历史总结、状态、清理和空闲停止；历史查询工具调用 4 次，客户端结束后正常响应。
- 常驻传输连续发送两条真实消息时只发生一次 attach/load；两条消息分别在 `0.266s` 和 `0.219s` 内取得唯一 builder、唯一成功 ACK 和 `outbound + automation` 回显，验收结束后客户端继续正常响应。
- 长文本自动投递关联窗口经 165 字真实消息复测，监听回显为 `outbound + automation` 并取得 `SendMsgAck result:0`。
- 客户端结构体偏移、Frida、SQLite 路径和原生脚本只存在于 E 家渠道或历史适配器。

## 生成文档与安全

`scripts/sync_protocol_docs.py` 动态扫描 `.agents/skills/*/SKILL.md` 和每个 Skill 的 `references/**/*.md`，按路径稳定排序生成 `docs/eim-dev.md`，并同步生成根目录静态首页。新增符合合同的 Skill 会自动进入完整开发文档。

本机终端和 `.ehomebot/logs/` 保留完整消息、工具结果与处理状态，方便现场排查。真实模型密钥、账号资料、白名单、运行数据库、日志、聊天正文、抓包、内存快照和 `research-output/` 由 Git 忽略。提交前检查暂存区，确保这些数据没有进入版本控制。
