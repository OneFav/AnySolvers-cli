# 冻结最优候选与最终评测

结束研究员会话并处理未决测量后，主会话绑定 `ANYSOLVERS_RUN`，调用 `anysolv result select`。程序按任务目标方向，筛选完整、全合法、清理已确认的非 probe 固定 anchor 成绩；同分依次按源码 SHA-256 和评测 ID 排序。结果写入本批状态，包括候选、对应开发评测、源码身份及冻结时间。

用户已授权最终测试且 `final.authorized` 已登记时，用 `anysolv result measure` 在预封存的最终集分别评测基线与冻结候选。终测使用冻结时的源码，结果写入 `final/evaluations/`。研究员的反馈始终来自开发集。

例如，`anysolv result measure trial/001 --candidate baseline --dataset final --evaluation baseline-final` 测量该批的基线。批次编号也可用 `--run trial/001` 指定，或从 `ANYSOLVERS_RUN` 读取。

报告写入批次的 `final/`，说明任务、数据来源、基线、预算、覆盖、合法率、质量和失败原因。分别标明开发成绩及独立最终成绩，全组合法时才给出全组质量均值。最终测试未获授权或运行提前结束时，交付已有证据并说明缺项。

用[报告格式](../../../../src/anysolvers/results/schemas/report.json) 引用已完成测量，用[图表格式](../../../../src/anysolvers/results/schemas/figure.json) 记录基于同批证据绘制的图及其数据文件。以下示例使用已绑定的批次。

```sh
anysolv result deliver report final/report.json
anysolv result deliver figure visualization/quality.json
```

图、制图数据及其清单都放在 `visualization/`。有助于解释结果时，直接用 Python 对已有测量绘图。
