# CLI 命令手册

`anysolv` 是 AnySolvers 的确定性命令行启动器。它会按当前批次绑定的方法版本（或本机默认方法版本）加载对应命令实现。完整工作流与实践示例见 [使用指南](GUIDE.md)，版本解析规则见 [版本选择与路径](PATHS.md)。

## 调用方式与通用约定

- **标准调用**：安装启动器后执行 `anysolv <command> [subcommand] [options]`；在源码检出目录中未激活环境时，可使用 `.venv/bin/python -m anysolv <command> ...`。
- **查看实时帮助**：任意命令组及子命令均支持 `--help`，例如 `anysolv research --help`、`anysolv research start --help`。已固定到旧方法版本的批次会使用该版本自己的帮助文本与参数。
- **批次号解析**：大多数命令支持省略 `RUN`（形如 `STUDY/NNN`），按顺序从显式 `--run` / 位置参数、`ANYSOLVERS_RUN` 或当前研究员工作目录自动推断。
- **参数透传**：向外部命令传递参数（如 `anysolv eva`）时，可用 `--` 分隔 `anysolv` 选项与目标命令。
- **结构化输出**：除 `wiki read` 等文本命令外，CLI 默认向标准输出打印 JSON，便于脚本与 Agent 宿主解析。

## 环境变量

| 环境变量 | 作用 |
| --- | --- |
| `ANYSOLVERS_PROJECT_ROOT` | 指定独立研究项目的绝对根目录；未设置时默认使用当前项目/引擎目录 |
| `ANYSOLVERS_RUN` | 默认批次编号（`STUDY/NNN`），设置后可省去重复的批次参数 |
| `ANYSOLVERS_SESSION` | 默认研究员会话 ID，供 `research` / `eva` / `result method-report-*` 使用 |
| `ANYSOLVERS_METHOD_HOME` | 指定本机方法库绝对目录，默认为 `~/.local/share/anysolvers/methods` |
| `ANYSOLVERS_METHOD_COMMIT` | 在尚未建批的当前 shell 中固定方法版本 commit |
| `ANYSOLVERS_METHOD_REF` | 与 `ANYSOLVERS_METHOD_COMMIT` 配套的方法版本引用名（如 `default/v1`） |
| `ANYSOLVERS_ENGINE_ROOT` | 开发者临时覆盖本次调用使用的 AnySolvers 源码检出目录；日常保持未设置 |
| `ANYSOLVERS_SSH_HOST` | 兼容旧配置（未声明 `compute.target` 时指定 SSH 主机或别名） |
| `ANYSOLVERS_SSH_PYTHON` | 兼容旧配置（配合 `ANYSOLVERS_SSH_HOST` 指定远端 Python，默认 `python3`） |

## 命令总览

| 命令组 | 用途 |
| --- | --- |
| `anysolv benchmark` | 创建题包目录，校验题面、数据集、参考基线、评分器与规则测试 |
| `anysolv run` | 初始化、续接和核验编号研究批次，查看配置、资源估算与启动参数 |
| `anysolv status` | 查看批次当前轮次、活跃会话、待回执评测、剩余预算与交付进度 |
| `anysolv research` | 委派与管理研究员会话，读取开发上下文、评测、发布发现与交接记录 |
| `anysolv eva` | 在研究员工作目录直接运行程序或命令，返回开发集分数与记录路径 |
| `anysolv result` | 正式测量基线或冻结候选、选型、交付报告与图表、补登或重试评测 |
| `anysolv method` | 管理本机不可变方法版本与可编辑草稿，切换默认方法，查看批次绑定 |
| `anysolv sources` | 读取批次中可公开的开发证据并校验摘要哈希 |
| `anysolv wiki` | 初始化、读取并以乐观锁更新项目领域知识页 |
| `anysolv archive` | 按需将指定项目文件归档为内容寻址对象或恢复 |

---

## `anysolv benchmark`

独立于研究批次创建或核验可移植题包。

| 子命令 | 用法与参数 | 说明 |
| --- | --- | --- |
| `init` | `anysolv benchmark init NAME` | 在 `benchmarks/NAME/` 下创建 `data/`、`know/`、`env/` 目录 |
| `check` | `anysolv benchmark check BENCHMARK [--validate] [--python PATH]` | 检查必需文件布局；加 `--validate` 校验题面元数据、加载评分器、逐行验证数据、检查划分重叠并执行 `env/fixtures.json`；`--python` 指定校验所用 Python 解释器（须与 `--validate` 联用） |

`BENCHMARK` 可传 `benchmarks/` 下的名称、题包目录路径，或旧版 `benchmark.yaml` 路径。

---

## `anysolv run`

创建、配置、续接与核验编号研究批次（`STUDY/NNN`）。

| 子命令 | 用法与参数 | 说明 |
| --- | --- | --- |
| `init` | `anysolv run init [RUN] [--benchmark BENCHMARK] [--plan PLAN \| --config CONFIG] [--new-batch] [--researchers RESEARCHERS] [--rounds ROUNDS]` | 打开已有批次或创建新编号批次；`--plan` 接受 `plans/` 中的名称或项目相对 YAML（v9 具名研究员方案）；`--config` 接受项目相对配置文件（含旧版配置）；`--new-batch` 在同一 study 下开启新批 |
| `resume` | `anysolv run resume [RUN] [--scorer SCORER] [--scorer-change {auto,minor,major}]` | 采用修改后的 `run.yaml` 或修订后的评分器；默认 `auto` 自动判定小改或大改，必要时生成新编号 |
| `check` | `anysolv run check [RUN]` | 核验批次固定输入、方法实现与研究交换记录完整性 |
| `config` | `anysolv run config [RUN]` | 打印解析后的批次完整配置 |
| `resources` | `anysolv run resources [RUN] [--observed-wall-s S] [--observed-cpu-s S] [--observed-memory-mb MB] [--measurement-note NOTE]` | 依据题包数据集与实测基线估算算力限额与预算 |
| `launch-spec` | `anysolv run launch-spec [--config CONFIG \| --run RUN] [--role ROLE] [--actor ACTOR]` | 仅预览宿主启动参数（不登记会话）；带 `--actor` 时默认 `role=researcher`，否则为 `self` |

---

## `anysolv status`

```sh
anysolv status [RUN]
```

查看批次的算力目标、配置变更提示（`changes.action`）、各研究员轮次与会话状态、待回执评测、剩余个人与整批预算以及最终交付进度。

---

## `anysolv research`

管理研究员会话生命周期，并在开发阶段获取上下文、提交评测、发布发现与交接。

### 编排与生命周期（主会话）

| 子命令 | 用法与参数 | 说明 |
| --- | --- | --- |
| `start` | `anysolv research start [RUN] --actor ACTOR (--idea IDEA \| --iteration ITERATION) [--role ROLE]` | 登记研究员新轮次并返回工作目录、环境变量与宿主启动参数 |
| `activate` | `anysolv research activate [RUN] --actor ACTOR --native-id NATIVE_ID` | 绑定宿主返回的真实原生会话 ID 并开始计算有效研究时间 |
| `resume` | `anysolv research resume [RUN] --actor ACTOR --native-id NATIVE_ID [--stopped-at STOPPED_AT]` | 原生进程丢失时绑定接替会话 ID；提供 ISO 时间 `--stopped-at` 可扣除停机时长 |
| `end` | `anysolv research end [RUN] --actor ACTOR --status {completed,failed} [--native-id NATIVE_ID]` | 结束已停止的原生会话并封存该轮状态 |
| `audit` | `anysolv research audit [RUN] [--session SESSION]` | 审计研究交换记录完整性与未决请求（`pending_requests`） |
| `iteration-context` | `anysolv research iteration-context [RUN] [--actor ACTOR] [--wiki-query WIKI_QUERY]` | 读取准备下一轮迭代所需的开发证据与领域线索 |
| `reconcile-exchange` | `anysolv research reconcile-exchange [RUN] [--cancel-request ID]` | 补登中断的研究记录并清理失去进程的预检计时；`--cancel-request` 取消尚未执行的预留请求并释放额度 |

### 会话内开发与协作（研究员）

| 子命令 | 用法与参数 | 说明 |
| --- | --- | --- |
| `context` | `anysolv research context [RUN] [--session SESSION] [--wiki-query WIKI_QUERY] [--details]` | 返回批次目录、可见开发材料、预算余额与当轮配置；`--wiki-query` 检索领域知识页 |
| `evaluate` | `anysolv research evaluate [RUN] [--session SESSION] (--source SOURCE \| --manifest RELATIVE) --id REQUEST_ID --dataset DATASET_ID [--parent PARENT] [--evaluation EVALUATION_ID] [--probe]` | 冻结函数式单文件（`--source`）或已准备清单（`--manifest`）并在开发集上测量；请求 ID 不超过 54 字符 |
| `result` | `anysolv research result [RUN] [--session SESSION] (--id REQUEST_ID \| --evaluation EVALUATION_ID) [--details] [--case CASE_ID]` | 读取可见评测结果或检查待回执请求；可加 `--details` 或 `--case` 查看具体案例 |
| `findings` | `anysolv research findings [RUN] [--session SESSION] [--id REQUEST_ID]` | 列出本批已发布的开发发现或读取指定发现 |
| `record` | `anysolv research record {checkpoint,iteration,share,reuse} FILE [--run RUN] [--session SESSION]` | 将批次相对路径下的草稿登记为交接笔记、下轮迭代、共享发现或跨人复用声明 |
| `checkpoint` | `anysolv research checkpoint FILE [--run RUN] [--session SESSION]` | `research record checkpoint` 的快捷入口 |

---

## `anysolv eva`

研究员在已激活工作目录中运行候选程序并返回开发集成绩的快捷入口。

```sh
anysolv eva [options] FILE.py [args ...]
anysolv eva [options] -- COMMAND [args ...]
```

| 选项 | 说明 |
| --- | --- |
| `--dataset DATASET` | 指定开发集 ID，默认使用本批 anchor 开发集 |
| `--parent PARENT` | 声明该候选基于的父候选 ID（跨研究员复用需先登记 `reuse`） |
| `--id ID` | 覆盖由程序、工作目录文件与数据集自动生成的请求 ID（用于独立重复测量或断线取回） |
| `--probe` | 使用本批 probe 预算 |
| `--run RUN` | 显式指定批次编号（通常由工作目录自动推断） |
| `--session SESSION` | 显式指定研究员会话 ID（通常由工作目录自动推断） |

---

## `anysolv result`

由主会话执行正式测量、结果选型、终局交付与评测恢复。

| 子命令 | 用法与参数 | 说明 |
| --- | --- | --- |
| `measure` | `anysolv result measure [RUN] [--run RUN] [--candidate CANDIDATE] [--dataset DATASET] [--evaluation EVALUATION] [--probe] [--details EVAL_ID] [--case CASE_ID]` | 正式测量基线或冻结候选，或用 `--details` / `--case` 查看已有评测详情 |
| `recommendation` | `anysolv result recommendation [RUN]` | 按开发集证据预览符合条件的推荐候选 |
| `select` | `anysolv result select [RUN] [--candidate CANDIDATE]` | 冻结开发集上最佳合格候选；传入 `--candidate` 时校验其是否符合选择规则 |
| `deliver` | `anysolv result deliver [RUN] KIND MANIFEST` | 登记批次相对路径下的交付清单（如起始想法 `ideas`、追加 `dataset`、报告 `report`、图表等） |
| `reconcile` | `anysolv result reconcile [RUN] --evaluation EVALUATION` | 补登记已执行作业但本地缺失的评测回执 |
| `retry` | `anysolv result retry [RUN] --evaluation EVALUATION [--remote-stopped]` | 在原评测 ID 下补算中断或部分失败的案例；旧远端失联且已停机时加 `--remote-stopped` |
| `method-reports` | `anysolv result method-reports [RUN]` | 列出已完成会话及其方法报告状态 |
| `method-report-context` | `anysolv result method-report-context [RUN] [--session SESSION]` | 读取某会话用于撰写方法报告的证据 |
| `method-report-submit` | `anysolv result method-report-submit [RUN] [--session SESSION] --manifest MANIFEST` | 为会话登记方法说明清单 |

---

## `anysolv method`

管理本机 Git 方法库（默认 `~/.local/share/anysolvers/methods`）中的不可变方法版本与可编辑草稿。

| 子命令 | 用法与参数 | 说明 |
| --- | --- | --- |
| `which` | `anysolv method which [--run RUN]` | 查看当前 shell 或指定批次实际解析的方法版本、commit 与 `engine_root` |
| `list` | `anysolv method list` | 列出当前默认方法、已发布版本与可编辑草稿 |
| `default` | `anysolv method default [--commit]` | 查看本机默认方法版本（首次在源码目录运行会初始化 `default/v1`）；`--commit` 仅输出完整 commit |
| `use` | `anysolv method use VERSION` | 切换本机默认方法版本（仅影响后续新建批次，已有批次保持锁定） |
| `fork` | `anysolv method fork VERSION NAME` | 基于指定版本创建可编辑方法草稿并返回草稿目录 |
| `save` | `anysolv method save NAME` | 将草稿保存为新的不可变方法版本（如 `NAME/v1`） |
| `diff` | `anysolv method diff LEFT RIGHT` | 对比两个版本或版本与草稿之间的改动 |

---

## `anysolv sources`、`anysolv wiki`、`anysolv archive`

跨批次知识沉淀与显式归档工具。

### `anysolv sources`

```sh
anysolv sources BATCH [EVALUATION] [--expect SHA] [--cases] [--report SESSION]
```

从指定批次读取可公开的开发证据供领域知识库引用；`--expect` 校验引用的摘要 SHA-256，`--cases` 输出逐例详情，`--report` 读取显式共享的会话方法报告。

### `anysolv wiki`

| 子命令 | 用法与参数 | 说明 |
| --- | --- | --- |
| `init` | `anysolv wiki init` | 初始化项目 `wiki/` 目录与首页 `README.md` |
| `read` | `anysolv wiki read PAGE` | 读取 `README.md` 或 `topics/<topic>.md`（stdout 输出正文，stderr 输出 SHA-256） |
| `write` | `anysolv wiki write PAGE --expect SHA\|new` | 从标准输入读取 UTF-8 Markdown 并以乐观锁原子写入（新页面传 `--expect new`） |

### `anysolv archive`

常规研究流程不会自动调用该命令，仅用于显式保存或恢复指定资产。

| 子命令 | 用法与参数 | 说明 |
| --- | --- | --- |
| `save` | `anysolv archive save PATH [PATH ...]` | 归档指定文件并输出路径与 SHA-256 引用 |
| `restore` | `anysolv archive restore SHA PATH [--replace]` | 将归档对象恢复到目标路径；目标已存在时需加 `--replace` |

---

## 隐藏兼容命令

为兼容早期项目与脚本，启动器保留以下隐藏顶层命令（不在 `anysolv --help` 主列表中展示，但可直接调用并支持 `--help`）：

- `anysolv study {init,deliver,resume,seal,check,resources}`：继续维护使用共享初始化的旧版 v8 study。
- `anysolv session {context,evaluate,result,findings,record,checkpoint,audit}`：原研究员会话入口，新流程已统一并入 `anysolv research`。
- `anysolv measure`：原正式测量入口，新流程已统一并入 `anysolv result measure`。

旧版本批次与配置迁移说明见 [迁机与故障续跑](RECOVERY.md)。

---

## 运行测试套件

在 AnySolvers 源码检出根目录执行完整单元测试：

```sh
.venv/bin/python -B -m unittest discover -s tests
```

如果安装了开发依赖（`.venv/bin/python -m pip install -e ".[dev]"`），也可以使用 `pytest` 运行测试。
