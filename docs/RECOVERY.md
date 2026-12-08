# 迁机与故障续跑

修改本批研究员配置后，运行 `anysolv run resume STUDY/NNN`。新登记的轮次采用更新后的模型、任务要求和每轮时限；已经登记的会话可在 `anysolv research context` 查看当时的配置。个人评测额度跨轮累计，更新额度后保留已用和已预留次数。要从名单移除正在研究的人，先关闭其活动会话再改名单。

一个编号对应一次实验。迁机时复制需要继续的批次、它引用的 benchmark 以及同一 study 下的隐藏目录 `.benchmarks/`（若存在），保留它们相对项目根目录的位置。固定版本的批次还需要恢复 `method.json` 引用的完整 commit，旧版使用 extends 的批次还要携带原基础配置及共享初始化。以下命令使用已安装的 `anysolv`。在仓库根目录也可使用 `.venv/bin/python -m anysolv`。[方法库位置](PATHS.md)

```sh
export ANYSOLVERS_RUN=study/003
anysolv run resume
anysolv run check
```

日常接手实验先读本批 `run.yaml`，执行 `anysolv status STUDY/NNN` 即可看当前进度。修改本批配置或题包评分器时，`run resume` 使用本批固定的框架版本核验封存记录并采用变更。小改可在原编号下继续，沿用会话、评测额度和创建时间。再次执行 `anysolv run init STUDY` 会复用最近已初始化的批次。要用新的默认方法做对照，从独立的未绑定终端执行 `anysolv run init STUDY --benchmark benchmarks/NAME --plan examples/autoresearch.yaml --new-batch`。

## 配置版本与旧项目

新项目用含 `researchers` 名单的 `schema_version: 9` 方案和紧凑题包创建批次。题包包含 `task.md`、`data/dev.jsonl`、`know/baseline.py` 和 `env/evaluate.py`。可从 `examples/autoresearch.yaml` 复制方案，通过 `anysolv run init STUDY --benchmark NAME --plan PLAN` 建批。

旧项目若使用 `benchmark.yaml` 索引、没有研究员名单的 v9 配置或显式 `modules` 绑定，继续用 `--config PATH` 传入原配置的项目相对路径。共享初始化的 v8 批次仍可用 `anysolv study` 管理输入，用 `anysolv run resume STUDY/NNN` 续跑。原 v5 冒烟配置现位于仓库的 `tests/fixtures/smoke.yaml`，恢复已有批次时请保留其 `extends` 记录的基础配置路径和内容。

启动器根据批次的 `method.json` 选择原方法 commit。当前主干的 `anysolvers.legacy` 集中维护旧索引、共享初始化和继承配置。它对没有固定方法版本的 v2、v3、v4、v6、v7 批次提供只读核验，可用 `anysolv run check RUN` 查看。需要开展新实验时另建 v9 批次。

## 续接旧版初始化草稿

早期没有固定方法 commit 的批次，升级后查看状态可能提示公共运行时文件已变化。确认要采用当前版本后执行 `anysolv run resume STUDY/NNN`，然后用 `anysolv run check STUDY/NNN` 核对。已有方法绑定的批次由启动器自动选择原版。

旧草稿引用已移除的 `MODULE.md` 时，在新仓库运行 `anysolv study resume STUDY`。命令核对方法、参数与所有依赖的内容摘要，并重新验证已经登记的输入。核对通过后即可继续交付或封存。若提示方法或输入已变化，需恢复创建该草稿时的文件，再继续原草稿。已封存的初始化直接按批次恢复流程使用。

## 评测中断

- 已执行作业但缺少本地回执时，运行 `anysolv result reconcile --evaluation ID`，补登记原作业的结果。SSH 使用提交时记录的目标。
- 基础设施出错或只完成部分案例时，运行 `anysolv result retry --evaluation ID`。工具按原 ID 取回已有结果，使用当前算力补算剩余案例。原样保留已落盘、身份匹配的连续结果，包括候选给出的无效解。案例限额、候选或评分环境改变时，工具区分新旧结果。原日志与摘要保留在各自位置。可用 `anysolv result measure --details ID` 查看合并结果。
- 旧云主机永久失联时，确认原作业已停止后，可在重试命令加 `--remote-stopped`。工具从本地已有的完整结果继续，重新计算尚未取回的远端结果。
- 预检进程退出，或研究请求、笔记落盘中断时，主会话运行 `anysolv research reconcile-exchange`。命令补登记记录，结束失去进程的预检计时，研究员可继续使用原会话。早期预检记录缺少请求 ID，需要等本批所有评测客户端退出或完成后再执行一次。
- 已登记请求却没有开始评测时，主会话可用 `anysolv research audit` 查看 `pending_requests`，再运行 `anysolv research reconcile-exchange --cancel-request ID`。命令确认原请求进程已退出且无执行记录后，按原请求 ID 登记 `not_started`，释放预留额度。之后可以继续研究或用 `anysolv research end --status failed --actor ACTOR` 结束该轮。
- 评测已封存而响应缺失时，研究员在原工作目录用相同程序和参数再次调用 `anysolv eva`。若原请求有显式 `--id`，沿用该编号可以取回当时的结果。函数式旧入口同样支持按原请求 ID 取回结果。

## 修订紧凑题包的评分器

修改题包里的 `env/evaluate.py` 或其 `env/` 依赖，再执行下面的命令。

```sh
anysolv run resume study/003
```

默认按修改内容分类。Python 注释和格式通常会保留同一语法树。函数文档字符串、环境目录的 Markdown 或 reStructuredText 说明，以及受支持的异常诊断文本的修改也归为小改。其他评分实现或环境资源的变化保守地按大改处理。已知意图时可在命令上加 `--scorer-change minor` 或 `--scorer-change major`。若评分器单独放在另一个文件，可用 `--scorer PATH.py` 指定。

- 小改沿用原批的研究员、轮次和预算。语法树相同的版本保留原成绩；可能影响结果的小修将相关评测列入 `stale_evaluations`。用 `anysolv result retry --evaluation ID` 重新测量，旧回执可追溯。若已经选定候选，则先保存原选择，重算后再次选定；如果已有终测记录或已交付报告、图表，可能影响成绩的小修也会新开一批，保留原交付。
- 大改遇到仅有配置或待激活的登记、尚未实际开展研究的批次，直接采用新版本。原批已有激活会话、测量或研究产出时，生成新编号，新批从自己的预算和记录开始。读取命令返回的 `run_id`，将后续 `ANYSOLVERS_RUN` 绑定到该编号。可用 `anysolv status` 分别检查新旧两批。
- 首次用新版续接已产生研究记录的早期 v9 批次，若尚无题包快照，先用原评分器运行一次 `resume` 以保存旧版本，之后再修改评分器。v8 旧 study 的 `resume --scorer PATH.py` 仍沿用原有的批内修复流程。

## 会话与预算

原生进程仍在时继续同一会话。进程丢失时，按原启动参数启动接替进程，然后运行 `anysolv research resume --actor ACTOR --native-id NEW_ID`。将 `ANYSOLVERS_SESSION` 设为原会话 ID，通过 `anysolv research context` 读取材料。笔记、请求、轮次和额度延续。知道停机时间时，可加 `--stopped-at 2026-11-13T08:00:00+08:00` 扣除停机时长。

批次准入窗口从首次初始化时起算。停机导致窗口耗尽时，可在原批次 `run.yaml` 调整已授权的 `budgets.run_wall_s`，随后运行 `anysolv run resume`。新评测使用 `compute.target` 指定的本地或 SSH 环境，旧配置省略该字段时沿用 `ANYSOLVERS_SSH_HOST`。硬盘损坏时，可恢复的案例取决于迁移副本或备份中实际保存的日志。
