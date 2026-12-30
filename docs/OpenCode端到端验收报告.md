# OpenCode 端到端验收报告

本文保留首次验收的失败与恢复记录。后续整改与全新项目首次通过结果见[验收整改报告](OpenCode验收整改报告.md)。

本轮使用真实 OpenCode v2.6.4 和用户默认模型 `magpie/group/code-split`，在隔离项目中完成双票交付。经过失败定位和恢复后通过，首次执行未直接通过。

## 执行结果

示例项目实现 CSV 导出库及模块命令行，使用标准库 unittest。外部脚本负责初始化、注册身份及分阶段启动进程，实际规划、改码、提交、评审和阶段推进均由 OpenCode 工具调用执行。

| 检查 | 结果 |
| --- | --- |
| 自动发现并加载 autopilot skill | 通过，规划日志包含 skill 工具调用 |
| 签名身份传入工具子进程 | coordinator、builder、reviewer 均成功调用 Runtime |
| 规划与切票 | feature 完整阶段，2 张依赖票 |
| 真实改码及测试 | 导出库 4 个测试，CLI 3 个测试，共 7 个通过 |
| 独立评审 | 两张票由独立 reviewer 进程评审通过 |
| 版本与证据 | 6 个本地提交，2 条最终通过的票级执行证据，2 条评审，1 条运行级验证 |
| 最终状态 | DONE，verify.ok=true，doctor.ok=true，Git 工作区干净 |
| 外部行为验收 | 严格 True 过滤、CSV 引号和 Unicode、包含归档、空输入表头、无效 JSON 退出码 2 均通过 |
| 项目基线 | 260/260 测试通过，skill 校验通过，脚本通过 Python 3.9 语法检查 |

## 失败与恢复记录

1. 第一张票直接运行测试通过，Runtime 中的 `python3 -m unittest tests.test_export -v` 失败。原始输出为 `ModuleNotFoundError: No module named 'tests'`。Runtime 启用 `PYTHONSAFEPATH=1`，改用 `python3 -m unittest discover -s tests -t . -p test_export.py -v` 后通过。恢复中记录环境事实并更新验证说明，没有关闭安全设置。
2. OpenCode 未先读取失败日志就修改了 CSV 换行形式并重试，仍失败。最终保留 E-01、E-02、E-03 共 3 条历史失败证据，E-04 与 E-05 为当前通过证据。该行为说明首次失败诊断仍需改进。
3. 验收脚本最初要求所有历史证据都合格，在项目已 DONE 时误报失败。已修复为校验每票最新证据，并明确记录历史失败数量。之前的失败结果文件仍保留。
4. 隔离 CLI 副本最初漏复制 `schemas/`，delivery 阶段真实 OpenCode 的 doctor 报错。补齐副本后，由新的真实 reviewer 进程重跑。最终日志记录 `schema_ok=true`、`errors=[]`，同时 verify 通过且 Git 工作区干净。
5. 脚本最初通过宿主源码进行外部状态检查，现统一使用与 Agent 相同的隔离 Runtime 副本。最终通过结论核对了真实工具返回的内部 `data.ok`。

## 可复用产物

- `scripts/test_opencode.py` 为可重跑脚本，支持 `--resume` 保留既有失败记录并恢复同一隔离项目。
- `docs/opencode-e2e-result.json` 保存结构化结果，记录 OpenCode 版本、模型、阶段、票状态、证据数量与外部验收项。
- 完整工具事件位于 `/tmp/amps-opencode-delivery-20261230/`，已过滤思考字段与凭据。该目录可能被临时目录清理机制删除。
- `planning.json` 记录 skill 发现与规划，`build-T-001.json` 记录首次失败，`build-T-001-resume-2.json` 记录恢复，`final-check.json` 记录最终真实工具检查。
- `.audit/opencode.tsv` 保存本轮执行与恢复决策。

重跑命令为 `python3 -B scripts/test_opencode.py --output-dir /tmp/amps-opencode-new-run`。运行需要已安装、已配置模型且可联网的 OpenCode，脚本不会安装依赖或更改用户模型配置。

## 验收范围和待办

通过范围是经过外部调度和恢复的串行双票真实交付。未证明首次无人干预成功、长时间并发稳定性或 OS 级身份隔离。独立 reviewer 使用相同模型配置，未做跨供应商复核。

首次验收未新增 OpenCode 安装适配器，后续已补齐，见整改报告。测试使用项目内 skill 目录和可信启动器接入，OpenCode 配置与权限规则参考[官方配置文档](https://opencode.ai/docs/config/)和[官方权限文档](https://opencode.ai/docs/permissions/)。

真实调用还暴露两处既有 CLI 提示过期，`runtime/loop.py` 的 claim 输出仍推荐 `evidence add`，`runtime/router.py` 的 SPEC 提示仍出现不存在的 `spec set`。这些问题已在后续整改中修复并补回归测试。
