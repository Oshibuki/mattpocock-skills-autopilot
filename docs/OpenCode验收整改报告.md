# OpenCode 验收整改报告

根据[首次端到端验收报告](OpenCode端到端验收报告.md)完成整改。真实 OpenCode v2.6.4 在全新项目中首次通过，没有人工恢复。首次通过限于脚本固定编排的串行双票流程。

## 整改内容

| 验收发现 | 本轮改动 | 验证 |
| --- | --- | --- |
| claim 推荐诊断命令 evidence add | 改为 evidence run | 真实 CLI 输出回归 |
| SPEC 推荐不存在的 spec set | router 和门禁消息改为 spec --file | 从提示提取命令并导入真实文件 |
| INTEGRATE 推荐诊断证据 | 改为带身份的 evidence verify-run | 从提示提取命令并执行 |
| 执行失败后未先读日志就改实现 | run、verify-run、list 显示 output_path，先引导读日志和比较环境 | 真实导入失败日志可定位，discovery 通过后可提交 |
| 安全导入环境与直接运行不同 | skills 与 failure matrix 说明 PYTHONSAFEPATH=1 和 discover -s tests -t . | 保留保护和断言，真实验收无失败证据 |
| 缺少正式安装适配 | 新增 OpenCode v2 permissions 合并与卸载、XDG 路径、冲突拒绝 | 幂等、用户设置保留、规则修改告警、JSONC 冲突回归 |
| 手工复制漏 schema 和可信启动器 | 完整副本调用正式安装器，消费一次性引导码，使用安装的 amps-agent | 签名身份有效、人类凭据移除、缺失 schema 时 doctor 失败 |

配置合并保留已有 model、providers 和权限规则。卸载只移除本工具添加且仍保持原样的规则。
JSONC、另一处项目配置和 v1 permission 配置拒绝自动合并。步骤见[OpenCode 接入说明](../adapters/opencode/README.md)。

## 自动化验证

新增 13 条回归。修改前，提示与日志测试 4 条失败，runner 暴露缺少 manifest 和可信启动器，适配测试因 unknown harness: opencode 失败。修改后结果如下。

- `python3 -B -m unittest discover -s tests -t .`：273/273 通过，最终一轮 26.862 秒。
- `python3 -B scripts/test_workflow.py`：通过，状态到达 DONE。
- `python3 -B scripts/validate_skills.py`：通过，39 上游 skills、7 适配 skills、19 路由引用。
- 修改的 Python 实现和测试通过 Python 3.9 语法解析。

未修改 vendor，未引入第三方运行依赖。当前副本没有可用 Git 仓库元数据，没有创建提交或 PR。

## 真实复验

命令为 `python3 -B scripts/test_opencode.py --output-dir /tmp/amps-opencode-iteration-20261230-0330`。
沿用用户默认模型配置，没有指定或切换模型。外部脚本负责安装、初始化、注册身份和分阶段启动，规划、实现、提交、评审及推进由 OpenCode 执行。

| 阶段 | 结果 | 耗时（秒） |
| --- | --- | ---: |
| planning | 两张依赖票 READY，进入 BUILD | 133.50 |
| build-T-001 | 导出库 4 个测试通过，提交评审 | 89.80 |
| review-T-001 | 独立 reviewer 通过，票 DONE | 39.08 |
| build-T-002 | CLI 4 个测试通过，提交评审 | 67.86 |
| review-T-002 | 独立 reviewer 通过，票 DONE | 35.29 |
| delivery | 全部 8 个测试通过，运行 DONE | 45.98 |

最终 resumed=false，2 条票级执行证据通过、2 条独立评审、1 条运行级验证、4 个 Git 提交、0 条失败测试证据。
脚本检查 Runtime verify.ok=true、doctor.ok=true 和 Git 工作区干净后才判通过。
外部 5 类行为检查通过，包括严格 True 过滤、CSV 引号与 Unicode、包含归档、空输入表头、无效 JSON 退出码 2。

结构化结果见 [opencode-iteration-result.json](opencode-iteration-result.json)。完整阶段事件、stderr、状态和外部验收结果位于 `/tmp/amps-opencode-iteration-20261230-0330/`，已过滤思考字段和凭据。临时目录可能被清理。
上轮 `/tmp/amps-opencode-delivery-20261230/` 的失败和恢复记录未替换或删除。

## 验收边界

本次证明正式安装接入与固定外部编排下的串行双票首次交付。未证明长时间并发稳定性、OS 级身份隔离或跨供应商评审。独立 reviewer 使用独立进程及上下文，模型配置相同。
所有适配器仍为 restricted、strong_identity=false。Codex 工具子进程的 Agent 凭据过滤问题未在本轮处理。
