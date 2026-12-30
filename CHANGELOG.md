# Changelog

本项目版本号对应评审意见中的三个里程碑；v1.1 为 Trust & Reliability Hardening 安全加固版本。

> **当前状态：AMPS v1.1.0：完成主要信任与可靠性加固，进入真实 Harness 和长时间无人值守验收阶段。**

## GitHub 发布整理（2026-12-30）

- 新增开发指南与 Python 3.9/3.12 CI，公开源码排除运行状态、审计日志、交接文件及环境配置。
- 安装测试隔离 HOME 与 XDG_CONFIG_HOME，避免触碰宿主配置。
- 云端首轮 Python 3.9 暴露两项兼容问题，补 2 条本地失败回归后修复。
  Python 证据命令统一使用 -I，防止旧版本忽略 PYTHONSAFEPATH 后从项目加载同名模块。
  无 tomllib 时增加 TOML 表头结构校验，拒绝损坏表头。该回退不提供完整 TOML 语法校验。
- CI 固定 Ubuntu 22.04，避免 ubuntu-latest 26.04 无 Python 3.9 安装包。

## 本轮项目评审整改（2026-12-30）

- 修复连续完成多张票后历史版本阻断集成的问题。票级证据保留评审版本，后续提交必须属于完成票的评审范围。
- 修复最终工作区改动进入 DONE 的问题，检查范围包含未跟踪文件和参与摘要的 Git 忽略文件。
- `finish` 在锁内重验完整完成条件，拒绝过期或失败的最终验证、重新打开的票、开放人类问题及熔断状态。
- L0 的 `finish` 与 `advance` 一样要求人类执行。
- 核心 skill 改用 `evidence run` 与 `evidence verify-run`，同步身份启动流程、DESIGN、references 和 adapters。
- 抢票验收改为屏障同步的真实多进程竞争，锁释放验收确认真实 unittest 测试正在执行。
- 新增 15 条行为回归。修改前，首批 7 条 Runtime 回归和 4 条文档命令回归失败；整改后全量 260 条通过。
  工作流冒烟与 skill 校验通过。Codex 工具子进程的 Agent 凭证过滤问题列为接入限制，未修改当前配置。

## OpenCode 验收整改（2026-12-30）

- 发布副本复测发现安装测试继承宿主 XDG 路径，现统一隔离测试 HOME 与 XDG_CONFIG_HOME，避免触碰用户配置。

- 修复 claim、SPEC 和 INTEGRATE 的过期命令提示；门禁消息同步可执行参数。
- `evidence run`、`verify-run` 和 `list` 显示 `output_path`。失败时先引导读取日志、比较运行环境，
  Python 导入失败提供带显式顶层目录的 unittest discovery 命令。同步 skill 与失败处理契约。
- 新增正式 OpenCode v2 适配，支持 `--harness opencode` 与 `all`、XDG skills 路径、幂等追加权限、
  可逆卸载和用户改动保留。JSONC、另一处项目配置及 v1 配置拒绝自动合并，保持受限身份声明。
- 真实验收脚本通过安装器创建完整 Runtime 副本与 `amps-agent`，消费安装器引导码，
  避免依赖宿主源码。结果增加 `resumed` 字段，保留历史失败证据。
- 新增 13 条回归，相关测试先红后绿；全量 273 条通过。工作流冒烟、skill 校验和 Python 3.9 语法检查通过。

- 真实 OpenCode v2.6.4 全新项目首次通过六阶段双票交付，无人工恢复和失败证据。最终 DONE，8 个示例测试、verify、doctor、Git 干净检查和外部 5 类检查通过。

## v1.1.0 — Trust & Reliability Hardening（2026-12-30）

按源码审计结果完成四项 P0 与 P1 一致性/恢复修复，严格 TDD（先写失败测试，再实现，不弱化既有测试）。
测试基线从 178 增至 **245 个，全部通过**。

### P0 第一批：证据生命周期、默认权限、Agent 身份

- **证据生命周期门禁**（`e4b698e`）：ticket 新增 `evidence_epoch` / `evidence_frozen`，
  证据绑定 epoch；禁止 READY 票预置证据、IN_REVIEW 注入/污染证据；`reopen` 递增 epoch 并使旧测试与评审
  证据全部失效；`reopen` 仅允许 `reviewer`/`architect` 角色。
- **默认身份 fail-closed**（`7ddac8e`）：`Runtime` 不再默认 `human`；`AMPS_ROLE` 单独不再授予身份；
  损坏的 `authorizations.json` / `policy.json` 由 `check_gate` 返回结构化 `allowed=False`。
- **可信启动器与签名凭证**（`7ddac8e`）：新增 `runtime/identity.py`、`runtime/agent_launcher.py` 与
  `amps identity status|env|issue|list|revoke`；`amps init` 创建 `.amps/trust/`（0700）及 HMAC key 与
  人类凭据（0600）；`amps-agent` 由人类凭据签发短期签名 agent token 并移除人类凭据；
  Runtime 将 `--agent`/`--actor` 绑定到签名主体，禁止 Agent 自注册 reviewer、冒用身份或 bootstrap 人类权限。
- **受限 Harness 标记**（`37a5ee9`）：`harness status/apply` 与安装器对 Cursor/Gemini/OpenHands 明确标记
  `restricted` 并给出阻断警告；所有 Harness 的 `strong_identity` 为 `false`；Claude 片段增加
  `.amps/trust/**` 与 `amps identity` / `amps-agent` / 删除状态文件的 deny 规则。

### P0 第二批：Runtime 执行证据

- **新增 `amps evidence run` / `amps evidence verify-run`**（`18888ef`）：Runtime 亲自执行 argv 列表命令，
  捕获 stdout/stderr/exit_code/耗时与哈希，写入不可由 Agent 伪造的 HMAC 签名证据。
- **执行沙箱**（`18888ef`, `1f99fbc`）：命令白名单 + 权限 Gate（新增 `run_untrusted_command` 受控动作），
  固定 PATH、过滤环境变量（不注入 PYTHONPATH）、限制 cwd 到项目或注册 worktree、超时与 CPU/文件大小限制。
- **代码版本绑定**（`18888ef`, `8b88a09`, `1f99fbc`）：证据记录 `git_commit`、`git_tree`、
  `workspace_tree` 与执行前后稳定性；`submit`/`review`/`verify` 只接受当前 epoch、签名有效且版本匹配的证据；
  `evidence add/verify` 降级为诊断接口。
- **运行级验证强校验**（`1f99fbc`）：RETRO 门禁与 `verify_run` 只接受签名且版本匹配的 Runtime 执行验证。
- **argv[0] 可信来源**（本版）：`classify_command` 拒绝项目内或相对路径可执行文件，仅允许纯命令名、
  固定系统 PATH 中的二进制与当前 Runtime 解释器，堵住绝对路径绕过白名单。

### P1 一致性与恢复

- **恢复语义**（`512517f`）：关键业务文件缺失且无备份重建默认值时，`recover` 返回 `ok=False` 并告警；
  审计日志缺失也告警。
- **DROPPED 依赖显式决策**（`512517f`）：丢弃依赖票会为下游票创建人类队列项，不再静默解锁。
- **commit 链与最终版本一致性**（`8b88a09`, `1f99fbc`, 本版）：ticket 新增 `base_commit`/`result_commit`/
  `reviewed_commit`；`INTEGRATE` 与 `finish` 校验最终工作树、评审版本与 worktree 票的评审 commit
  是否已合入最终 HEAD（`git merge-base --is-ancestor`）。
- **worktree 路径规范化**（本版）：`version.worktree_root` 同时拒绝 `..` 词法穿越与符号链接重定向，
  防止篡改 worktree 记录把证据绑定到 `.amps/trust`。
- **Claude deny 规则补全**（本版）：覆盖 `Bash(rm:*)`、`rm -f`、`unlink`、`shred` 与
  `.amps/trust/**`、`.amps/state.json` 等状态文件的写入。

### 测试与审查

- 新增 `tests/v11/`：证据生命周期、身份/权限攻击、Runtime 执行沙箱与版本绑定、恢复与 commit 链、
  多进程并发攻击、故障注入与审计轨迹；既有测试迁移到真实执行证据（断言强度不降）。
- 独立 Reviewer 多轮审查发现 8 项真实缺陷（bootstrap、PATH/PYTHONPATH、最终脏工作树、worktree 路径、
  argv[0] 绝对路径、worktree 未校验合入最终 HEAD、Claude deny 漏 rm 变体），已全部闭环；
  逐项映射、测试报告与未修复风险见 `docs/AMPS-v1.1-审计修复矩阵与测试报告.md`。
- **测试辅助环境健壮性修复**（本版）：`tests/helpers.py` 的"通过"证据命令原为
  `python3 -m unittest discover -s . -p no_such_test_*.py`，在 Python ≥ 3.4（沙箱固定 3.12）下会因
  "未收集到任何测试"返回退出码 5 而非 0，导致 evidence 状态 `fail`、`submission_eligible=False`，
  进而 47 个测试级联报 "cannot submit without the latest passing test evidence"。修复为在执行前写入一个
  必然通过的 `no_such_test_dummy.py`，使"通过"命令真正通过；worktree 场景把该文件写入实际执行目录。
  `scripts/test_workflow.py` 同步改用 Runtime 执行证据并注入一次性 `AMPS_INSTALL_CODE` 做 hermetic 冒烟。

### 源码复审修复与真实进程验收（同版本加固，`a48a393` → `511c7dc`）

- **安装器一次性 bootstrap 码**（`a48a393`）：`scripts/install.sh` 生成 `~/.amps/install.code`（0600），
  `amps init` 校验并立即消耗；所有 Harness 统一标记 `restricted`，不再宣称 OS 级身份隔离；
  Claude deny 补 Bash 读取 trust 与 `amps identity env`，Codex 设 `inherit="core"` 并排除凭据变量。
- **沙箱与最终版本一致性**（`a1008c5`）：`PYTHONSAFEPATH=1` 阻断 `python -m` 模块劫持；
  策略白名单与解释器内联代码统一受可信 argv 与 Gate 约束；worktree 票校验 `reviewed..HEAD` 无未评审提交。
- **长时间并发与持久化**（`b1e4517`）：证据命令在 run.lock 外执行并在写回前重验票状态与租约；
  熔断重置按原因清理计数器；`claim` 自动回收过期 `IN_REVIEW` 租约；`.bak` 原子写并 fsync 目录。
- **P2 一致性**（`0734635`）：凭证记录过期比对、签名字段覆盖 `output_path`、审计坏行告警、
  drop 人工项按 `answer=drop` 执行、支持 `CODEX_HOME`、收紧 `actor="runtime"` 豁免。
- **验收**：新增 `tests/v11/test_v11_acceptance.py`（多进程抢票、锁释放、端到端一致性、身份攻击矩阵）；
  Gemini CLI 0.74.1 真实进程加载 34/34 skills；Codex 0.180.0 配置解析通过；详见
  `docs/AMPS-v1.1.0-源码复审报告.md`。

## v1.0.0 — Autonomous Engineering Runtime（2026-12-29）

### 新增：多 Agent、隔离与 Harness 接入（v1.0 里程碑）

- Agent 注册表（`coordinator` / `builder` / `architect` / `reviewer` / `researcher`）与角色约束：
  评审只能由 `reviewer` / `architect` 执行且必须与领取者不同；`builder` 不能评审。
- Git worktree 隔离：`amps worktree add/remove` 为票创建 `amps/<T-id>` 分支与
  `.amps/worktrees/<T-id>`，支持 `--force` 清理；`.amps/.gitignore` 避免污染主仓库状态。
- 五套 Harness 适配说明与配置片段：`adapters/{claude-code,codex,cursor,gemini,openhands}`。
- `scripts/install.sh`：按 Harness 安装适配层与上游 skills（已有同名原版跳过、不覆盖），生成
  `amps` 与 `amps-agent`（`AMPS_ROLE=agent`）包装脚本，支持 `--dry-run`。
- 跨 Harness 的 `amps-agent` 角色隔离：`AMPS_ROLE=agent` 时人类专用命令返回 `permission_denied`。
- 多 Agent 场景测试：并行 builder + worktree、独立评审拒绝后返工、依赖解锁、授权闭环、L0 人控节奏。

### 新增：一键合成 / 卸载 Harness 配置（2026-12-29）

- `runtime/harness_config.py`：幂等合并 5 个 Harness 的权限层配置，并在 `<project>/.amps/harness-config.json`
  记录原值以便精确撤销。支持 `apply` / `uninstall` / `status` / `--dry-run`。
  - Claude Code：合并 `.claude/settings.json` 的 `env.AMPS_ROLE` 与 `permissions.deny`，保留用户已有键。
  - Codex：编辑 `~/.codex/config.toml`（`[features] omit_skill_descriptions = false`、
    `[shell_environment_policy] set` 合并 `AMPS_ROLE = "agent"`），支持内联表与子表两种写法。
  - Cursor / OpenHands：复制规则/微代理文件，卸载时恢复原文件或删除新建文件。
  - Gemini：以标记块合并进 `GEMINI.md`，卸载时精确移除并恢复原文。
- `amps harness apply|uninstall|status [--harness H] [--dry-run]`（人类专用；agent 角色返回 `permission_denied`）。
- `scripts/install.sh` 新增 `--apply-config`、`--uninstall-config`、`--project DIR`，安装与权限配置可一条命令完成。
- `references/autonomy-levels.md`、`skills/autopilot/SKILL.md` 与各 `adapters/*` 同步 `amps harness` 为人类专用命令。

### 修复：Harness 实测发现的问题（2026-12-29）

- Codex 用户级 skills 默认目录改为 `~/.agents/skills`（与官方文档及 `adapters/codex/README.md` 一致；
  原脚本写到 `~/.codex/skills`，在 Codex CLI 0.180.0 上虽仍可加载，但已不是文档路径）。
- `adapters/codex/config.toml.snippet` 增加 `[features] omit_skill_descriptions = false`：Codex 0.176+
  默认隐藏 skill 描述，会导致 `autopilot` / `auto-*` 无法按描述隐式触发。
- `scripts/install.sh --harness all` 现在同样逐项打印每个 harness 仍需合并的权限配置片段（此前只在单
  harness 模式打印，`all` 模式下权限层信息完全缺失）。

### 新增：Runtime、状态机、持久化与恢复（v0.2 里程碑）

- 阶段状态机：9 个阶段、5 条路由计划、严格计划内前进 + 唯一返工边 `INTEGRATE→BUILD`、8 个进入门禁。
- 持久化 `.amps/`：`state.json`、`tickets.json`、`decisions.json`、`human-queue.json`、
  `authorizations.json`、`agents.json`、三类证据文件、`events.jsonl`、`spec.md`、`handoff.md`、
  `digest.md`、派生 `task-graph.json` 与票卡片；8 个 JSON Schema 与零依赖校验器。
- 原子写（临时文件 + fsync + `os.replace` + 最近成功内容镜像 `.bak`）、`flock` 排他锁事务、
  追加式审计日志（fsync）、租约（claim 超时可回收）、原子 claim。
- `amps recover`：清理残留 tmp、从 `.bak` 恢复损坏/缺失文件、释放过期租约（IN_PROGRESS→READY，
  IN_REVIEW→NEEDS_REPAIR）、修复 BLOCKED_HUMAN 与队列不一致、重建派生图，并报告证据不全、
  worktree 缺失、schema 错误；幂等且不篡改证据/熔断/队列。
- `amps doctor`、`scripts/validate_state.py`、`scripts/validate_skills.py`、`scripts/test_workflow.py`。
- 恢复与故障注入测试：写到一半失败、残留 tmp、文件损坏/缺失、双进程抢单、并发写、队列阻塞、
  熔断、上下文/迭代预算耗尽、worktree 被删、损坏授权文件 fail closed。

### 新增：Autopilot、决策协议与异步 Human Queue（v0.1 里程碑）

- `autopilot` 编排 skill 与 6 个阶段适配 skill（`auto-clarify`、`auto-spec`、`auto-slice`、
  `auto-build`、`auto-review`、`auto-retro`），原版 39 个 skills 原样保留于 `vendor/`。
- 决策账本四型：`fact`（需 source）、`precedent`（需 basis）、`reversible`、`one_way_door`
  （自动建 `H-nn` 并阻塞票）；`authorization` 被明确拒绝为决策类型。
- 异步人类队列：`escalate`（可带票）、`queue`、`resolve`（人类专用）；票级阻塞不冻结全流程。
- 证据链：`evidence add`（测试）、`evidence verify`（run 级）、`evidence list`、`verify`；
  提交要求最新测试证据 pass；评审 pass 要求独立评审者与最新测试证据 pass。
- 预算与熔断：九类失败类型与恢复指引；第二次失败强制 `strategy_switch` 决策；attempts 耗尽自动
  PARK + 升级；总失败/迭代预算耗尽熔断，仅人类可 `breaker reset`。
- 权限闸门：安全动作白名单、受控动作列表、人类授权（action/分支模式/仓库/过期/撤销）、
  仓库 `policy.json`、未知动作 fail closed；`state.json` 不参与权限判定。
- 自治等级 L0（Agent 不可 advance/unpark）/ L1 / L2（使用已授权受控动作）；不存在绕过权限的等级。
- 上下文管理：`context` 五种策略、`handoff` 文档、`resume` 恢复包、`since_reset` 建议阈值。
- 完整 feature / bug / research 工作流测试、DELETE/UPDATE 场景与 CLI 集成测试。

### 校验与文档

- `README.md`（总览、快速开始、命令速查、已知边界）、`DESIGN.md`（架构与取舍）、`AGENTS.md`
  （仓库开发指南）、`references/*`（Agent 行为参考）、`vendor/mattpocock-skills/VENDORED.md`。
- 全量测试 150+ 用例覆盖 unit / integration / recovery / safety / scenarios 五层。

## 未发布 / 后续可做

- 在真实 Harness 进程内运行端到端评测（当前仅验证到包装脚本、环境变量与安装脚本层）。
- 多 run 并发目录策略。
- 可选的只读 Web 看板（`amps --json` 已提供机器可读输出）。
