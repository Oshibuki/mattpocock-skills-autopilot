# OpenHands 适配层

OpenHands 的 Agent 运行在容器或沙箱里。Runtime 通过签名 Agent 凭据识别调用者，
人类在独立终端执行人类命令。当前适配为 `restricted`，`strong_identity=false`。

## 安装

```bash
scripts/install.sh --harness openhands
```

默认把 skills 复制到 `~/.openhands/skills/`（可用 `--target` 改）。把
`microagent.amps.md` 复制到项目的 `.openhands/microagents/amps.md`，OpenHands 会
在相关任务中加载它作为仓库 microagent。

## 自动合并

`scripts/install.sh --harness openhands --apply-config --project <项目>` 或 `amps harness apply --harness openhands`
会把 `microagent.amps.md` 放入 `<项目>/.openhands/microagents/amps.md`；卸载用
`amps harness uninstall --harness openhands`。

## 运行时环境

人类先初始化 run、导出人类凭据并注册 builder 与独立 reviewer。
可信启动器的格式为 `amps-agent --agent <id> --role <role> -- <agent-process>`。
它签发 `AMPS_IDENTITY_TOKEN` 并移除子进程中的 `AMPS_HUMAN_TOKEN`。
将 Agent 凭据传递给容器内工具进程，并保证人类凭据不进入容器。
命令中的 `--agent` 与 `--actor` 必须匹配签名 id。
单独注入 `AMPS_ROLE=agent` 不授予身份。真实 OpenHands 进程的凭据传递仍需验收。

并把 AMPS 仓库的根目录加入 `PYTHONPATH`（或把 `scripts/install.sh` 生成的
`amps` / `amps-agent` 包装脚本所在目录加入 `PATH`）。容器内需要 Python 3.9+ 与
`git`，不需要额外的 Python 依赖。

## 权限边界

- OpenHands 的沙箱应只挂载项目工作区；`authorizations.json` 与 `policy.json`
  只允许人类在宿主机上修改（或通过只读挂载排除）。
- 人类在持有人类凭据的宿主机终端运行 `amps resolve`、`amps authorize` 与 `amps breaker reset`。
  签名 Agent 身份调用这些命令会被 Runtime 拒绝。L0 的 `advance` 与 `finish` 也由人类执行。
- `amps gate` 拒绝的受控动作（push、建远程 issue、部署等）不得由 Agent 绕过；
  需要时由 Agent `amps escalate`，人类授权后再执行。

## 验证

在 OpenHands 会话中让 Agent 调 `amps --version` 与 `amps --json status`；尝试
`amps authorize --action git_push` 应得到 `permission_denied`。
