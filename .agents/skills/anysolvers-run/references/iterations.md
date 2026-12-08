# 根据开发证据续接研究

研究员根据观察写出下一代算法改动和可验证的预测。用本批已封存的开发评测 ID 引用证据，父候选已有开发测量时至少引用其中一次。challenge、probe 和失败结果可作为诊断。使用其他研究员的方法时，先通过公开发现登记复用。可选的领域 wiki 摘录用于启发假设。

将想法按 [iteration 格式](../../../../src/anysolvers/results/schemas/iteration.json) 写入批次的 `research/selections/`。绑定 `ANYSOLVERS_RUN` 和 `ANYSOLVERS_SESSION` 后即可登记。

```sh
anysolv research record iteration research/selections/next.json
```

在本轮最后的 checkpoint 中，用 `next_iteration_id` 指向下一轮起点，用 `candidate_id` 标明本人本轮采用的候选。可以保留自己早先一轮的方法，无候选时填 null。新会话读取封存的笔记与迭代。

主会话结束会话时，程序自动生成 `research/reports/<session>.json`，绑定起始想法、checkpoint、源码身份及已封存开发测量。下一轮可直接开始。如需另附一份便于人阅读的方法说明，可用 `anysolv result method-report-context` 查看源码与格式，再用 `anysolv result method-report-submit` 登记说明。测量程序负责写入分数与覆盖。
