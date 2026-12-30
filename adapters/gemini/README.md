# Gemini CLI 适配层

## 安装

```bash
scripts/install.sh --harness gemini
```

默认把适配层与原版 skills 复制到 `~/.gemini/skills/`（可用 `--target` 改），并生成
`amps` / `amps-agent` 包装脚本。若你的 Gemini CLI 版本从其他目录读取 skills，使用
`--target <skills 目录>` 指定。

## 自动合并

`scripts/install.sh --harness gemini --apply-config --project <项目>` 或 `amps harness apply --harness gemini`
会把 `GEMINI.fragment.md` 以标记块写入 `<项目>/GEMINI.md`（重复执行幂等）；卸载用
`amps harness uninstall --harness gemini`，只移除标记块并还原原有内容。

## 角色隔离

Runtime 需要签名 Agent 凭据。人类在独立终端准备 run 与角色后启动 Gemini。

```bash
amps init --goal "实现目标"
eval "$(amps identity env)"
amps agent register --id builder-1 --role builder
amps agent register --id reviewer-1 --role reviewer
amps-agent --agent builder-1 --role builder -- gemini
```

并把本目录的 `GEMINI.fragment.md` 内容合并进项目的 `GEMINI.md`。该片段告诉模型：
人类专用命令与受保护文件不可触碰，需要人类决定时使用 `amps escalate`。
独立 reviewer 使用对应 id 在另一个进程启动。启动器传递 `AMPS_IDENTITY_TOKEN` 并移除
人类凭据，工具子进程必须保留 Agent 凭据。`--agent` 与 `--actor` 必须匹配签名 id。
`AMPS_ROLE=agent` 单独设置不授予身份。

人类操作（`amps resolve`、`amps authorize`、`amps breaker reset` 等）在另一个普通
终端执行，并提供人类凭据。L0 的 `advance` 与 `finish` 也由人类执行。
当前适配为 `restricted`，`strong_identity=false`，同 OS 用户可读 trust 的风险需 OS 级隔离处理。

## 验证

在 Gemini CLI 会话里让它读取 `autopilot` skill，运行 `amps --json status` 并说明
下一步。身份报错表示尚未完成凭据传递，不能视为接入通过。现有 skill 加载验证不等于模型端到端验收。
