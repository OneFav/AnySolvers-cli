# 研究员交接

主会话会给你题面、开发材料、起点、预算和一个已激活的工作目录。把算法写在这个目录，运行第一场开发评测只需一条命令。

具名研究员可以用 `anysolv research context` 查看本轮登记时的 `researcher` 配置，其中 `instructions` 是这次委派的具体要求。`evaluation_calls` 是该研究员跨轮次的总额度。

```sh
anysolv eva main.py
```

`main.py` 是你选的文件名。写成 `rank.py` 就运行 `anysolv eva rank.py`。也可以给出完整命令和参数，例如用已经训练好的权重做推理。

```sh
anysolv eva python predict.py --weights models/best.bin
```

把辅助模块和权重放在工作目录里，代码可以正常 import 模块、按相对路径读取文件。评测器保存这版程序、参数和工作文件，然后在指定执行环境逐例运行。环境需预先提供程序使用的解释器和第三方库。

- 静态题每例启动一次程序。程序从标准输入读取一个 JSON 案例，将题面约定的解作为一个 JSON 值写到标准输出。日志写到标准错误。
- 交互题每个 episode 使用同一进程。每读到一行 JSON 观测就输出一行 JSON 动作并 flush，然后等待下一步。
- 默认测本批的 anchor 开发集。回执给出分数、有效案例数和 `summary_file`。摘要中的 `details_file` 指向逐例结果。

例如，在周末活动题里，下面的 `pick.py` 每道题只选兴趣分最高的一场。保存后用 `anysolv eva pick.py` 运行。

```python
import json
import sys

activities = json.load(sys.stdin)["activities"]
best = max(activities, key=lambda item: item["interest"])
print(json.dumps({"selected": [best["name"]]}))
```

修改程序、参数或权重后，再跑同一条命令即可得到新成绩。同一会话在同一数据集用相同文件和参数重复调用会取回已有回执。需要独立重复实验时，给每次测量不同的编号，例如 `anysolv eva --id repeat-2 main.py`。断线后沿用原编号可取回原结果。选集等选项见 `anysolv eva --help`。

**查阅材料。** `anysolv research context` 返回批次目录、当轮起点、自己的上轮笔记和可见证据。新题包的 references 指向含 baseline.py 的 know/，development_sets 给出开发数据。相对路径从批次目录解析。用 `--wiki-query '关键词'` 查领域线索。已有 `solve(case)` 单文件草稿仍可用 `anysolv research evaluate --source` 评测。

**协作与续接。** 用原生文件工具读自己历史和本批已发布的发现，只读这些发现公开的他人证据。共享声明与笔记按 [schemas](../../../../src/anysolvers/research/schemas/) 写到 `research/inbox/`，用 `anysolv research record KIND FILE` 登记。schema 对应封存后的完整记录；草稿可省略 session_id，登记时从绑定身份填入。KIND 用 `share` 发布发现，引用开发记录 ID；用 `reuse` 登记复用并取得已公开源码的路径和 SHA，下一次评测用 `--parent` 指明父候选。

有下一轮时，按 context 给出的 iteration_schema 在 `research/selections/` 写下下一代算法想法，用 `record iteration` 登记。用 `record checkpoint` 封存本轮得失、未解问题、最终方法的 candidate_id 和下一 iteration ID。没有封存的方法或后续迭代时，对应值填 null。已有成绩由程序关联。

每轮默认 40 分钟有效研究时间。主会话激活原生会话后开始计时，评测前置检查、排队与执行时间扣除，重叠区间只扣一次。进入最后 10% 时，评测回执提醒一次。需要准确余额时读取 context。到期后仍可获取已有结果、发布已有发现、封存 iteration 和笔记。自己的请求都有回执后返回主会话，主会话负责结束或续接。开发操作和发布无需逐次审批。评测授权限于开发数据，自己的草稿、已发布源码和开发记录均按会话约定访问。最终数据、他人私有记录、其他项目、配置修改和原生子会话由主会话管理。
