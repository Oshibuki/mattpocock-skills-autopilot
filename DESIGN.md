# AMPS 设计说明

本文说明 Autonomous Matt Pocock Skills（AMPS）v1.1 的架构、状态模型与关键取舍。
它对应评审意见中的“最优方案：Autonomous Engineering Runtime”，并把三个里程碑落成可运行代码。

## 1. 职责分层

```
人类（目标、自治等级、授权、人类决策）
        │
Autopilot（Agent 读取 skills/autopilot/SKILL.md，决定下一步与如何完成）
        │  调用
阶段适配层 skills/auto-* ──► 上游 Matt Pocock skills（vendor/，方法论）
        │  通过 amps CLI
确定性 Runtime（runtime/，状态机/权限/预算/证据/恢复）
        │  落盘在
.amps/（state、tickets、decisions、human-queue、authorizations、evidence、events、spec、handoff、digest）
```

- **Runtime 不做判断**：它不知道代码写得对不对，只检查“阶段是否合法、门禁是否满足、证据是否存在、
  权限是否匹配、预算是否耗尽、租约是否有效”。
- **Agent 不做记账**：阶段推进、票状态、编号、审计日志全部由 Runtime 生成，Agent 无法手写
  “我已 DONE”或“我被授权了”。
- **Skills 不重复**：原版 skill 负责“怎么想、怎么做”；适配层只补充自动触发条件、本地产物位置与
  runtime 交互时序。

## 2. 持久化布局（`.amps/`）

| 文件 | 作用 | 写入方 |
| --- | --- | --- |
| `state.json` | 执行状态：kind、阶段、计划、状态、自治等级、计数、预算、上下文 | Runtime（Agent 经命令间接写） |
| `tickets.json` + `tickets/T-*.md` + `task-graph.json` | 任务图：票、状态、依赖、优先级、attempts/failures、租约、worktree | Runtime |
| `decisions.json` | 决策账本：D-nn、四型决策、来源/依据、关联 H-nn | Runtime |
| `human-queue.json` | 异步人类队列：H-nn、问题、推荐、选项、解决记录 | Agent 建项；人类解决 |
| `authorizations.json` | 人类授权：A-nn、action、分支模式、仓库、过期、撤销 | 仅 `amps authorize`（人类） |
| `policy.json`（可选） | 仓库策略：`rules[]`，等价于长期授权 | 人类手工维护 |
| `agents.json` | Agent 注册表，记录 id 与角色 | 人类执行 `amps agent register` 或可信启动器注册 |
| `trust/` | 人类凭据、身份签名密钥与 Agent 凭证记录 | Runtime 与可信启动器，需 Harness 或 OS 隔离 |
| `evidence/tests.json` / `reviews.json` / `verification.json` + `evidence/outputs/` | 票级测试证据、评审证据、run 级验证证据与原始输出 | Runtime（命令记录） |
| `events.jsonl` | 追加式审计日志（fsync） | 所有命令 |
| `spec.md` / `notes/` / `handoff.md` / `digest.md` | 工作产物 | Agent / Runtime（handoff、digest 生成） |
| `run.lock` | 排他文件锁（`flock`） | 所有写事务 |
| `state.json.bak` 等 `.bak` | 最近一次成功写入的镜像，恢复时使用 | 原子写自动维护 |

设计取舍：采用 `.amps/` 单目录而非 `.scratch/<slug>/`，因为它必须与项目绑定、被 `.amps/.gitignore`
整体忽略，且位于 git worktree 之外；`--project` 可指向任意项目根。四类状态（Execution State、
Decision Ledger、Human Queue、Evidence Store）分别落地为独立文件与独立 Schema，便于单独校验与恢复。

## 3. 阶段状态机与门禁

`state_machine.py` 定义九个阶段与五条路由计划（见 `references/phase-routing.md`）。转换规则：

1. 目标阶段必须在当前 kind 的计划内；
2. 必须沿计划前进一步（`INIT→CLASSIFY→...`），唯一例外是返工边 `INTEGRATE→BUILD`；
3. 必须通过目标阶段门禁（`gate_issues`）。

门禁是“进入目标阶段前必须已存在的产物”，而不是对产物质量的判断：

| 进入 | 必须已存在 |
| --- | --- |
| CLARIFY | 已完成 classify |
| SPEC | ≥1 条决策；非空 `spec.md` |
| SLICE | 非空 `spec.md` |
| BUILD | ≥1 条决策；≥1 张票；任务图无未知依赖/自依赖/环 |
| INTEGRATE | 所有票为 DONE/DROPPED；至少一张 DONE；无 OPEN 人类队列项 |
| RETRO | 有 `INTEGRATE` 计划时：无未完成票 + 最新 run 级验证证据 pass；否则（research）：≥1 条决策 + `spec.md` 或 `notes/` |
| DONE | `finish` 从 RETRO 重验票、开放人类问题、最终版本与运行级验证后写入 digest；L0 仅允许人类执行 |

`classify` 只能在 `CLASSIFY` 阶段执行一次；`SPEC/SLICE` 阶段只被 feature/refactor/large_project
计划包含；bug 在 CLARIFY 阶段直接建票后进入 BUILD；research 没有票与 INTEGRATE。

## 4. 任务图、调度与租约

- **票状态**：`READY → IN_PROGRESS → IN_REVIEW → DONE`，分支状态 `NEEDS_REPAIR`、`BLOCKED_HUMAN`、
  `PARKED`、`DROPPED`。终态为 `DONE`（依赖满足）与 `DROPPED`（依赖视为已处理，需人类执行）。
- **可领取**：状态为 `READY` 或 `NEEDS_REPAIR`、所有 `blocked_by` 为终态、没有关联的 OPEN 人类队列项、
  未要求策略切换。选择顺序：优先级降序，再按 id 升序（`scheduler.py`）。
- **原子 claim**：在持锁事务中检查、计数、写状态；同一 Agent 同时只能持有一张未完成票；不同 Agent
  不能持有同一张票的未过期租约。租约过期后可被其他 Agent 重新领取（attempts +1），或由 `recover` 释放。
- **心跳**：`heartbeat` 延长本人的租约；非持有人或已过期调用被拒。
- **submit**：只能由领取者提交；要求当前 epoch 的最新测试证据由 Runtime 执行、签名有效、结果为 pass，且版本与当前代码一致。
- **并行策略**：`escalate --ticket` 只阻塞该票，`PARKED` 票同样不阻塞调度；只有“无可领取票且队列有
  OPEN 项”时才进入 `WAITING_HUMAN`。

## 5. 决策账本

四型决策（`references/decision-policy.md`）：

| 类型 | 校验 | 结果 |
| --- | --- | --- |
| fact | 必须有 `--source` | 记账 |
| precedent | 必须有 `--basis` | 记账 |
| reversible | 必须有理由 | 记账 |
| one_way_door | 自动创建人类队列项 | 记账 + 阻塞关联票 |

额外约束：

- `authorization` 不是合法类型，使用它会得到显式错误提示“去用 `amps authorize`”。
- `--tag strategy_switch` 是策略切换的载体：预算模块置位 `strategy_switch_required` 后，只有带该标签
  且关联该票的新决策才会清除它。
- 决策写入会累加 `context.since_reset`，用于上下文建议。

## 6. 人类队列（异步 Human Queue）

- `escalate` 生成 `H-nn`，记录标题、问题、票据关联（可选）、推荐答案、选项；带 `--ticket` 时把该票置为
  `BLOCKED_HUMAN` 并清空租约。
- `resolve` 是**人类专用**，必须提供有效人类凭据；答案非空；已解决的项再次解决为冲突。
  解决后 `BLOCKED_HUMAN` 票回到 `READY`；`PARKED` 票保持 `PARKED`，需显式 `unpark`（且必须无 OPEN 项）。
- 队列项不自动等于授权：即使人类回答“可以推”，仍需人类执行 `amps authorize` 才允许受控动作。
- 决议进入事件日志与 digest。

## 7. 预算、失败处理与熔断

- 预算字段位于 `state.budget`：`max_iterations`（默认 60）、`max_attempts_per_ticket`（默认 3）、
  `max_total_failures`（默认 8）。
- `claim` 计一次 iteration；超过 `max_iterations` 打开熔断。`attempts` 在 claim 时 +1。
- `fail --type`（或评审失败自动按 `review_rejection` 记账）会加 `failures` 与 `total_failures`：
  - `failures == max_attempts - 1`：置位 `strategy_switch_required`，`claim` 会在没有策略切换决策时拒绝；
  - `failures >= max_attempts`：票置为 `PARKED`，自动创建（或复用）一个 `H-nn` 说明耗尽原因；
  - `total_failures >= max_total_failures`：熔断器打开，`status=BLOCKED`，claim/submit/evidence/advance
    等执行命令全部拒绝，只有人类 `breaker reset` 清零失败计数并恢复。
- 失败类型九类：model、environment、external_dependency、design、permissions、unclear_acceptance、
  test_failure、review_rejection、timeout；每类在 `references/failure-matrix.md` 有首轮策略与重复失败策略。
- 设计意图：简单的 retry 不够；预算 + 策略切换标记 + 自动 park + 失败类型指引共同迫使 Agent “换策略”而不是
  “改提示词重试”。

## 8. 证据链与独立评审

- 测试证据由 `amps evidence run --agent <id> --ticket <T-id> -- <argv>` 亲自执行。
  Runtime 捕获退出码与原始输出，记录 epoch、commit、Git tree、工作区摘要并签名。
  只有签名有效、执行成功且版本稳定的当前 epoch 证据可以提交。
- `amps evidence add` 与 `amps evidence verify` 只记录诊断信息，不能通过提交、评审或阶段门禁。
- 评审证据：`amps review` 不单独暴露写入接口，必须走评审流程：票据为 `IN_REVIEW`，评审者已注册且角色为
  `reviewer` 或 `architect`，且不是领取者（`claimed_by`）；`pass` 前再次检查最新测试证据为 pass。
  `pass` → 票 `DONE`；`fail` → 票 `NEEDS_REPAIR`，按 `review_rejection` 计入失败并可能置位策略切换/park。
- run 级验证由 `amps evidence verify-run --agent <id> -- <argv>` 在 `INTEGRATE` 执行。
  `RETRO` 要求最新验证通过、签名有效且版本匹配，`finish` 再检查最终完成条件。
- `IN_REVIEW` 冻结测试证据，`DONE` 与 `DROPPED` 票也不能追加。`reopen` 递增 epoch，使旧证据失效。
- `amps verify`（单票或全 run）是只读复核：状态、最新测试证据、最新评审证据、开放队列、依赖、验证证据。
- Runtime 证明命令在指定代码版本与工作目录执行过。测试是否充分覆盖验收标准仍由独立评审判断。
  票级历史证据绑定评审版本，最终交付另行校验已评审提交的集成关系与最终验证版本。

## 9. 权限模型与信任边界

| 层 | 机制 |
| --- | --- |
| 安全动作 | `local_edit`、`local_commit`、`local_issue_create`、`run_tests`、`read_files`、`write_files`、`local_branch`、`create_worktree` 直接允许 |
| 受控动作 | `git_push`、`remote_issue_create`、`merge_to_main`、`delete_data`、`deploy`、`access_credentials`、`run_untrusted_command` |
| 授权判定 | `amps gate ACTION [--branch B] [--repo R]`：显式授权（未撤销、action 匹配、branch 用 fnmatch 匹配、repo 匹配、未过期）或 `policy.json` 规则；`end_of_task` 在 run 为 DONE/ABORTED 时失效 |
| 未知动作 | fail closed（拒绝） |
| 人类专用命令 | `init`、`resolve`、`authorize`、`revoke`、`autonomy`、`breaker reset`、`ticket drop`、`harness`、Agent 注册与凭证签发/撤销；必须持有人类凭据 |
| 自治等级 | `L0` 额外禁止 Agent `advance`、`finish`、`unpark`；`L1` 默认；`L2` 允许使用已授权受控动作；各等级均受权限门禁约束 |
| 授权来源 | `authorizations.json` 记录必须 `granted_by=user` 且 `source=explicit_user_instruction`；`state.json` 的 schema 拒绝任何授权字段，gate 也从不读取 state |
| 审计 | 每次 `gate` 写入 `gate_checked` 事件；授权/撤销/解决/自治变更/熔断/恢复均入事件日志 |

身份默认 fail-closed。人类首次 `init` 消费安装器的一次性安装码，随后用 `amps identity env`
导出 `AMPS_HUMAN_TOKEN`。人类注册 Agent，并通过 `amps-agent --agent <id> --role <role> -- <cmd>`
启动进程。启动器向子进程传递 `AMPS_IDENTITY_TOKEN`，移除人类凭据。
Runtime 将调用中的 `--agent` 与 `--actor` 绑定到签名主体。单独设置 `AMPS_ROLE=agent` 不授予身份。

Runtime 是普通用户态进程。同 OS 用户若能读取 `.amps/trust/` 或任意写入授权文件，仍能越过该信任边界。
五套适配均声明 `restricted` 与 `strong_identity=false`。文件权限、命令规则与环境过滤只能提供部分保护。
强隔离需要独立 OS 用户或等价机制托管 trust，且禁止 Agent 读写人类凭据与授权文件。

## 10. 上下文管理

- 五种策略：`continue`、`fresh`、`handoff`、`subagent`、`compact`；`amps context <strategy> --after-phase P`
  记录选择，`fresh`/`handoff`/`compact` 会清零 `since_reset`。
- `since_reset` 在 claim、证据写入、决策写入时递增；达到软阈值（12）时 `status`/`resume` 建议 fresh 或 handoff。
- `amps handoff` 生成 `.amps/handoff.md`：运行摘要、票表、开放人类队列、最近决策、证据计数、建议 skills、
  可选备注；首段明确“这是时间点快照，可能已过时，先跑 `amps status`”。
- `amps resume` 输出恢复包：阶段/下一阶段、有效状态、下一张可领取票、开放 H 项与推荐、最近决策、
  handoff 内容、上下文建议与 next_action。
- 适配层的职责：在阶段边界显式选择策略；新上下文以 `amps resume` 开始；评审者必须使用 fresh 上下文。

## 11. 恢复契约与故障注入

- **原子写**：临时文件（同目录）→ fsync → `os.replace` → 把新内容镜像到 `.bak`；失败时旧文件保持完整。
- **文件锁**：`flock` 排他锁 + 15s 超时；每个公开命令在锁内完成读-改-写；多进程/多线程并发由测试覆盖。
- **事件日志**：`events.jsonl` 追加写入 + fsync；读取时容忍损坏行并标记。
- **`amps recover`**：清理 `*.tmp`；对缺失/损坏且存在合法 `.bak` 的 JSON 文件做恢复（告警可能过期）；
  过期租约释放（IN_PROGRESS→READY，IN_REVIEW→NEEDS_REPAIR）；`BLOCKED_HUMAN` 但无 OPEN 项→READY；
  有 OPEN 项但票未阻塞→BLOCKED_HUMAN；重建派生 `task-graph.json` 与票卡片；报告 DONE 票证据不全、
  worktree 目录缺失、schema 错误、图问题。幂等，不修改证据/熔断/人类队列/attempts/failures。
- **`amps doctor`**：只读 schema + 图校验。
- 测试中的故障注入（`tests/recovery`、`tests/safety`）：写到一半抛错、残留 tmp、状态文件被改成非 JSON、
  缺失状态文件、两个进程同时抢一张票、并发写不同数据、人类队列阻塞、循环触发熔断、上下文/迭代预算耗尽、
  worktree 被外部删除、损坏的授权文件 fail closed、Agent 尝试自授权/自解决/自评审。

## 12. 多 Agent 与 Worktree

- 角色：`coordinator`（调度/收尾，可 claim）、`builder`（实现，不可评审）、`architect`（设计，可 claim、
  可评审但不可评审自己的票）、`reviewer`（仅评审，不可 claim）、`researcher`（调研记录，不可 claim 交付票）。
- 每个 Agent 用唯一 id 注册；claim 绑定 id；评审独立性按 id 与角色双重检查。
- `amps worktree add <T>` 在仓库根为票创建 `.amps/worktrees/<T>` 与分支 `amps/<T>`（若分支已存在则检出），
  记录到票上；`remove [--force]` 清理并 `worktree prune`。`.amps/.gitignore` 含 `*`，避免状态与
  worktree 污染主仓库 `git status`。非 git 项目调用给出明确错误。
- 测试场景：两个 builder 各自 worktree 并行、共享评审者拒绝后返工再通过、依赖票解锁、授权闭环、L0 人控节奏。

## 13. 校验分层

1. **Skill Validation**：`validate_skills.py` 检查 frontmatter 白名单（name/description/disable-model-invocation/
   argument-hint）、name 与目录一致、kebab-case、description 长度、适配层必须引用 vendor 路径、
   registry ↔ 目录 ↔ 阶段 ↔ 上游 skill 存在性、路由引用的上游 skill 存在性、`references/` 必需文件存在。
2. **Runtime Validation**：8 个 JSON Schema + 内置 draft-07 子集校验器（零依赖，支持
   type/enum/const/required/properties/additionalProperties/items/min/max/pattern/uniqueItems）。
3. **Workflow Validation**：状态机单测、图环检测、门禁测试、恢复与并发测试。
4. **Engineering Validation**：unittest 全套 + `scripts/test_workflow.py`（真实 CLI 等价 Runtime 调用）。
5. **Independent Review**：由 runtime 强制，不是文档约定；场景测试覆盖 builder 自审被拒、角色越权被拒。

## 14. 关键取舍记录

| 决策 | 选择 | 理由 |
| --- | --- | --- |
| 状态机实现 | Python 标准库 + JSON 文件 + flock | 跨平台可移植、易审计、零依赖；1-20 票规模不需要数据库 |
| 状态目录 | `.amps/` | 与项目绑定、整体 gitignore、worktree 位于其下 |
| 人类队列 | 票级阻塞 + run 级全局项 | 对应豆包 human-queue，解决“一个决策冻结整个工作流” |
| 证据存储 | 三份证据 JSON + outputs 原始日志 | 四类状态分离，单文件 schema 校验简单 |
| 评审完成规则 | `review pass` 且最新测试证据 pass → 自动 DONE | 没有额外“complete”命令，完成与证据在同一步校验 |
| 失败阈值 | 第 N-1 次要求策略切换，第 N 次 park + 升级 | 强制改变策略而不是重复尝试，同时保留可恢复性 |
| 授权 | 独立文件 + 范围/来源/过期 + human-only CLI | 满足“Agent 不能靠写 state.md 给自己授权”；文件伪造由 Harness 边界负责 |
| 返工 | 唯一回退边 `INTEGRATE→BUILD` + `ticket reopen` | 保持严格单向计划，又允许集成失败后的受控返工 |
| 上游 skills | 完整 vendor + 独立适配层 | 保留方法论资产；升级原版只需替换 vendor 并跑校验 |
| 语言 | Agent 文档英文、人类文档中文 | 与上游 skill 生态一致，同时符合项目维护者习惯 |
| 测试 | unittest 标准库，按 unit/integration/recovery/safety/scenarios 分层 | 无第三方 runner 依赖，CI 可直接 `python -m unittest discover` |

## 15. 扩展点

- **新增工作类型**：在 `state_machine.ROUTE_PLANS` 加计划；`router.ROUTE_SKILLS` 加阶段 skill 映射与说明；
  必要时在 `gate_issues` 加门禁；`validate_skills.py` 会校验引用的上游 skill 存在。
- **新增适配器**：在 `skills/` 加目录与 `SKILL.md`、`skills/registry.json` 登记、`router.PHASE_ADAPTERS` 映射。
- **新增 Harness**：在 `adapters/<harness>/` 写接入说明与配置片段；`scripts/install.sh` 的 `default_target`
  与 `case` 分支加映射；`runtime/harness_config.py` 的 `HARNESSES`/`target_path` 与 apply/uninstall 分派加实现
  （合并型配置需在 `.amps/harness-config.json` 记录原值，保证卸载可逆）。
- **外部评测**：`amps --json ...` 所有命令输出单行 JSON 对象（`{"ok": true, "data": ...}` 或
  `{"ok": false, "error": {"code", "message", "details"}}`），退出码 0/2，便于外层调度器与测试框架集成。
