# 定义求解问题

在 `benchmarks/NAME/task.md` 说明求解器收到什么、需要返回什么、怎样判断是否合法，以及指标的单位和优化方向。用一个能手算的例子解释计分，有必要时再给一个边界反例。交互任务还要说明观测、隐藏信息和终止条件。

要用 AnySolvers 开展研究，在该 Markdown 文件顶部用 YAML 声明指标。例如，下面的周末排程任务最大化所选活动的总兴趣分。

```markdown
---
task_id: weekend-planning
objective:
  name: total_interest
  direction: maximize
---

# 周末活动排程

每场活动都有固定时间和兴趣分。选择时间互不重叠的活动，使兴趣分之和最高。
```

成本或耗时这类越小越好的指标用 `minimize`。实例有官方来源或划分时，在题面注明出处和使用条件。开发输入放在 `data/dev.jsonl`，基线和评分器分别放在 `know/baseline.py` 与 `env/evaluate.py`。

`task_id` 默认取题包目录名。标识符须以小写英文字母开头，可含小写字母、数字和连字符，总长最多 64 个字符。在项目根目录准备题包时，如果目录名含有空格、大写字母、下划线或中文，请像上例一样显式填写 `task_id`。
