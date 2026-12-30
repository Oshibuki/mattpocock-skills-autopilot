# AGENTS.md（本仓库开发指南）

本文件面向在本仓库里工作的编码 Agent 与维护者。用户项目的运行规则在
`skills/autopilot/SKILL.md` 与 `references/`；这里是**开发 AMPS 本身**的约定。

## 开发规范

- **TDD**：先写失败测试，再实现，最后运行测试。本仓库使用标准库 `unittest`，不引入第三方依赖。
- **代码注释用英文**；面向人的文档（README、DESIGN、CHANGELOG、adapters、本文件）用中文；
  面向 Agent 的 `skills/*/SKILL.md` 与 `references/*.md` 用英文（与上游 skill 生态一致）。
- **命名**：Python 遵循 snake_case / UPPER_SNAKE_CASE；CLI 参数 kebab-case；状态值 UPPER_SNAKE 或小写枚举
  以已有代码为准（阶段/票状态大写，决策/失败类型小写）。
- **不修改 `vendor/mattpocock-skills/`**：它是上游 1.3.2 的未修改副本。需要调整行为时改适配层或 runtime，
  或在 `references/` 里说明。升级上游 = 整体替换 vendor 目录 + 跑 `scripts/validate_skills.py`。
- **提交粒度**：一个提交只做一件事；提交信息用中文或英文均可，但需说明动机与测试结果。
- **错误处理**：业务错误使用 `runtime/errors.py` 中的错误类型（带稳定 `code` 与 `details`），CLI 统一
  退出码 2 并打印 `error [code]: message`；不要在库代码里 `sys.exit`。
- **状态写入**：任何对 `.amps/` 的读-改-写都必须位于 `ws.lock()` 事务内，并通过 `util.atomic_write_*` 落盘；
  新命令需在 `loop.py` 注册并在 `api.py` 提供加角色检查的方法。

## 常用命令

```bash
python3 -m unittest discover -s tests -t .      # 全部测试
python3 -m unittest tests.unit.test_budget       # 单个模块
python3 scripts/test_workflow.py                 # 端到端冒烟
python3 scripts/validate_skills.py               # 校验 skill 包与 registry
python3 scripts/validate_state.py <项目目录>      # 校验某项目的 .amps/
bash scripts/install.sh --harness claude-code --target /tmp/skills --bin-dir /tmp/bin --dry-run
```

## 目录职责

- `runtime/`：确定性控制面。新增逻辑前先确定它属于哪个模块（状态机、任务图、权限、预算、证据、
  上下文、恢复、worktree、digest），避免把所有逻辑塞进 `api.py`；`api.py` 只做锁、角色、参数外形与编排。
- `schemas/`：任何新增持久化字段都必须同步更新对应 JSON Schema；`validate_object` 使用单对象 schema，
  `additionalProperties: false` 是防止状态注入的第一道防线（例如 `state.json` 不允许授权字段）。
- `skills/`：`autopilot` 是编排，`auto-*` 是阶段适配。新增适配必须登记 `skills/registry.json`，
  并在 `runtime/router.py` 的 `PHASE_ADAPTERS` / `ROUTE_SKILLS` 中引用存在的上游 skill。
- `references/`：Agent 行为契约。改了权限、失败、恢复规则时同步更新对应参考文档。
- `adapters/`：Harness 接入说明与配置片段；修改权限边界相关命令列表时同步这里与 `README.md`。
- `tests/`：`unit`（纯逻辑）、`integration`（完整流程 + CLI + 安装）、`recovery`（恢复）、
  `safety`（故障注入/越权/并发）、`scenarios`（多 Agent/授权/L0 场景）。`tests/helpers.py` 提供
  `RuntimeTestCase` 与 `reach_build` / `complete_ticket` / `reach_integrate` 等构造器。

## 改动检查清单

1. 新行为有测试覆盖（失败路径也测）。
2. `python3 -m unittest discover -s tests -t .` 全绿。
3. `python3 scripts/validate_skills.py` 通过。
4. 如改了 CLI 命令/输出：`README.md` 命令表与 `skills/autopilot/SKILL.md` 的指引一致。
5. 如改了人类/Agent 边界：`references/autonomy-levels.md`、`references/human-gates.md`、`adapters/*` 同步。
6. 不引入第三方运行依赖；Python 3.9+ 兼容（不要使用 `match`、`X | Y` 类型标注等 3.10+ 语法）。
7. 不提交 `.amps/`、`__pycache__/`、临时文件。
