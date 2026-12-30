# AMPS — Autonomous Matt Pocock Skills

> Skills 是能力插件，Runtime 是执行控制器，Agent 是决策引擎，人类是目标和权限的所有者。

**当前状态：AMPS v1.1.0：完成主要信任与可靠性加固，进入真实 Harness 和长时间无人值守验收阶段。**

AMPS 把 Matt Pocock 那套写给“人”用的工程 skills，变成一套**可以在无人盯守时可靠运行**的
自主工程系统：原版 skills 保留原名与原正文作为方法论层，一个零第三方依赖的 Python
runtime（`amps` CLI）负责阶段、任务图、决策账本、人类队列、证据与权限，Agent 只做判断与执行。

本仓库实现了评审意见中的全部三个里程碑：

| 里程碑 | 内容 | 状态 |
| --- | --- | --- |
| v0.1 | Autopilot + 决策协议 + 异步 Human Queue | 已实现 |
| v0.2 | Runtime + 可执行状态机 + 持久化 + 故障恢复 | 已实现 |
| v1.0 | 多 Agent + Worktree 隔离 + 独立 Review + Harness Adapters + 五层验收 | 已实现 |
| v1.1 | Trust & Reliability Hardening：可信身份、fail-closed 权限、证据生命周期、Runtime 执行证据与 Git 版本绑定 | 已实现 |

## 设计原则

1. **Skills-first**：工程方法论来自原版 Matt Pocock skills（`vendor/mattpocock-skills/`，39 个，未修改）。
   适配层（`skills/auto-*`）只定义“何时自动调用、产物写到哪里、结果如何记账”，不重写方法论。
2. **Runtime-controlled**：阶段门禁、状态合法性、依赖、循环预算、证据链、权限闸门由确定性代码检查。
3. **Agent-driven**：下一阶段做什么、方案如何取舍、失败后换什么策略，由 Agent 判断。
4. **Human-governed**：目标、自治等级、授权、人类决策与不可逆操作归人类；Agent 不能自授权。
5. **Evidence-based**：完成依赖 Runtime 亲自执行、签名且绑定代码版本的测试证据与独立评审；
   Agent 自报的 `evidence add` 只能作为诊断记录，不能让票 DONE。
6. **Context-resilient**：租约、handoff、resume、原子写、审计日志与恢复命令支撑跨上下文、跨会话运行。

## 快速开始

要求：Python 3.9+（无第三方依赖），`git`（仅 worktree 功能需要）。

```bash
# 1. 安装：复制 skills 到 Harness，生成 amps / amps-agent 包装脚本，并一键合并权限配置
scripts/install.sh --harness claude-code --apply-config --project /path/to/your-project
# harness 可选 claude-code | codex | cursor | gemini | openhands | opencode | all；--target / --bin-dir 可覆盖路径
# --apply-config 把权限层片段合并进项目/用户配置（记录在 <project>/.amps/harness-config.json）
# 卸载配置（只撤销自己加的内容）：scripts/install.sh --harness claude-code --uninstall-config --project /path/to/your-project
# 安装后也可用 `amps --project <项目> harness status|apply|uninstall [--harness H]` 管理；--dry-run 可预览

# 2. 在项目里启动一个 run（人类命令）
#    安装器已生成一次性 ~/.amps/install.code（0600）；amps init 校验并立即消费它，
#    然后创建 .amps/trust/（0700）与 HMAC key / 人类凭据（0600）
cd /path/to/your-project
amps init --goal "为 CSV 导出接口加上仅导出活跃行的能力"
eval "$(amps identity env)"  # 人类终端导出 AMPS_HUMAN_TOKEN；此后所有人类命令需要它
amps advance                 # INIT -> CLASSIFY
amps classify --kind feature # research | bug | feature | refactor | large_project
amps advance                 # -> CLARIFY
amps route                   # 查看每个阶段要用哪些适配器与上游 skill

# 3. 注册 agent 并签发可信身份（建议 coordinator / builder / reviewer 分离）
amps agent register --id coord-1 --role coordinator
amps agent register --id builder-1 --role builder
amps agent register --id reviewer-1 --role reviewer
amps identity issue --agent builder-1 --role builder   # 或直接用 amps-agent 启动器

# 4. 按 autopilot skill 与当前阶段适配器继续（见下）
```

最小完整流程（feature）：

```bash
# CLARIFY
amps decide --agent builder-1 --type fact --title "现有栈" \
  --body "Flask 应用在 src/app.py，pytest 测试" --source path:src/app.py
amps escalate --agent builder-1 --title "导出范围" --question "是否包含归档行？" \
  --recommendation "仅活跃行" --option "仅活跃行" --option "全部"
# SPEC（由 Agent 按 auto-spec 写出 spec 文件；没有 spec.md 时 advance 会被门禁拒绝并列出缺项）
amps spec --file /tmp/spec.md
amps advance   # CLARIFY -> SPEC
amps advance   # SPEC -> SLICE
# SLICE
amps ticket add --title "CSV 写出器" --acceptance "GET /export.csv 返回 200 text/csv"
amps ticket add --title "导出按钮" --acceptance "仪表盘可见按钮" --blocked-by T-001
amps advance   # SLICE -> BUILD
# BUILD
amps claim --agent builder-1
amps evidence run --agent builder-1 --ticket T-001 -- pytest -q tests/test_export.py
amps submit T-001 --agent builder-1
amps review T-001 --agent reviewer-1 --verdict pass --notes "与 spec 一致，覆盖活跃行"
# INTEGRATE / RETRO（人类先 resolve 队列问题）
amps resolve H-01 --answer "仅活跃行"
amps advance
amps evidence verify-run --agent reviewer-1 -- pytest -q
amps advance
amps finish
```

## 项目结构

```
mattpocock-skills-autopilot/
├── runtime/                  # 确定性控制面（零依赖 Python 包）
│   ├── loop.py               # amps CLI
│   ├── api.py                # Runtime 门面（加锁 + 角色检查 + 编排）
│   ├── identity.py           # 一次性安装码、human token、HMAC key、agent token 签发/校验
│   ├── agent_launcher.py     # 可信启动器（amps-agent 后端）
│   ├── state_machine.py      # 阶段、路由计划、转换、门禁
│   ├── router.py             # kind -> 阶段计划 / 上游 skills / 适配器 / 阶段提示
│   ├── store.py              # .amps/ 持久化、文件锁、原子写、事件日志
│   ├── task_graph.py         # 票、依赖、claim + lease、submit、park/unpark/drop/reopen、commit 链
│   ├── scheduler.py          # 下一张可领取票与状态汇总
│   ├── decision_engine.py    # fact / precedent / reversible / one_way_door
│   ├── human_queue.py        # H-nn 异步人类决策队列
│   ├── budget.py             # 迭代/失败预算、策略切换、熔断器、失败矩阵指引
│   ├── permissions.py        # 安全动作、仓库策略、人类授权、gate 判定
│   ├── executor.py           # argv 分类、执行沙箱、Runtime 执行证据与运行级验证
│   ├── evidence.py           # 证据生命周期、epoch、签名与版本校验、独立评审
│   ├── version.py            # commit/tree/worktree 快照与祖先一致性
│   ├── harness_config.py     # 6 套 Harness 权限配置合成/撤销
│   ├── context_manager.py    # 上下文策略、handoff、resume
│   ├── recovery.py           # 崩溃恢复与一致性修复
│   ├── worktree.py           # git worktree 隔离
│   ├── digest.py             # run 摘要
│   └── validators/           # JSON Schema 校验器（含零依赖 draft-07 子集实现）
├── schemas/                  # state / ticket / decision / human-queue / authorization / evidence / agent / policy
├── skills/
│   ├── autopilot/SKILL.md    # 总控编排（Agent 面）
│   ├── auto-*/SKILL.md       # 6 个阶段适配层
│   └── registry.json         # 适配层 ↔ 阶段 ↔ 上游 skill 映射（被校验器检查）
├── vendor/mattpocock-skills/ # 原版仓库完整副本（39 个 skill，MIT，未修改，含 LICENSE）
├── references/               # 给 Agent 读的规则参考（英文）
│   ├── decision-policy.md / autonomy-levels.md / recovery-contract.md
│   ├── phase-routing.md / human-gates.md / failure-matrix.md
├── adapters/                 # claude-code / codex / cursor / gemini / openhands 的接入说明与配置片段
├── scripts/                  # install.sh / validate_skills.py / validate_state.py / test_workflow.py
├── bin/                      # 仓库内开发用 amps、amps-agent
├── tests/                    # unit / integration / recovery / safety / scenarios / v11（unittest，275 用例）
├── README.md / DESIGN.md / AGENTS.md / HANDOFF.md / CHANGELOG.md / LICENSE
```

## 命令速查

所有命令支持全局参数（放在子命令之前）：`amps --project <目录> --json <子命令>`。
身份默认 **fail-closed**：必须提供 `AMPS_HUMAN_TOKEN`（人类，`amps identity env` 导出）
或由可信启动器 `amps-agent` 签发的 `AMPS_IDENTITY_TOKEN`（Agent，绑定 `--agent` 与角色）；
仅设置 `AMPS_ROLE=agent` / `AMPS_AGENT_ID` 不会授予任何身份。

| 类别 | 命令 |
| --- | --- |
| 运行生命周期 | `init`（人类）、`status`、`classify --kind`、`route`、`advance [--to P]`、`spec [--file F]`、`finish`、`digest`、`events` |
| 票与任务图 | `ticket add/list/show/drop/reopen/park/unpark`、`next`、`claim [T]`、`heartbeat T`、`submit T`、`fail T --type ... --reason ...`、`review T --verdict pass\|fail --notes ...` |
| 证据 | `evidence run -- <argv>`（票级 Runtime 执行证据）、`evidence verify-run -- <argv>`（run 级执行验证）、`evidence add/verify`（低保证诊断，不能过门禁）、`evidence list`、`verify [T]` |
| 人类队列 | `escalate`、`queue`、`resolve`（人类） |
| 决策账本 | `decide --type fact\|precedent\|reversible\|one_way_door`、`decisions` |
| 权限 | `gate ACTION`、`authorize`（人类）、`authorizations`、`revoke`（人类）、`autonomy --level`（人类） |
| Agent 与身份 | `agent register --id --role`、`agent list`、`identity status/env/issue/list/revoke`；`amps-agent --agent <id> --role <role> -- <cmd>` |
| 隔离与上下文 | `worktree add/remove`、`context <strategy>`、`handoff`、`resume` |
| 运维 | `recover`、`doctor`、`breaker reset`（人类） |
| Harness 配置 | `harness apply/uninstall/status [--harness H] [--dry-run]`（人类；见 `.amps/harness-config.json`） |

## 关键契约（详见 `references/` 与 `DESIGN.md`）

- **阶段计划**（`amps route` 可查）：
  `research: INIT→CLASSIFY→CLARIFY→RETRO→DONE`；
  `bug: INIT→CLASSIFY→CLARIFY→BUILD→INTEGRATE→RETRO→DONE`；
  `feature/refactor/large_project: INIT→CLASSIFY→CLARIFY→SPEC→SLICE→BUILD→INTEGRATE→RETRO→DONE`。
  只能沿计划逐步前进，唯一回退边是 `INTEGRATE→BUILD`（返工）。
- **阶段门禁**：`SPEC` 需至少一条决策 + 非空 `spec.md`；`BUILD` 需至少一条决策 + 合法任务图；
  `INTEGRATE` 需所有票 `DONE`/`DROPPED`、至少一张 `DONE`、无 OPEN 人类队列；
  `RETRO` 需通过的最新验证证据（research 路由改为决策 + findings）；`DONE` 仅 `amps finish` 从 `RETRO` 进入。
- **决策四型**：`fact` 必须 `--source`；`precedent` 必须 `--basis`；`reversible` 记理由；
  `one_way_door` 自动生成 `H-nn` 并阻塞对应票。`authorization` 不是决策类型。
- **异步人类队列**：`escalate --ticket` 只阻塞该票，其余票继续；全部不可执行且队列有 OPEN 项时为
  `WAITING_HUMAN`；`resolve` 只能由人类执行，绝不自动等于授权。
- **证据与独立评审**：`submit` 只接受当前 `evidence_epoch` 内由 Runtime 执行（`evidence run`）、
  带 trust-key 签名、且 `git_commit`/`git_tree`/工作树摘要与当前代码一致的 pass 证据；
  `IN_REVIEW` 冻结证据，`reopen` 递增 epoch 使旧证据失效。
  `review pass` 要求签名身份的角色为 `reviewer`/`architect` 且不是领取者，并记录 `reviewed_commit`；
  历史票的证据保留在评审版本，后续已评审提交可继续集成，评审覆盖 `base_commit..reviewed_commit`。
  `INTEGRATE` 检查评审范围之外的提交及工作区改动，包括被 Git 忽略且参与工作区摘要的文件。
  `finish` 在锁内重新检查票、队列、最终代码与最新运行级验证，验证后改码不能完成。
  L0 下的 `advance` 与 `finish` 均由人类执行。
- **失败与熔断**：`fail --type` 九类失败各有指引；第 `max_attempts-1` 次失败强制
  `--tag strategy_switch` 决策后才能再领；第 `max_attempts` 次自动 PARK + 入队；
  run 级失败/迭代预算耗尽则熔断，仅人类可 `breaker reset`。
- **权限三层**：安全本地动作直接允许；受控动作（`git_push`、`remote_issue_create`、`merge_to_main`、
  `delete_data`、`deploy`、`access_credentials`、`run_untrusted_command`）需人类授权（`A-nn`，含 action、
  分支模式、仓库、过期）或人类维护的 `policy.json`；未知动作与损坏配置一律结构化拒绝。
  `evidence run` 只执行白名单测试命令（或经 Gate 授权的命令），固定 PATH、过滤环境变量、限制 cwd/超时/资源。
  `state.json` 不参与权限判定，注入字段无效。
- **恢复契约**：每次写文件原子替换并镜像 `.bak`；`run.lock` 串行化写；租约过期可被回收；
  `amps recover` 只做确定性修复并报告告警，不篡改证据、不自动解熔断、不自动解决人类问题。

## 测试与校验

```bash
python3 -m unittest discover -s tests -t .   # 全部 275 个测试（unit/integration/recovery/safety/scenarios/v11）
python3 scripts/test_workflow.py             # 单条完整 feature 流程冒烟
python3 scripts/validate_skills.py           # 校验 skills frontmatter / registry / 上游引用
python3 scripts/test_opencode.py --output-dir /tmp/amps-opencode-run  # 已配置 OpenCode 的真实双票交付
python3 scripts/validate_state.py <项目目录>  # 校验某项目 .amps/ 是否满足全部 JSON Schema
```

当前为 275/275 通过，原 v1.1 基线为 245。评审整改新增 15 条回归覆盖真实多票改码、worktree 合并、
完成前重验、L0 收尾及直接从 skill 提取命令的签名 Agent CLI 执行。OpenCode 验收迭代再新增 13 条，
覆盖提示命令执行、失败日志、正式安装器、签名启动器和配置合并/卸载。
发布验证另补 2 条 Python 3.9 兼容回归，覆盖无 tomllib 时的损坏表头拒绝和无 PYTHONSAFEPATH 时的模块导入保护。
并发验收使用同时就绪的多进程和执行中信号。
`tests/v11/` 覆盖证据生命周期、身份权限、
Runtime 执行证据、恢复一致性、多进程攻击、源码复审修复与验收套件；详细映射见
`docs/AMPS-v1.1-审计修复矩阵与测试报告.md` 与 `docs/AMPS-v1.1.0-源码复审报告.md`。

五层验收对应关系：

| 验证层 | 对应实现 |
| --- | --- |
| Skill Validation | `scripts/validate_skills.py` + `runtime/validators/skill_validator.py` |
| Runtime Validation | `schemas/*.schema.json` + `runtime/validators/state_validator.py` + `doctor` |
| Workflow Validation | `state_machine.py` 门禁、`task_graph.py` 依赖、恢复测试 |
| Engineering Validation | `tests/unit`、`tests/integration`、`scripts/test_workflow.py` |
| Independent Review | runtime 强制 `review` 角色与独立性；`tests/scenarios` 覆盖多 Agent 评审 |

## 与原版 skills 的关系

- `vendor/mattpocock-skills/` 是上游 `mattpocock-skills` 1.3.2 的**完整未修改副本**（含 LICENSE 与 VENDORED.md）。
- 原版 39 个 skill 全部保留原名与原文；插件安装时只复制 promoted 的 `engineering/`、`productivity/` 两个目录，
  且**已存在同名 skill 时跳过**，不覆盖用户已有版本。
- 新增的 7 个适配 skill 只做三件事：在正确阶段被自动加载、把产物落到 `.amps/`、通过 `amps` 记账与走门禁。
  例如原版 `to-spec` 发布到 issue tracker，适配层改为写本地 `.amps/spec.md` 且远程写操作受 gate 管控。
- 路由引用的上游 skill 名由 `validate_skills.py` 逐一核对存在性（当前 19 个引用，全部命中）。

## 已知边界

- **信任边界（强身份成立的前提）**：Runtime 通过 HMAC 签名凭证把 CLI 身份绑定到受信任启动器
  （`amps-agent`），Agent 不能自注册 reviewer、不能用 `--agent` 冒用身份、不能 bootstrap 人类凭据。
  但 `.amps/trust/identity.key`、`.amps/authorizations.json` 与 `.amps/policy.json` 仍是同 uid 可读文件；
  能读取这些文件的进程可以伪造凭据或授权。文件级保护必须由 Harness/OS 沙箱提供。
  **受限模式**：全部 6 套 Harness 在 `harness status/apply` 与安装器中统一标记 `restricted`、
  `strong_identity=false`，不宣称 OS 级身份隔离；规则文本无法阻止同 OS 用户通过 Bash 读取
  `.amps/trust/` 或继承人类凭据。强身份必须依赖 `amps-agent` 可信启动器与独立 OS 用户托管 trust。
- **Harness 集成的验证范围**：包装脚本、`AMPS_ROLE=agent` 拒绝人类命令、安装脚本的复制/跳过/干跑均有
  子进程测试。真实 CLI 实测覆盖 **Gemini CLI 0.74.1**（`gemini skills list` 发现全部 34 个 skills）与
  **Codex CLI 0.180.0**（`codex debug prompt-input` 确认从 `~/.agents/skills` 加载，且合并配置片段后
  skill 描述可见）。Claude Code / Cursor / OpenHands 的路径与语法按官方文档核对，未在真实进程内端到端运行。
  默认 `install.sh` 只复制 skills 与包装脚本；加 `--apply-config`（或 `amps harness apply`）会合并权限层片段：
  Claude Code → `<project>/.claude/settings.json`（保留已有 env/deny），Codex → `~/.codex/config.toml`
  （Codex 只在用户级配置生效，合并 `AMPS_ROLE` 与 `omit_skill_descriptions = false`），Cursor →
  `<project>/.cursor/rules/amps.mdc`，Gemini → `<project>/GEMINI.md` 的标记块，OpenHands →
  `<project>/.openhands/microagents/amps.md`，OpenCode → `<project>/opencode.json` 的 v2 `permissions` 数组。
  OpenCode skills 默认安装到 `${XDG_CONFIG_HOME:-~/.config}/opencode/skills`，配置合并与卸载见
  [OpenCode 接入说明](adapters/opencode/README.md)。所有变更记录在 `<project>/.amps/harness-config.json`；
  `--uninstall-config` / `amps harness uninstall` 只撤销这些变更并恢复原值（安装后被用户改过的文件会保留并告警）。
  权限层片段仍可手动合并（`adapters/*`），两种方式不要同时做以免重复。
- **Codex Agent 凭证传递**：当前 Codex 配置片段会过滤 `AMPS_IDENTITY_TOKEN`，
  因此工具子进程的可信身份传递尚未验收。详见 `adapters/codex/README.md`。
- **多 harness 同装的重复提示**：`--harness all` 会把 Codex 装到 `~/.agents/skills`，而 Gemini / Cursor 也把
  `~/.agents/skills` 当作别名读取，因此 Gemini 会打印 “Skill conflict detected … overriding” 提示并按优先级去重
  （实测仍为 34 个唯一 skill）。想避免提示噪音时，按目标 harness 单独安装。
- **模型行为**：runtime 与测试证明的是状态机、权限、证据链和协作契约正确；Agent 是否按 `autopilot`
  与上游 skill 的方法论高质量地写代码，取决于模型能力与 Harness，不能由单元测试证明。
- **单 run 目录**：一个项目同时只支持一个活跃 run（`.amps/`）。需要并发多条 run 时使用不同 worktree / 目录。
- **语言约定**：面向 Agent 的 `skills/*/SKILL.md`、`references/*.md` 用英文（与上游 skill 生态一致，
  便于模型稳定遵循）；面向人的 README/DESIGN/CHANGELOG/adapters 文档用中文；代码注释用英文。

## 交接与延伸阅读

- **OpenCode 整改**：[验收整改报告](docs/OpenCode验收整改报告.md) 记录正式安装接入、273 条回归与全新项目首次交付通过。
- **OpenCode 实测**：[端到端验收报告](docs/OpenCode端到端验收报告.md) 记录真实双票交付、失败恢复和最终检查。

- **接手本仓库的新 Agent**：先读 `AGENTS.md` 与 `DESIGN.md`，再核对最新验收报告。
  本地会话交接使用 `HANDOFF.md`，该文件不随公开源码发布。
- **变更历史**：`CHANGELOG.md`（v0.1 → v1.1.0 完整变更）。
- **v1.1 审计与验收**：[源码复审报告](docs/AMPS-v1.1.0-源码复审报告.md)、
  [审计修复矩阵与测试报告](docs/AMPS-v1.1-审计修复矩阵与测试报告.md)。
- **参与开发**：[开发与验证指南](CONTRIBUTING.md)。

## 许可

本仓库代码与文档为 MIT。`vendor/mattpocock-skills/` 保留上游 MIT 许可与原始 LICENSE 文件。
