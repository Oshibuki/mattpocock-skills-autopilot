# Claude Code 适配层

本目录说明如何把 AMPS 装进 Claude Code。Runtime 通过签名凭据识别 Agent，
文件级保护依赖 Harness 或 OS。当前适配为 `restricted`，`strong_identity=false`。
同一 OS 用户可读 trust 的风险仍然存在。

## 安装

在 AMPS 仓库根目录执行：

```bash
scripts/install.sh --harness claude-code
```

脚本会把 `autopilot` 与 `auto-*` 适配层 skill 复制到 `~/.claude/skills/`，并复制
原版 Matt Pocock skills（`engineering`、`productivity` 两个目录）；若目标目录已有
同名原版 skill 则跳过，不覆盖你已有的版本。同时在 `~/.local/bin/` 生成 `amps`
与 `amps-agent` 两个包装脚本。后者由持有人类凭据的终端签发 Agent 身份并启动子进程。

## 配置权限边界

一条命令安装并合并配置：`scripts/install.sh --harness claude-code --apply-config --project <项目>`；
在项目里也可以用 `amps harness apply --harness claude-code`（卸载用 `amps harness uninstall --harness claude-code`，
只撤销工具写入的 `env.AMPS_ROLE` 与 `permissions.deny` 条目，并恢复原有值）。

把 `settings.amps.snippet.json` 合并进项目（或用户级）`.claude/settings.json`：

- `env.AMPS_ROLE = "agent"` 标记 Agent 环境，单独设置它不授予身份。
  Runtime 根据 `AMPS_IDENTITY_TOKEN` 拒绝 Agent 调用人类专用命令。
- `permissions.deny`：禁止 Agent 执行上述人类命令，并禁止写入
  `.amps/authorizations.json`、`.amps/policy.json`、`.amps/human-queue.json`、`.amps/events.jsonl`。
  规则按 Claude Code 的 `Bash(前缀:*)` 与 `Write/Edit(路径)` 语法书写，请按你所用
  版本的实际语法核对；片段只是起点，不是全部。

## 人类准备与启动

人类在独立终端初始化 run、导出凭据并注册各角色，再启动 Agent。

```bash
amps init --goal "实现目标"
eval "$(amps identity env)"
amps agent register --id builder-1 --role builder
amps agent register --id reviewer-1 --role reviewer
amps-agent --agent builder-1 --role builder -- claude
```

独立 reviewer 由人类在另一个进程中用对应 id 与角色启动。启动器向子进程传递
`AMPS_IDENTITY_TOKEN`，移除 `AMPS_HUMAN_TOKEN`。工具子进程必须保留 Agent 凭据。
命令的 `--agent` 与 `--actor` 必须匹配已签名 id。

人类继续在持有人类凭据的终端执行下列命令。

```bash
amps resolve H-01 --answer "active rows only"
amps authorize --action git_push --branch-pattern "feature/*" --repo my-app
amps breaker reset
amps autonomy --level L2
```

如果 Claude Code 的 Bash 工具与人类共用同一环境，至少保证 `permissions.deny`
覆盖人类命令；更稳妥的做法是让人类在独立终端操作。

## 验证

```bash
amps --version
claude          # 在项目里：/skills 应能看到 autopilot、auto-* 与原版 skills
```

Agent 第一次运行时读取 `autopilot`，运行 `amps --json status` 并继续当前阶段。
首次 `init`、注册和凭证签发由人类完成。L0 的 `advance` 与 `finish` 也由人类执行。
