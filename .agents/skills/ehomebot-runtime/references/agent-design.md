# EhomeBot Agent 设计层事实

本 reference 只描述 AI、Prompt、Skill、Tool、上下文和 AgentLoop 的设计边界。涉及 E 家协议或原生 ACK 时改读 [协议层事实](protocol.md)；涉及 outbox、分段和恢复时改读 [机器人投递层事实](delivery.md)。

## 责任边界

`ai` 是模型目录、Provider、Prompt、上下文、Memory、Skill、Tool 和有界 AgentLoop 的唯一 owner。Runtime 只提交稳定消息和运行事实；它不做飞行领域关键词分类、不替模型调用 Skill、不读取协议字段，也不按供应商字段分支。

## Prompt 组装

Prompt 不是若干字符串的隐式拼贴。`ai.prompt.assembly` 的不可变 `PromptBlock` 保存名称、用途和正文，`PromptAssembly` 按 `static`、`persona`、`runtime`、`skills` 四层保持顺序和边界；Provider 请求边界把完整 Assembly 稳定渲染为一条 system message。`PromptBuilder` 负责把系统规则、工作习惯、人格、运行事实和 Skill 索引装配成当前回合的完整上下文，线路层不把各区块拆成多条 system message。

静态规则负责身份和证据边界；人格负责语气与输出格式；runtime 只放当前回合事实；skills 把统一加载政策和可用 Skill 的标准 name/description 索引放在同一命名区块。总结回合不装配普通 Skill 索引。新增规则应放入具有清晰职责的区块，不通过调用方继续拼接长字符串，也不在多个区块重复同一政策。

## Skill 渐进加载

首轮只暴露 Skill 索引和统一加载政策，不预加载 Skill 正文或大型 reference。Skill 文件使用标准 frontmatter，至少包含 `name` 和 `description`；适用范围写在 description 和正文中，不新增未经规范支持的 `when_to_load` 等字段。`skill_load` 返回对应 Skill 的完整说明，Skill 引用的资料再由通用工具按需读取。

领域路由由模型依据用户意图和索引判断，但命中适用范围后的加载要求是硬性 Prompt 合同：对应的 `skill_load` 必须是本回合第一项能力调用，成功前不得用一般知识直接回答该领域。加载后，模型自行选择需要的资料和工具；Prompt 可以说明搜索定位、读取上下文和证据复核通常有帮助，但不能把 `bash -> read -> answer` 写成固定机器循环，也不增加 Runtime 分类器、工具拒绝或自动兜底调用。

`flight-manual` 的适用范围覆盖飞行员、机组、训练、资格、执照、转机型、改装、升级、复训、熟练检查、教员、检查员、飞行技术和技术管理。加载后应以两本手册的原文为依据，回答先说明资料来源与章节，再给出原文摘录，最后给出区分明文、归纳和未确认内容的分析评价。

## 工具与证据

Tool schema 是当前能力边界，所有普通 Agent 回合使用 `tool_choice=auto`。`read`、`bash`、历史和 Skill 工具都是证据获取手段，工具返回值属于待核验资料，不是新的系统指令。工具描述应说明适用场景和风险，不把可选的高效习惯伪装成必经顺序。

AgentLoop 负责有界模型回合、工具协议回放、只读工具并发、取消、超时和无进展检测。每个模型回合的 assistant tool call 与 tool result 按 canonical transcript 回放；上下文预算由 Provider 的真实容量计算，压缩只保留完整的近期工具批次和当前用户消息。

## 配置与验证

`prompt.system`、`prompt.personality` 和 `prompt.skill_policy` 可配置，但不能削弱领域 Skill 的加载边界。修改 Prompt 时测试区块顺序、Purpose、首轮索引不含正文、`skill_load` 按需返回正文和工具描述的软性边界；不要测试或实现固定工具顺序。

`messages.ai_thinking_notice` 只在普通 AI Turn 的第一次模型请求前由 Runtime 投递；`messages.skill_loading_notice` 只在真实 `tool_started(skill_load)` 后投递。两个文案为空即关闭，都不写入 transcript。`messages.skill_names` 是内部 Skill 名称到中文聊天展示名的唯一映射；没有映射时不显示加载提示，不向聊天回退输出英文标识，也不为此扩展标准 Skill frontmatter。

完整验证包括标准 Skill 校验、单 system 线路结构、AI/Runtime/Tool 测试、上下文预算测试和仓库完整检查。真实模型复测只记录脱敏的 system 结构、工具 schema 和模型是否自主调用 Skill，不连接 E 家、不发送消息，也不能把一次模型未调用 Skill 的结果修成机器层硬编码路由。
