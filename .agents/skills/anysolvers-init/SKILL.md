---
name: anysolvers-init
description: 把求解问题整理成可独立使用的 benchmark 题包，准备题面、评测输入、参考基线与评分环境，并通过 CLI 校验文件布局。
---

# 准备一个 benchmark

先从已有材料中确定输入输出、合法解、指标和优化方向。缺项会影响评分或数据使用许可时，再和用户确认。用一个可以手算的小例子把题讲清楚。

在项目的 `benchmarks/NAME/` 准备以下内容。需要空目录时可执行 `anysolv benchmark init NAME`。

| 放在哪里 | 写什么 |
| --- | --- |
| `task.md` | 题面、输入输出、约束、计分方式和样例。交互任务说明每一步能看见什么。 |
| `data/dev.jsonl` | 开发评测的输入，每行一条带 `case_id` 和 `input` 的记录。在线环境可以只存生成场景所需的种子或参数。其他划分各用一份 JSONL。 |
| `know/baseline.py` | 必备的参考解法，正式测量时作为独立的 Python 文件运行，入口为 `solve`。已获准使用的论文、笔记、已有解法等也放在 `know/`。 |
| `env/evaluate.py` | 必备的评测入口。需要在线生成场景或推进仿真时，可在同目录加入 `env.py`，从评分入口用 `from .env import …` 调用。 |

随后要用 AnySolvers 运行研究时，在题面开头声明指标和方向。数据写明来源及划分方式。静态和交互环境使用的回调见[评测接口](references/datasets.md)，题面示例见[问题建模](references/task.md)。

执行 `anysolv benchmark check NAME` 核对文件布局。交付用于研究的题包前，用 `anysolv benchmark check NAME --validate` 检查题面元数据、逐行验证数据，并运行题包提供的规则测试。评分器依赖单独的 Python 环境时，加 `--python /path/to/venv/bin/python`。交付题面、题包目录和实际检查结果。研究预算和起始想法属于之后的[研究批次](../anysolvers-run/SKILL.md)。
