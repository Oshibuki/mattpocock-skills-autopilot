# Cursor 适配层

Cursor 用项目规则说明 Agent 行为，Runtime 通过签名凭据识别调用者。
`AMPS_ROLE=agent` 单独设置时不授予身份。当前适配为 `restricted`，`strong_identity=false`。

## 安装

```bash
scripts/install.sh --harness cursor
```

skills 复制到 `~/.cursor/skills/`（`--target` 可改）。然后把本目录的 `amps.mdc`
复制到项目的 `.cursor/rules/amps.mdc`。

## 自动合并

`scripts/install.sh --harness cursor --apply-config --project <项目>` 或 `amps harness apply --harness cursor`
会把 `amps.mdc` 放入 `<项目>/.cursor/rules/`（覆盖前保存原文件内容，卸载时恢复或删除）；卸载用
`amps harness uninstall --harness cursor`。

## 启动方式

```bash
amps init --goal "实现目标"
eval "$(amps identity env)"
amps agent register --id builder-1 --role builder
amps agent register --id reviewer-1 --role reviewer
amps-agent --agent builder-1 --role builder -- cursor .
```

这些命令由人类终端执行。独立 reviewer 使用对应 id 在另一个进程启动。
启动器传递 `AMPS_IDENTITY_TOKEN` 并移除人类凭据，Cursor 工具终端必须保留 Agent 凭据。
命令中的 `--agent` 与 `--actor` 必须匹配签名 id。
`amps-agent` 是进程启动器，不支持把 `amps-agent status` 当作 `amps status` 的替代命令。
`settings.amps.json` 维护规则文件引用的边界清单。真实 Cursor 工具进程的凭证传递仍需验收。

## 人类操作

在持有人类凭据的独立终端执行 `amps resolve`、`amps authorize` 与 `amps breaker reset`。
L0 的 `advance` 与 `finish` 也由人类执行。规则文本不能隔离同 OS 用户可读的 trust，
强隔离需要 OS 级控制。
