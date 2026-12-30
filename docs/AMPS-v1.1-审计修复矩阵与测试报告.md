# AMPS v1.1 — 审计修复矩阵与测试报告

## 1. 范围与基线

| 项目 | 值 |
| --- | --- |
| 基线版本 | AMPS v1.0.0（commit `a7e325d`，178 个测试全绿） |
| 目标版本 | AMPS v1.1.0 Trust & Reliability Hardening |
| 原始审计记录 | `AMPS-源码审计报告-2026-12-29.md`（未修改） |
| 开发方法 | 严格 TDD：先提交失败回归测试 `2f3f1de`，再逐项实现；不删除、跳过或弱化既有测试 |
| 验收性质 | 身份 / 权限 / 证据 / 版本 / 恢复 / 执行 / 审计 7 项全部有对应回归测试 |

## 2. 审计发现 → 修复 commit → 回归测试映射

| # | 审计发现（严重度） | 修复内容 | 修复 commit | 回归测试 |
| --- | --- | --- | --- | --- |
| P0-1 | READY 票可预置有效测试证据 | `evidence_add` 标记 `reported` 且 `submission_eligible=False`；`submit`/`review` 只接受签名 `runtime_executed` | `e4b698e`, `18888ef` | `tests/v11/test_evidence_lifecycle.py`, `tests/v11/test_executed_evidence.py::test_reported_evidence_cannot_submit_or_review` |
| P0-1 | 无 evidence epoch，reopen 后可复用旧证据 | ticket 新增 `evidence_epoch` / `evidence_frozen`；`claim` 与 `reopen` 递增 epoch；证据与 `submit`/`review` 按当前 epoch 校验 | `e4b698e` | `tests/v11/test_evidence_lifecycle.py` 全组 |
| P0-1 | IN_REVIEW 阶段可注入证据污染评审 | `IN_REVIEW` 冻结证据写入；`submit`/`review` 校验版本与签名 | `e4b698e`, `18888ef` | `tests/v11/test_evidence_lifecycle.py::test_in_review_evidence_is_frozen` |
| P0-1 | `reopen` 任意角色可调用 | `reopen` 限定 `reviewer`/`architect`，并绑定签名身份 | `e4b698e`, `7ddac8e` | `tests/v11/test_identity_permissions.py` |
| P0-2 | `Runtime` 默认 `human` 属 fail-open | 无可信身份即拒绝；`AMPS_ROLE` 单独不授予身份；`AMPS_AGENT_ID` 仅做主体绑定不做身份认证 | `7ddac8e` | `tests/v11/test_identity_permissions.py`, `tests/integration/test_cli.py::test_agent_role_refuses_human_only_commands` |
| P0-2 | 未配置 Harness 获得人类权限 | `harness status/apply` 区分 `restricted` 与 `strong_identity=false`，安装器输出阻断警告 | `37a5ee9` | `tests/unit/test_harness_config.py`, `tests/integration/test_cli.py::test_harness_command_applies_and_removes_project_config` |
| P0-2 | 损坏权限配置抛出不可解释异常 | `check_gate` 捕获损坏的 `authorizations.json`/`policy.json`，返回结构化 `allowed=False` | `7ddac8e` | `tests/safety/test_fault_injection.py::test_corrupted_authorizations_fail_closed`, `tests/v11/test_identity_permissions.py` |
| P0-3 | Agent 自注册 reviewer、`--agent` 冒用身份 | 可信启动器 + HMAC 签名凭证；`amps-agent` 由人类凭据签发短期 agent token；Runtime 将 `--agent` 绑定签名主体；禁止 Agent 注册与 bootstrap 人类凭据 | `7ddac8e`, `1f99fbc` | `tests/v11/test_identity_permissions.py`, `tests/v11/test_attack_scenarios.py::test_agent_init_cannot_bootstrap_human_credential`, 多进程攻击测试 |
| P0-3 | `park`/`unpark`/`reopen` 不验证角色 | Runtime API 统一 `_verify_actor` 与角色检查 | `e4b698e`, `7ddac8e` | `tests/v11/test_identity_permissions.py` |
| P0-4 | 无 Runtime 执行证据，自报退出码 | 新增 `amps evidence run` / `verify-run`；捕获真实 stdout/stderr/exit_code/耗时/哈希并签名；`evidence add/verify` 降级为诊断接口 | `18888ef`, `1f99fbc` | `tests/v11/test_executed_evidence.py`, `tests/v11/test_attack_scenarios.py::test_reported_verification_cannot_pass_retro_gate` |
| P0-4 | 未绑定 Git commit/tree hash | 版本快照含 `git_commit`、`git_tree`、`workspace_tree`；执行前后稳定性校验；`submit`/`review`/RETRO/`finish` 强制版本匹配 | `18888ef`, `8b88a09`, `1f99fbc` | `tests/v11/test_executed_evidence.py::test_code_version_change_invalidates_evidence`, `tests/v11/test_attack_scenarios.py::test_dirty_tree_after_review_blocks_integration` |
| P0-4 | 证据执行接口不能成为任意 Shell 入口 | argv 白名单 + 权限 Gate（`run_untrusted_command`）、固定 PATH、环境过滤、cwd 限制、超时/CPU/文件大小、argv[0] 可信来源 | `18888ef`, `1f99fbc`, 本版 | `tests/v11/test_executed_evidence.py`, `tests/v11/test_attack_scenarios.py::test_absolute_path_argv0_outside_trusted_interpreter_is_rejected`, `::test_evidence_run_does_not_load_sitecustomize_or_caller_path` |
| P1 | `recovery` 丢失关键任务图报 `ok=True` | 关键文件缺失且无备份时重建默认值并返回 `ok=False`；审计日志缺失也告警 | `512517f` | `tests/v11/test_recovery_and_consistency.py` |
| P1 | 缺少 base/result/reviewed commit | ticket 新增三段 commit 链，`INTEGRATE` 与 `finish` 校验最终版本一致性 | `8b88a09` | `tests/v11/test_recovery_and_consistency.py` |
| P1 | DROPPED 依赖静默解锁 | 丢弃依赖票时创建人类队列显式决策项 | `512517f` | `tests/v11/test_recovery_and_consistency.py` |

## 3. 独立 Reviewer 审查闭环

| 轮次 | 发现 | 状态 | 依据 |
| --- | --- | --- | --- |
| 第一轮 | `executor.py` argv 白名单受 PATH/PYTHONPATH/sitecustomize 影响 | 已闭环 | `1f99fbc` 固定 PATH、移除 PYTHONPATH、设置 `PYTHONNOUSERSITE=1` |
| 第一轮 | `verify_final_version` 只比 commit；`evidence verify` 仍自报 | 已闭环 | `1f99fbc` 签名验证 + 版本匹配；自报 verify 降级诊断 |
| 第一轮 | `amps init` 无 state 时无条件 bootstrap human；Claude deny 缺 Bash 规则 | 已闭环 | `1f99fbc` 拒绝 agent 环境变量；补 `Bash(rm:*)` 等规则 |
| 第一轮 | `version.root_for` 的 worktree 路径未限注册目录 | 已闭环 | `1f99fbc` 限定 `.amps/worktrees/<T-id>` |
| 第二轮 | argv[0] 按 basename 判定，绝对路径仍可过白名单 | 已闭环 | 本版 `_trusted_argv0` 仅允许纯命令名、固定 PATH 二进制与当前 Runtime 解释器 |
| 第二轮 | worktree 路径未规范化 `..`，可逃逸至 `.amps/trust`；未防 symlink | 已闭环 | 本版 `worktree_root` 词法规范化 + 解析后目录包含校验 |
| 第二轮 | Claude deny 漏 `rm -f` 与删 trust/state 变体 | 已闭环 | 本版 deny 覆盖 `rm`/`rm -f`/`unlink`/`shred` 与 `.amps/trust/**`、`.amps/state.json` 等 |
| 第二轮 | worktree 票未与最终集成树比对 | 已闭环 | 本版 `version.is_ancestor` 校验 `reviewed_commit` 已合入最终 HEAD |

## 4. 完整测试报告

```text
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

| 指标 | 基线 v1.0 | v1.1 最终 |
| --- | --- | --- |
| 测试总数 | 178 | 245 |
| 失败 / 错误 | 0 / 0 | 0 / 0 |
| 新增回归测试 | — | 67（含 `tests/v11/` 全组、源码复审修复与验收测试） |
| 原始审计记录 | 未改动 | 未改动 |

覆盖分组：`tests/unit`、`tests/integration`、`tests/recovery`、`tests/safety`、
`tests/scenarios`、`tests/v11`（证据生命周期、身份权限、Runtime 执行证据、恢复一致性、
多进程攻击与故障注入、源码复审修复、多进程并发与端到端验收）。所有测试使用真实 Runtime
执行证据，不再依赖自报退出码；测试 HOME 与安装码隔离，不依赖用户真实 `~/.amps/install.code`。

真实进程验收：Gemini CLI 0.74.1 实测加载 34/34 skills；Codex CLI 0.180.0 配置解析通过；
`amps-agent` 可信启动器签发凭证并运行 `amps status` 成功；详见
`docs/AMPS-v1.1.0-源码复审报告.md`。

## 5. 未修复风险清单（已声明的信任边界，非 P0 漏洞）

1. **本地同权限进程**：签名密钥位于 `.amps/trust/identity.key`（目录 0700，文件 0600）。
   能以同一 OS 用户读取该目录或任意写入 `.amps/` 的进程可以伪造签名与凭证。
   身份真实性最终依赖 Harness/OS 文件与进程隔离，不由 Runtime 单独保证。
2. **受限 Harness**：全部 5 套 Harness 在同一 OS 用户下均标记 `restricted`、`strong_identity=false`；
   规则文本无法拦截 Bash 读取 `.amps/trust/` 或继承人类凭据，强身份必须依赖 `amps-agent` 与独立 OS 用户托管 trust。
3. **Git 历史篡改**：`git_commit` / `git_tree` 绑定基于当前仓库对象；若攻击者拥有仓库写权限并
   重写历史，需由外部签名提交或 CI 验证补充。
4. **系统 PATH 二进制**：白名单命令从固定 `/usr/local/bin:/usr/bin:/bin` 解析，信任该目录未被篡改。
5. **Claude Code 规则匹配粒度**：`deny` 规则依赖 Harness 对 Bash 命令字符串的匹配；包装器或
   变量拼接可能绕过文本匹配，仍需 OS 层隔离作为最终边界。

## 6. 验收性质对照

| 安全性质 | 证明方式 |
| --- | --- |
| 身份 | Agent 无法冒充 reviewer、自注册或使用 builder 凭证调用人类命令；多进程攻击测试通过 |
| 权限 | 缺失可信身份默认拒绝；损坏配置结构化拒绝；高风险命令需 Gate 授权 |
| 证据 | 禁止预置、注入与复用过期证据；仅签名 `runtime_executed` 可进入 submit/review/RETRO |
| 版本 | 证据绑定 Git commit/tree 与工作树摘要；评审 commit 必须合入最终 HEAD |
| 恢复 | 关键任务图缺失返回 `ok=False`；DROPPED 依赖需显式人类决策 |
| 执行 | 命令白名单、argv[0] 可信来源、cwd/环境/超时/资源限制、权限 Gate 阻断绕过 |
| 审计 | `events.jsonl` 记录身份签发、证据执行、提交、评审、reopen、drop 与升级事件 |
