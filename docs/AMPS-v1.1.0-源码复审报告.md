# AMPS v1.1.0 — 源码复审报告

> 复审对象：当前工作树源码（commit `fb54774` 及状态描述文档更新）。
> 方法：**直接逐文件阅读源码**，不依据 CHANGELOG、README 或既有修复矩阵推断；对关键结论做小规模只读复现验证。
> 本轮为只读复审，未修改 Runtime 源码。

## 1. 总体裁决

v1.1.0 已完成主要信任与可靠性加固，但**尚未达到长时间无人值守验收条件**。
本轮发现 2 项 P0（真实 Harness 进程下的人类凭据暴露与 bootstrap 身份来源）、
7 项 P1（命令沙箱模块劫持、策略白名单绕过、持锁长时执行、并发租约/熔断卡死、
备份原子性、未评审提交进入 DONE）与若干 P2（schema 与实现不一致、审计坏行漏报）。

其中 P0 的根因是**同一 OS 用户下无法隔离 `.amps/trust/`**——这与 v1.1 已声明的信任边界一致，
但 `harness_config.py` 把 Claude Code / Codex 标为 `harness_isolated`，与真实进程能力矛盾。

## 2. 逐项发现

### P0

| # | 位置 | 复现与影响 | 最小修复 | 性质 |
| --- | --- | --- | --- | --- |
| P0-1 | `adapters/claude-code/settings.amps.snippet.json:25-31`、`adapters/codex/config.toml.snippet:4-5`、`runtime/harness_config.py:34-40` | Claude 片段仅 deny `Read/Write/Edit(.amps/trust/*)`，未拦 Bash：Agent 执行 `cat .amps/trust/human.token` 即得人类凭据，随后 `amps authorize/resolve` 全通，并可读取 `identity.key` 伪签 `runtime_executed`。Codex 片段未设 `inherit="core"`，默认继承全部环境变量，执行 `amps identity env` 后子进程继承 `AMPS_HUMAN_TOKEN`。 | Bash 禁读 `.amps/trust/*`、禁 `amps identity env`；Codex 设 `inherit="core"` 并排除 `AMPS_HUMAN_TOKEN`；移除 `harness_isolated` 强声明；长期方案把 trust 交独立 OS 用户或外部密钥托管。 | 真实漏洞（声明与配置不一致；同 UID 隔离边界已声明） |
| P0-2 | `runtime/loop.py:964-973` | bootstrap 仅检查 `AMPS_IDENTITY_TOKEN`、`AMPS_AGENT_ID`、`AMPS_ROLE` 三个环境变量；清空环境变量后对空工作区执行 `env -u ... amps init` 即生成 `human.token`。任何同 UID 进程均可成为人类身份的创建者。 | 绑定 OS 用户/一次性安装码，或明确声明“首次 `init` 等价于人类安装动作，工作区创建后不得由 Agent 侧触发”。 | 真实漏洞（bootstrap 身份来源缺失） |

### P1

| # | 位置 | 复现与影响 | 最小修复 |
| --- | --- | --- | --- |
| P1-1 | `runtime/executor.py:105-107,148` | `python3 -m pytest` / `-m unittest` 时 cwd 位于 `sys.path[0]`：在项目根放 `pytest.py`（内容 `raise SystemExit(...)`）即劫持测试模块，且 `workspace_tree` 前后稳定、签名通过。已实测复现：`HIJACKED_PYTEST_MODULE`。 | `build_child_env` 增加 `PYTHONSAFEPATH=1`（实测可阻断）。 |
| P1-2 | `runtime/executor.py:123-125`、`schemas/policy.schema.json:6-36` | `policy.allowed_commands` 在 `_trusted_argv0` 之前判定并返回 `run_tests`，且该键被 schema 禁止。若人类策略写入 `["python3","-c",...]`，可绕过白名单；合法策略又会被 `doctor` 误报。 | 对 `allowed_commands` 仍强制 `_trusted_argv0` 与高风险门禁；在 schema 中定义该字段或移除运行时分支。 |
| P1-3 | `runtime/api.py:450-490,490-520` | `evidence_run` / `evidence_verify_run` 在 `with self.ws.lock():` 内执行最长 1800s 子进程；期间其他 Agent 的 `status`/`heartbeat`/`claim` 在 15s 锁超时后全部失败，本票租约也可能过期。 | 执行期释放 `run.lock`，写回证据前重验 ticket 状态与租约。 |
| P1-4 | `runtime/budget.py:64-72,178-188` | 迭代预算熔断后 `reset_breaker` 只清 `circuit_open` 与 `total_failures`，不清 `counters.iterations`；下次 `claim` 立即再次熔断，永久卡死。 | 按熔断原因重置对应计数器。 |
| P1-5 | `runtime/task_graph.py:226-247`、`runtime/scheduler.py:7` | 仅 `IN_PROGRESS` 过期租约在 `claim` 时回收；reviewer 崩溃后 `IN_REVIEW` 不在 `CLAIMABLE_STATUSES`，也不被自动回收，无人值守永久停滞（须外部 `amps recover`）。 | claim/next 自动回收过期租约（`IN_REVIEW → NEEDS_REPAIR`）。 |
| P1-6 | `runtime/util.py:70-88`、`runtime/recovery.py:60-74` | `atomic_write_text` 先 `os.replace` 主文件再 `_write_backup` 镜像 `.bak`；崩溃可留下截断 `.bak`，主文件再损坏时 `recover` 抛 `StateError` 无法自愈。 | `.bak` 用 `mkstemp + fsync + replace`，并 fsync 目录。 |
| P1-7 | `runtime/evidence.py:363-376`、`runtime/api.py:737-742` | worktree 票只验 `is_ancestor(reviewed_commit, HEAD)`：合并 C1 后在 main 直接追加未评审提交 C3，再 `verify-run` + `finish` 仍通过，未评审代码进入 DONE。 | 校验 `reviewed..HEAD` 不含未评审提交，或要求 HEAD 树等于已评审提交的合并结果。 |

### P2

- `runtime/identity.py:230-245`：`verify_agent_token` 检查 token 内 `exp`，未比对 `issued/<jti>.json` 的 `expires_at`；持有 key 时可重签同 jti 延长有效期（同 UID 可读 key 已是声明边界，属纵深防御缺口）。
- `runtime/api.py:216-763`：`classify`、`advance`、`set_spec`、`worktree_add/remove`、`recover`、`finish` 等公开方法未做 `_verify_actor`；`escalate/decide` 在 `actor="runtime"` 时跳过身份校验；`finish` 仅比对 actor 字符串。
- `schemas/authorization.schema.json:23-33` vs `runtime/permissions.py:32-40`：`run_untrusted_command` 缺枚举，CLI 写入后 `doctor` 误报。
- `runtime/recovery.py:76-77`、`runtime/store.py:216-219`：仅检查 `events.jsonl` 缺失，不检查坏行；审计截断仍报 `ok=True`。
- `runtime/human_queue.py:89-110`、`runtime/task_graph.py:468-488`：drop 生成的下游人工项在 `resolve` 时忽略 answer，选择 "drop" 仍置 READY。
- `runtime/harness_config.py:82-88`：忽略 `CODEX_HOME`；Claude deny 保护 `.amps/tests.json` 而实际证据在 `.amps/evidence/`，漏护 outputs 与 worktrees。

## 3. 下一阶段验收就绪度

| 验收项 | 源码就绪度 | 阻塞发现 |
| --- | --- | --- |
| Claude Code / Codex / Gemini / Cursor / OpenHands 真实进程测试 | 未就绪 | P0-1（trust 暴露与 Codex 环境继承）、P2（CODEX_HOME、evidence 路径） |
| 同 OS 用户身份冒用与凭证窃取测试 | 未就绪 | P0-1、P0-2、P2（token 过期比对） |
| 命令执行沙箱对抗性测试 | 未就绪 | P1-1（`PYTHONSAFEPATH`）、P1-2（策略白名单）、P1-3（持锁执行） |
| 多 Agent 长时间并发运行与恢复测试 | 未就绪 | P1-3、P1-4、P1-5、P1-6 |
| 最终交付版本端到端一致性测试 | 未就绪 | P1-7、P2（schema 与坏行） |

## 4. 建议的最小修复顺序（不扩张功能）

1. **P0-1 / P0-2**：消除 `harness_isolated` 与真实进程的矛盾，补 Bash deny / Codex 环境过滤，明确 bootstrap 身份来源。
2. **P1-1 / P1-2 / P1-7**：三处单行级高价值修复（`PYTHONSAFEPATH=1`、策略白名单顺序、reviewed..HEAD 一致性）。
3. **P1-3 / P1-4 / P1-5 / P1-6**：支撑长时间无人值守的并发与持久化修复。
4. **P2**：schema 对齐、审计坏行告警、API 身份校验补全。
5. 全部修复后，再进入用户列出的 5 项真实进程与长时间验收。

## 5. 修复闭环记录（按修复顺序执行，全部 TDD 红→绿）

| 步骤 | 发现 | 修复 commit | 回归测试 |
| --- | --- | --- | --- |
| 1 | P0-1 Claude Bash 可读 trust、Codex 环境继承、`harness_isolated` 声明矛盾 | `a48a393` | `tests/v11/test_v11_source_review.py::test_claude_deny_blocks_bash_trust_read_and_identity_env`、`::test_codex_snippet_restricts_environment_inheritance`、`::test_no_harness_claims_os_identity_isolation` |
| 1 | P0-2 任意进程可清空环境变量 bootstrap 人类凭据 | `a48a393` | `::test_bootstrap_requires_installer_code`、`::test_bootstrap_install_code_is_single_use` |
| 2 | P1-1 `python -m` cwd 模块劫持 | `a1008c5` | `::test_python_m_module_cannot_be_hijacked_by_project_file` |
| 2 | P1-2 `allowed_commands` 绕过与 schema 冲突 | `a1008c5` | `::test_policy_allowed_commands_cannot_bypass_trusted_argv0`、`::test_authorization_schema_accepts_run_untrusted_command` |
| 2 | P1-7 合并后未评审提交进入 DONE | `a1008c5` | `::test_unreviewed_commit_after_merge_blocks_final_version` |
| 3 | P1-3 持锁执行阻塞其他 Agent | `b1e4517` | `::test_evidence_run_releases_run_lock_during_command` |
| 3 | P1-4 熔断重置后永久卡死 | `b1e4517` | `::test_reset_breaker_allows_next_claim` |
| 3 | P1-5 IN_REVIEW 过期租约不回收 | `b1e4517` | `::test_expired_in_review_lease_is_auto_reclaimed` |
| 3 | P1-6 `.bak` 非原子写 | `b1e4517` | `::test_backup_is_atomic_before_primary_replace` |
| 4 | P2 凭证记录过期、签名字段、审计坏行、drop 决策、CODEX_HOME、runtime actor | `0734635` | `SourceReviewStep4Test`（6 项） |
| 5 | 并发、端到端一致性与身份攻击矩阵 | `511c7dc` | `tests/v11/test_v11_acceptance.py`（4 项） |

### 真实进程验收结果

| 项目 | 结果 |
| --- | --- |
| 安装器 `--harness all --apply-config` | 一次性 `install.code` 生成、5 套配置写入、`amps init` 消费安装码并创建 trust |
| Gemini CLI 0.74.1 真实进程 | `gemini skills list` 实测加载 **34/34** skills（7 适配器 + 27 upstream） |
| Codex CLI 0.180.0 真实进程 | `config.toml` 解析通过；无 API key 无法进入模型推理（`Not logged in`） |
| `amps-agent` 可信启动器 | 签发 agent 凭证并成功执行 `amps status`，人类凭据未传递 |
| Claude Code / Cursor / OpenHands | 当前环境无可用 CLI 或登录凭据，未做真实进程推理验证 |
| 多进程并发与恢复 | 3 进程抢票仅 1 成功；证据命令执行期间 run.lock 可被其他进程获取；端到端 DONE 与 digest 一致 |

## 6. 已声明的信任边界（非本轮新增漏洞）

- 同 OS 用户可读 `.amps/trust/` 或任意写 `.amps/` 即可伪造凭证；Runtime 不提供 OS 级隔离。
- Cursor / Gemini / OpenHands 为 `restricted`、`strong_identity=false`。
- flock 不可重入；worktree 缺失仅告警；rebase/squash 合并会被 `is_ancestor` 阻断（设计取舍）。
