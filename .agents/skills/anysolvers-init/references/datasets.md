# 评测环境与分层实例初始化

由主会话完成本模块：根据 task 的问题定义，接入现成真实数据，或构建合成/仿真场景，同时准备可信评测接口、基线与规则检查。登记程序只检查已准备的本地资产；它不会自行生成仿真器、下载数据或以合成数据替代缺失真实数据。研究阶段的运行与计分由 evaluation 完成。

## 题包中的四类内容

| 位置 | 内容 |
| --- | --- |
| `task.md` | 问题、目标、数据来源、划分依据和一条可手算的例子 |
| `data/dev.jsonl` | 开发输入。另设其他评测时可增加 `final.jsonl` 等划分 |
| `know/baseline.py` | 可运行的参考解法。论文、说明和其他参考实现放在同目录 |
| `env/evaluate.py` | 可信评分或仿真入口。在线场景可由同目录的 `env.py` 生成 |

每行实例形如 `{"case_id":"case-a","input":{"seed":7}}`。静态问题可直接给出整份输入。在线环境可以使用种子、初始状态和参数重建场景。每步哪些信息对求解器可见，由观测协议决定。真实数据保留原始来源、许可与官方划分，自建数据说明生成方式。

## 可执行评测接口

在 `env/evaluate.py` 实现下面相应的回调，参考解法在 `know/baseline.py` 实现 `solve`。评分器要调用同目录的模块，可以使用相对导入，例如 `from .env import make_scene`。其他求解器可在题包根目录用 `from env.evaluate import score` 导入静态评分器。在线生成场景的任务也能使用静态评分协议；只有求解器逐步观察并行动时才需要 episode 协议。

把评分用的资源放进 `env/`，用 `Path(__file__).parent / "weights.json"` 等路径读取。本地校验和评分沿用调用方的工作目录，SSH 作业使用暂存后的题包根目录，两个执行环境都保留评分器与资源之间的相对路径。

静态协议 `protocol: {kind: function}`：

```python
validate_input(case)                  # 不合法时抛出 ValueError
score(solution, case)                 # -> {score: finite_number, metrics: {}}
# 候选及基线：solve(case) -> JSON 解
```

交互协议 `protocol: {kind: episode, max_steps: 100, action_wall_s: 1}`：

```python
validate_input(case)
reset(case)                          # -> (private_state, observation)
step(private_state, action)          # -> (private_state, observation, done)
score_episode(private_state, trace, case)  # -> {score, metrics}
# 候选及基线：solve(observation) -> JSON 动作
```

评分结果可另含 trace 详情。observation 必须是 JSON 对象，done 必须是 bool。private_state 仅在可信环境中存在；策略进程只收到 observation。环境负责动力学、碰撞/资源约束、任务释放、终止和评分，算法不能自行决定这些规则。trace 的每步记录为 `{step,observation,action,next_observation,done}`，step 从 0 开始。响应时限与单案总预算共同生效；max_steps 是终止保护，不额外扩展计算预算。

本版本支持固定策略的交互评测，不自动承诺强化学习训练、GPU训练或额外依赖安装。需要训练时，应先明确训练/测试分离与预算，不能将训练隐藏进可信评分或擅自增加运行阶段。

## 验证与运行

`anysolv benchmark check NAME` 检查新题包中的必需文件，返回划分和内容摘要。需要规则自检时可编写 `env/fixtures.json`。其中 `valid` 提供输入和手算答案，`invalid_inputs` 提供非法输入，静态任务另给 `invalid_solutions`，交互任务给 `invalid_actions`。[规则测试格式](../../../../src/anysolvers/benchmark/schemas/fixtures.json)

接入研究时，在题面顶部的 YAML 中声明 objective.name 与 objective.direction。题包目录名不符合标识符格式时，填写 `task_id`。交互任务也声明 protocol 的 kind、max_steps、action_wall_s。执行 `anysolv benchmark check NAME --validate` 会加载评分器、运行已有的 fixtures、逐行验证输入并检查开发与终测划分是否重叠。可加 `--python /path/to/venv/bin/python` 使用题包的依赖环境。批次的正式测量使用自己的算力与预算。用 `anysolv run resources STUDY/NNN` 可获得基于集合大小和协议的估算。

## 清单式题包和批内新增数据

使用旧版 benchmark.yaml 的题包仍通过原有 manifest 指向数据、评分器、基线与 fixtures。本批追加的 challenge 保存在 `runs/STUDY/NNN/research/datasets/`，用 `benchmark_file: "@anchor"` 复用本批的评分环境。文件路径相对于交付根目录。按[数据集清单契约](../../../../src/anysolvers/benchmark/schemas/dataset.json)填写来源、生成方法、任务和父集合。有原始数据与转换器时，转换器的输出必须与交付的 JSONL 相符。登记命令为 `anysolv result deliver STUDY/NNN dataset research/datasets/DATASET_ID/manifest.json`。

## 用开发反馈构造困难实例

在研究计划或本批 `run.yaml` 顶层指定数据策略。默认的 `stratified-holdout` 使用预先划定的集合。下列策略允许根据开发反馈交付新的 `challenge`，沿用本批的评分器、预算建议和数据校验。

```yaml
dataset_strategy: feedback-challenges
```

修改已开始的批次时，先结束活跃会话，再于终局选择前运行 `anysolv run resume STUDY/001` 接受配置。

先从已授权的父开发集和候选测量中提出可证伪的主张，记录失败条件。在 `research/datasets/DATASET_ID/` 保存合法且可重放的实例、生成或筛选代码和 manifest。用 `benchmark_file: "@anchor"` 复用封存环境，`parents` 指向父集合，`generator.parameters` 记录构造参数、筛选依据、选择偏倚和相关评测 ID。真实记录须保留原始文件及转换器。

需要试探候选时，先登记探测集合，再用 `anysolv research evaluate --probe`。该调用同时计入评测和探测额度。用新 ID 交付筛选结果，把结论限定在明确的开发主张和已测案例；初始 anchor 和独立 final 维持各自用途。
