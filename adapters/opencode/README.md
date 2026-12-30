# OpenCode 接入

本适配器使用 OpenCode v2 的 `permissions` 数组，项目配置写入 `opencode.json`。

## 安装与启动

在可信人类终端执行以下命令。

```bash
scripts/install.sh --harness opencode --apply-config --project /path/to/project
cd /path/to/project
amps init --goal "实现需求"
eval "$(amps identity env)"
amps-agent --project . --agent coord-1 --role coordinator -- opencode
```

默认 skills 目录为 `${XDG_CONFIG_HOME:-$HOME/.config}/opencode/skills`，包装脚本默认写入
`$HOME/.local/bin`。使用 `--target` 和 `--bin-dir` 覆盖安装路径。首次 `amps init` 消耗
安装器在 `$HOME/.amps/install.code` 创建的一次性引导码。不要打印或提交引导码和身份凭据。

`amps-agent` 向 OpenCode 传入签名 Agent 身份并移除 `AMPS_HUMAN_TOKEN`。Agent 应先调用
`amps identity status` 核对主体，命令中的 `--agent` 和 `--actor` 必须与该主体一致。

## 配置合并与卸载

安装器保留已有 model、providers 和权限规则，仅追加缺少的 AMPS 规则。重复安装不会重复追加。
所有权记录写入 `<project>/.amps/harness-config.json`。若检测到 AMPS 添加的规则被修改或删除，
再次安装会保留用户配置并告警，需人工核对权限。

已有 `opencode.jsonc`、`.opencode/opencode.json` 或 `.opencode/opencode.jsonc` 时，安装器拒绝
自动合并，避免写入未生效的另一份配置。请手工核对实际配置，将
`opencode.amps.snippet.json` 的规则合并进去。v1 的 `permission` 对象同样需要先手工迁移。

```bash
scripts/install.sh --harness opencode --uninstall-config --project /path/to/project
```

卸载只删除 AMPS 添加且仍保持原样的规则。已有规则、用户新增设置和修改过的规则会保留；
无法识别的规则修改会产生告警。卸载不删除 skills 或包装脚本。安装和卸载均支持 `--dry-run`。

## 身份与权限边界

此适配器声明 `restricted` 和 `strong_identity=false`。权限规则限制直接读写 trust、手改状态及
若干人类专用命令。Runtime 仍负责签名主体、角色和门禁检查。

同一 OS 用户的 shell 仍能读取 trust 文件或重写命令，配置规则不提供 OS 级隔离。
强身份保护需要可信启动器与独立 OS 用户托管 trust。不要给 Agent 传入人类凭据。

## 真实验收

运行 `python3 -B scripts/test_opencode.py --output-dir /tmp/amps-opencode-new-run`。
脚本通过正式安装器在临时项目安装 skills、配置和可信启动器，依次启动 coordinator、builder
和独立 reviewer 进程，验证双票交付、最终 `verify`、`doctor` 和外部功能行为。
脚本沿用用户默认模型，不修改模型配置。运行需要已安装并配置好的 OpenCode 及模型访问权限。

配置语法参见 [OpenCode 配置文档](https://opencode.ai/docs/config/)和
[OpenCode 权限文档](https://opencode.ai/docs/permissions/)。验收范围和限制见
[端到端验收报告](../../docs/OpenCode端到端验收报告.md)。
