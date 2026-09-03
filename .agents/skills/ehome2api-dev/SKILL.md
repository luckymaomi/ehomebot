---
name: ehome2api-dev
description: 维护 ehome2api 项目时使用。适用于修改实现、接口、数据、测试、事实文档、依赖、构建和运行配置，要求先确认事实，再完成实现、验证、文档同步与交付闭环。
---

# ehome2api Development

## 开始前

1. 阅读根目录 `AGENTS.md`、`spec.md` 和 `README.md`，并检查 Git 状态、目录结构、运行入口和验证入口。
2. 从当前任务入口追踪实现、状态、数据、错误和外部边界。
3. 区分已确认事实、owner 提供的待验证信息、推测、计划事项和已完成验证事项。
4. 默认采用快速模式直接完成任务；owner 启用专业模式后维护根目录 `plan.md`。

## 实现与测试

- 沿用仓库既有技术栈、命名、模块边界和本地辅助能力。
- 交付同步覆盖代码、文档、测试和配置，且以当前事实为唯一实现依据。
- 结构化数据使用结构化接口；错误类型服务于恢复策略；生成物由确定性命令重建。
- 测试保护稳定业务结果、权限边界和公共合同，并优先选择最能证明真实结果的一层。
- 当前事实更新时直接更新定义、消费者、持久结构、配置、测试、文档和生成物。

## 文档与验证

- 产品事实更新时同步 `spec.md`；使用方式更新时同步 `README.md`；协作规则更新时同步 `AGENTS.md` 和本 Skill。
- 快速模式运行贴近改动的短检查；专业模式按计划执行完整验证。
- 完整验证入口：
  - `python -X utf8 start.py --check`
  - `python -X utf8 scripts/sync_protocol_docs.py --check`
  - `python -X utf8 -m compileall -q src tests scripts start.py`
  - `python -X utf8 -m unittest discover -s tests -p 'test_*.py'`

## 交付

- 检查最终差异、文件清单和工作区状态，交付当前任务相关结果。
- owner 授权提交和推送后，提交信息使用简体中文并说明改动。
- 真实凭据和聊天正文不提交到 Git 仓库。
