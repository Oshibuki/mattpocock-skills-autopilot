# Codex 适配层

Codex 默认在项目沙箱里执行命令。AMPS 通过签名 Agent 凭据识别调用者。
`AMPS_ROLE=agent` 只作环境标记，单独设置它不授予身份。人类在独立终端操作人类命令。
当前适配为 `restricted`，`strong_identity=false`。

## 安装

```bash
scripts/install.sh --harness codex
```

默认把适配层与原版 skills 复制到 `~/.agents/skills/`（可用 `--target` 改），并在
`~/.local/bin/` 生成 `amps` 与 `amps-agent` 包装脚本。

## 环境变量

自动合并：`scripts/install.sh --harness codex --apply-config --project <项目>` 或
`amps harness apply --harness codex`（写入 `~/.codex/config.toml`，卸载用 `amps harness uninstall --harness codex`，
恢复原有 `[features]` / `[shell_environment_policy]` 内容）。

把 `config.toml.snippet` 合并到 `~/.codex/config.toml`：

```toml
[shell_environment_policy]
set = { AMPS_ROLE = "agent" }

[features]
omit_skill_descriptions = false
```

`omit_skill_descriptions = false` 是必须的：Codex 0.176+ 默认只在初始技能列表里给出
名称和路径，不展示 `description`，而 `autopilot` / `auto-*` 依赖描述做隐式选择。
（已在 Codex CLI 0.180.0 上用 `codex debug prompt-input` 验证。）

## 身份准备与当前接入限制

人类先执行 `amps init --goal "实现目标"`，再通过 `eval "$(amps identity env)"`
导出人类凭据，并注册 builder、独立 reviewer 与 coordinator。
可信启动器的调用格式为 `amps-agent --agent builder-1 --role builder -- codex`。
启动器签发 `AMPS_IDENTITY_TOKEN`，并移除子进程中的 `AMPS_HUMAN_TOKEN`。
命令的 `--agent` 与 `--actor` 必须匹配签名 id。

当前 `config.toml.snippet` 及自动合并配置会过滤 `AMPS_IDENTITY_TOKEN`。
因此，仅启动 Codex 进程仍不足以让工具子进程获得 AMPS 身份，真实工具进程接入尚未验收。
接入时必须保留 Agent 凭据，同时隔离人类凭据。未解决该过滤限制前，不能把配置解析或 skill 加载成功视为完整运行通过。

## 沙箱与权限

- 让 Codex 在项目工作区内运行（workspace-write），它需要读写 `.amps/` 下的状态
  文件与 `evidence/outputs/`；但 `authorizations.json`、`policy.json` 属于人类文件。
  Codex 的沙箱不提供按文件 deny 时，运行时校验无法替代文件隔离。签名 Agent 身份拒绝人类
  命令，`amps gate` 只认 `authorizations.json` 中 `granted_by=user` 且
  `source=explicit_user_instruction` 的记录，并核对 action / 分支 / 仓库 / 过期时间。
- 人类操作（`resolve`、`authorize`、`breaker reset` 等）在 Codex 之外的终端执行。
- L0 的 `advance` 与 `finish` 均由人类执行。强身份隔离需要独立 OS 用户或等价机制托管 trust。
- `amps gate` 的写操作（`git_push` 等）永远不自动执行；需要时由 Agent 提出、人类授权。

## 验证

```bash
codex
# 在会话里：让 Codex 读取 autopilot skill，执行 amps --version 与 amps status
# 非交互自检（Codex CLI 0.180.0 实测）：autopilot / auto-* 应出现在输出中
codex debug prompt-input | grep -o "autopilot"
```
