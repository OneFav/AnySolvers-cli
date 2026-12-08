# 笔记续接与共享发现协作

主会话为本次运行选择 benchmark、登记起始想法，在本批预算内启动原生研究员，各研究员自行写算法、评测与交流。新的原生会话可以通过笔记接续上一轮。

1. 用 `anysolv research start STUDY/NNN --actor r1 --idea IDEA_ID` 登记研究员和首轮起点。后续轮次用 `--iteration ITERATION_ID` 指定上轮留下的方向。主会话按返回的 `spawn_options` 启动全新原生研究员，立即用 `anysolv research activate` 绑定真实 native_id。登记到激活之间的启动等待不计入有效研究时间。
2. 为研究员设置回执中的 `working_directory` 与 `environment`，让安装启动器的目录在 PATH 中。交接题面、开发材料、预算与[研究员说明](researcher.md)。初始 idea 或上轮 iteration 的完整起点封存在 `research/ideas/<session>.json`。研究员可以在工作目录写程序，直接用 `anysolv eva main.py` 测量，按需用 `anysolv research context` 查开发证据。
3. 每个 actor 独立推进。研究员可反复调试、运行新版本、发布发现、登记复用。运行时保障预算和执行槽；默认每轮 40 分钟有效研究时间，扣除前置检查、排队和执行。耗尽后保留读取结果、交接和收尾能力。
4. 研究员如有下一轮，提交 iteration，再封存 checkpoint。主会话确认原生会话结束、请求均已回应后调用 `anysolv research end`，轮次记录引用相应的已测源码与成绩。用该笔记的 iteration 开启下一轮。全部会话结束后审计并进入已获授权的最终选择、评测与报告。

原生进程丢失时使用 `anysolv research resume` 接替同一轮。交换意图写入后中断可用 `anysolv research reconcile-exchange` 补回；未完成的评测在原编号用 `anysolv result retry` 恢复。详见[恢复说明](../../../../docs/RECOVERY.md)。
