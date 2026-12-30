# 参与开发

使用 Python 3.9 或更新版本。运行时和测试均使用标准库，无需安装第三方 Python 依赖。
Git 需在 PATH 中。开发规则见 [AGENTS.md](AGENTS.md)，模块设计见 [DESIGN.md](DESIGN.md)。

## 验证修改

在项目根目录运行以下命令。

```bash
python3 -B -m unittest discover -s tests -t .
python3 -B scripts/validate_skills.py
python3 -B scripts/test_workflow.py
```

新增行为先写失败测试，再实现，并覆盖相关失败路径。代码注释使用英文，面向人的文档使用中文，
skills 与 references 使用英文。不修改 `vendor/mattpocock-skills/`。

真实模型验收使用 `scripts/test_opencode.py`，需要本机已安装并配置 OpenCode。
该验收不在 GitHub Actions 中调用，以免依赖用户凭据或产生模型费用。

## 提交与发布

每个提交只处理一项改动，提交说明包含动机和验证结果。不要提交 `.amps/`、`.audit/`、
环境配置、凭据、缓存或临时输出。保留上游 LICENSE 和来源说明。

GitHub Actions 在推送和拉取请求上验证 Python 3.9 与 3.12。发布前核对 Actions 结果、
README 安装步骤、CHANGELOG 和验收报告。真实验收结论必须区分首次通过与恢复后通过。
