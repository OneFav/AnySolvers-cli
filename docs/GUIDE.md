# 使用指南

本文介绍如何从零准备一个独立 benchmark 题包、配置算力与研究批次、委派原生研究员开展多轮开发评测、完成终局交付，以及基于方法版本机制定制自己的研究流程。完整命令行参数见 [CLI 命令手册](CLI.md)。

## 项目目录概览

AnySolvers 将**方法引擎**与**研究项目**分离：引擎提供可版本化的 Skill 与 CLI，项目存放具体的题目、方案、实验记录和领域知识。可以在仓库根目录直接开始，也可以通过 `ANYSOLVERS_PROJECT_ROOT` 指向任意独立的项目目录。

```text
<project_root>/
├── benchmarks/          # 独立可移植的题包，每道题一个目录
│   └── <name>/
│       ├── task.md
│       ├── data/
│       ├── know/
│       └── env/
├── plans/               # 跨批次复用的研究方案（YAML）
├── runs/                # 编号实验批次：runs/<study>/<nnn>/
│   └── <study>/
│       ├── .benchmarks/ # 紧凑题包的封存副本（用于复现与迁机）
│       └── <nnn>/
│           ├── run.yaml
│           ├── method.json
│           ├── state.json
│           ├── research/
│           └── final/
└── wiki/                # 跨批次沉淀的领域知识页
```

方法引擎目录（检出仓库或本机方法库快照）存放 `.agents/skills/`、`src/anysolvers/`、`examples/` 与 `docs/`。版本选择与路径解析规则见 [版本选择与路径](PATHS.md)。

---

## 一、准备独立题包（Benchmark）

一个紧凑题包用四个核心文件即可表达完整问题。以下路径均相对于 `benchmarks/<NAME>/`：

| 路径 | 必需 | 内容 |
| --- | --- | --- |
| `task.md` | 是 | 题面、输入输出格式、约束、计分规则、数据来源及至少一个可手算的例子 |
| `data/dev.jsonl` | 是 | 开发评测输入，每行一条 `{"case_id": "...", "input": ...}`；其他划分另存，例如 `data/final.jsonl` |
| `know/baseline.py` | 是 | 参考解法，实现 `solve(...)`。同目录可放置获准使用的论文、资料和其他参考实现 |
| `env/evaluate.py` | 是 | 可信评分或仿真入口。需要在线生成场景或推进仿真时，可在同目录新增 `env.py`，通过 `from .env import ...` 调用 |
| `env/fixtures.json` | 否 | 规则自检样例（合法解、非法输入、非法解/动作），用于校验评分器本身 |

将 `benchmarks/<NAME>/` 整个目录交给其他求解器即可直接复用这道题；创建与基础检查都不需要模型或运行配置。

```sh
anysolv benchmark init weekend
# 准备 task.md、data/dev.jsonl、know/baseline.py、env/evaluate.py 后检查布局
anysolv benchmark check weekend
```

### 题面元数据与评分协议

接入 Autoresearch 前，在 `task.md` 顶部通过 YAML Frontmatter 声明指标名称与优化方向（越小越好用 `minimize`）：

```markdown
---
task_id: weekend-planning
objective:
  name: total_interest
  direction: maximize
---

# 周末活动排程
...
```

- `task_id` 默认取题包目录名，须以小写英文字母开头，可含小写字母、数字和连字符（最多 64 字符）；目录名不满足该格式时需显式填写 `task_id`。
- 静态任务默认使用 `protocol: {kind: function}`，`env/evaluate.py` 实现 `validate_input(case)` 与 `score(solution, case)`，基线实现 `solve(case)`。
- 交互任务需在 Frontmatter 声明 `protocol: {kind: episode, max_steps: 100, action_wall_s: 1}`，`env/evaluate.py` 实现 `validate_input(case)`、`reset(case)`、`step(private_state, action)` 与 `score_episode(private_state, trace, case)`，基线实现 `solve(observation)`。

更多题面与回调细节见 [题面规范](../.agents/skills/anysolvers-init/references/task.md) 与 [评测接口规范](../.agents/skills/anysolvers-init/references/datasets.md)。

### 完整校验题包

投入研究前执行带 `--validate` 的检查，它会校验题面元数据、加载评分器、逐行验证输入、检查开发集与终测集是否重叠，并运行 `env/fixtures.json` 中的规则测试：

```sh
anysolv benchmark check weekend --validate
# 评分器依赖独立 Python 环境时指定解释器
anysolv benchmark check weekend --validate --python /opt/venvs/research/bin/python
```

---

## 二、配置研究批次与算力

每个实验批次的模型、研究员职责、算力目标、资源限制和预算都记录在 `runs/<STUDY>/<NNN>/run.yaml`。如果要跨批复用同一套配置，可以将其保存为项目中的 `plans/<name>.yaml`，或从仓库内置的 [配置示例](../examples/autoresearch.yaml) 出发。

### 研究员名单与双层预算

`schema_version: 9` 使用具名 `researchers` 名单，每个名字即委派时的 `--actor`：

```yaml
schema_version: 9
purpose: research
researchers:
  r1:
    model: gpt-6.1-sol
    reasoning_effort: high
    instructions: 从题包基线开始，在开发集比较候选程序，交接时记录可复现的结果。
    rounds: 1
    session_wall_s: 2400
    evaluation_calls: null
budgets:
  run_wall_s: 345600
  evaluation_calls: null
  probe_calls: 0
  max_cases_per_dataset: null
final:
  authorized: false
```

- `rounds` 与 `session_wall_s` 控制每位研究员的轮数及单轮有效研究时间（评测前置检查、排队与执行耗时会自动扣除，重叠区间不重复扣除）。
- `researchers.<actor>.evaluation_calls` 是该研究员跨轮累计的个人开发评测额度，`null` 表示该层级不限次数；整批的 `budgets.evaluation_calls` 同时生效。有限额度时需为基线与已授权的终测留出余量。
- `instructions` 会在委派时随启动材料原文交给研究员，用来表达方法分工、约束或交接偏好；运行时由 CLI 校验名单与数值预算。
- 数据策略默认是 `dataset_strategy: stratified-holdout`（预划集合）；如允许依据开发反馈在批内构造新 challenge 集合，可在顶层设置为 `dataset_strategy: feedback-challenges`。

### 执行环境（`compute.target`）

在 `run.yaml` 的 `compute` 段指定评测执行环境，研究员的 `anysolv eva` 与主会话的 `anysolv result measure` 使用同一目标：

1. **本地默认环境**（复用 CLI 所在 Python）：
   ```yaml
   compute:
     target:
       mode: local
   ```
2. **本地独立 Python 环境**（用于规则校验、评分器、函数式基线以及 `python`/`python3` 启动的候选）：
   ```yaml
   compute:
     target:
       mode: local
       python: /opt/venvs/research/bin/python
   ```
3. **SSH 远端主机**（可使用 SSH 别名或 `user@host`，省略 `python` 时远端默认调用 `python3`）：
   ```yaml
   compute:
     target:
       mode: ssh
       host: gpu-box
       python: /opt/venvs/research/bin/python
   ```

本地与 SSH 都会在独立的单例临时目录启动候选程序，仅传递必要的运行环境变量，隔离 `ANYSOLVERS_*` 控制变量与 shell 凭据。缺省 `compute.target` 的旧配置会回退至 `ANYSOLVERS_SSH_HOST` 与 `ANYSOLVERS_SSH_PYTHON`，均未设置时在本地运行。更多评测隔离与重试机制见 [评测说明](../.agents/skills/anysolvers-run/references/evaluation.md)。

### 初始化与检查批次

```sh
# 方式 1：使用内置示例方案创建首批实验（自动生成 trial/001）
anysolv run init trial --benchmark weekend --plan examples/autoresearch.yaml

# 方式 2：使用项目中的 plans/fast-search.yaml
anysolv run init trial --benchmark weekend --plan fast-search

# 方式 3：一次性实验，先手写 runs/trial/001/run.yaml 再初始化
anysolv run init trial/001

# 同一 study 下开启新的对照批次
anysolv run init trial --benchmark weekend --plan fast-search --new-batch
```

建批时会将所选方案复制到本批 `run.yaml`，同时将当前默认方法版本及完整 Git commit 写入 `method.json`；此后修改或删除原方案、切换本机默认方法都不会影响已有批次的续跑。

初始化后可用以下命令查看估算资源与批次状态：

```sh
anysolv run resources trial/001
anysolv status trial/001
```

---

## 三、委派、开发评测与多轮协作

主会话按 [编排 Skill](../.agents/skills/anysolvers-run/SKILL.md) 推进实验：先准备并登记起始想法（`research/ideas/`），确保开发基线已完成正式测量，再将具体轮次委派给研究员。

### 预览参数与正式委派

```sh
# 仅核对某位研究员的解析配置，不登记会话
anysolv run launch-spec --run trial/001 --actor r1

# 正式登记第一轮并获取启动参数、工作目录与环境
anysolv research start trial/001 --actor r1 --idea IDEA_ID

# 宿主启动原生研究员会话后，绑定平台返回的真实 native_id 并开始计时
anysolv research activate trial/001 --actor r1 --native-id NATIVE_ID
```

交接时，主会话应将 `research start` 回执中的 `working_directory`、`environment`、`researcher.instructions` 与 `researcher_guide` 一并交给原生研究员。后续轮次使用 `--iteration ITERATION_ID` 接续同一研究员。

### 研究员如何运行开发评测

在已激活的工作目录中编写求解程序后，直接执行 `anysolv eva`：

```sh
# 运行单个 Python 脚本
anysolv eva main.py

# 运行带参数的完整命令（辅助代码和权重随工作目录一并留档）
anysolv eva python predict.py --weights models/best.bin

# 使用显式请求 ID 做独立重复测量（默认按程序、文件和数据集内容复用回执）
anysolv eva --id repeat-2 main.py
```

- **静态任务**：每例启动一次程序，从标准输入读取一个 JSON 案例，向标准输出写入一个 JSON 解；日志输出到标准错误。
- **交互任务**：每个 episode 复用同一进程，每读入一行 JSON 观测就输出一行 JSON 动作并 flush，直至环境终止。
- 默认评测本批 anchor 开发集；返回分数、有效案例数及 `summary_file`（其中 `details_file` 指向逐例结果）。

### 查看材料、发布发现与交接

- 查看上下文、预算与领域资料：`anysolv research context`（可加 `--wiki-query "关键词"` 或 `--details`）。
- 登记协作与交接记录：按 `src/anysolvers/research/schemas/` 在对应目录写出草稿后，使用 `anysolv research record {share|reuse|iteration|checkpoint} FILE` 登记。
  - `share`：公开可复现的开发发现（引用开发评测 ID）。
  - `reuse`：跨研究员复用他人公开方案前登记复用，下一次评测用 `--parent` 标明父候选。
  - `iteration`：有多轮研究时记录下一代算法想法。
  - `checkpoint`：轮末封存本轮得失、最终候选 ID 与下一轮迭代 ID。
- 研究员所有请求取得回执后返回主会话，主会话执行 `anysolv research end trial/001 --actor r1 --status completed` 结束该轮。

详细交接约定见 [研究员操作说明](../.agents/skills/anysolvers-run/references/researcher.md)。

---

## 四、核验、选择候选与终局交付

所有研究轮次结束后，主会话在数据隔离约束下完成选型、终测与交付（详见 [终局指南](../.agents/skills/anysolvers-run/references/final.md)）：

```sh
# 1. 核验批次固定输入与全部研究交换记录
anysolv run check trial/001

# 2. 预览并按开发集证据冻结最佳合格候选
anysolv result recommendation trial/001
anysolv result select trial/001

# 3. 若 run.yaml 中 final.authorized 为 true，对基线与冻结候选运行终测
anysolv result measure trial/001 --candidate CANDIDATE_ID --dataset final --evaluation final-cand

# 4. 登记方法说明、报告或图表等交付物
anysolv result deliver trial/001 report final/report.manifest.json
```

如需将跨批次的可公开开发证据沉淀为项目领域知识，可配合 `anysolv sources`（读取并校验开发证据哈希）与 `anysolv wiki`（以乐观锁 `read` / `write --expect` 维护 `wiki/`）。

---

## 五、定制并版本化研究方法

若需要改变研究流程本身（例如修改研究员交接规则、共享策略、选择逻辑，或新增 CLI 能力），不要在运行中的批次直接改代码，而应通过方法版本机制创建独立草稿：

```sh
# 查看当前默认方法版本
anysolv method default

# 从默认版本开一个可编辑草稿
anysolv method fork default/v1 share-failures

# 在返回目录中编辑 .agents/skills/ 或 src/anysolvers/ 后对比改动
anysolv method diff default/v1 share-failures

# 保存为不可变版本（例如 share-failures/v1）
anysolv method save share-failures

# 将新版本设为本机默认，供后续新建批次使用（已有批次继续锁定原 commit）
anysolv method use share-failures/v1
```

具体扩展点与模块目录映射见 [模块开发与替换](MODULES.md) 和 [方法版本 Skill](../.agents/skills/anysolvers-method/SKILL.md)。

---

## 六、接手已有批次、修订评分器与故障恢复

- **日常接手**：先读 `runs/<STUDY>/<NNN>/run.yaml`，再执行 `anysolv status <STUDY>/<NNN>` 查看活跃会话、待回执评测、剩余预算与交付进度。
- **修订配置或评分器**：编辑本批 `run.yaml` 或题包 `env/evaluate.py` 后执行 `anysolv run resume <STUDY>/<NNN>`。工具会自动判断评分器变更级别——小改沿用原批（必要时标记旧评测待重算），已有研究记录的大改会生成新批次编号。
- **中断恢复**：
  - 缺失回执：`anysolv result reconcile --evaluation EVAL_ID`
  - 部分案例失败或中断补算：`anysolv result retry --evaluation EVAL_ID`（旧远端主机永久失联且已停机时加 `--remote-stopped`）
  - 原生研究员进程丢失：按原参数启动接替会话后执行 `anysolv research resume --actor ACTOR --native-id NEW_ID`
  - 交换记录或预检中断：`anysolv research reconcile-exchange`（取消未开始的预留请求加 `--cancel-request REQ_ID`）

完整恢复与迁机流程见 [迁机与故障续跑](RECOVERY.md)。
