# 开发与终局评测

研究员在自己的工作目录用 `anysolv eva main.py` 运行开发集评测，也可以传完整命令，例如 `anysolv eva python predict.py --weights weights.bin`。主会话用 `anysolv result measure` 测量基线或已冻结的终局候选。两者调用本批绑定的同一个执行器，由本批 `run.yaml` 的 `compute.target` 选择算力。

本地执行填写 `target: {mode: local}`，默认使用 CLI 的 Python。题包另有依赖时，填写 `target: {mode: local, python: /opt/venvs/experiment/bin/python}`。规则校验、评分器、函数式基线以及以 `python` 或 `python3` 启动的候选均使用该解释器。带目录的相对路径从项目根目录解析。交互题的 Python 命令默认按行及时输出动作。

本地和 SSH 都在独立的单例临时目录启动候选。命令所需的相对路径文件应随程序提交。候选进程继承执行主机的 `PATH`、用户与临时目录、locale、Python 环境与动态库搜索路径，以及 GPU 设备选择和数值库线程设置。批次控制变量 `ANYSOLVERS_*`、SSH 代理和 shell 中的令牌均不传入候选。可信评分器用 `Path(__file__).parent` 定位随题包登记的资源。

下例在 SSH 主机 `gpu-box` 上运行评测。可以使用 SSH 别名或 `user@host`。远端解释器需装好算法和评分器用到的库，省略 `python` 时调用远端的 `python3`。

```yaml
compute:
  target:
    mode: ssh
    host: gpu-box
    python: /opt/venvs/experiment/bin/python
```

显式目标优先于环境变量。缺少 `compute.target` 的旧配置继续使用 `ANYSOLVERS_SSH_HOST` 和可选的 `ANYSOLVERS_SSH_PYTHON`，未设置主机时在本地运行。已提交的远程作业在其回执中记录实际目标，恢复时先到原主机取结果。

## 输入与预算

使用本批引用的 benchmark 中的实例、基线和评分器。批次内的 challenge 可通过 `@anchor` 引用共享环境。静态题每例给程序一个 JSON 输入，从标准输出读取一个 JSON 解。交互题为每例保留一个进程，按行交换 JSON 观测与动作，由环境控制步数、终止及评分。函数式基线和旧候选仍由适配器调用 `solve`。

每次评测原子预留预算，实际执行前复核候选、会话、数据和剩余时间。默认同一项目可并行评测三个数据集，每个数据集逐例运行。每例受固定墙钟、CPU 与输出限制。整次预算从取得槽位开始计时，只有剩余时间能容纳完整单例限额和清理预留时才启动下一例。队列等待、执行与前置检查从研究员的有效研究时间中扣除。研究员可以在草稿上独立调试。

## 结果与重试

每次正式测量记录实际执行内容的 SHA-256。命令行程序的快照包含启动参数以及工作目录内的程序和资源文件。开发结果位于 `research/evaluations/`，终局结果位于 `final/evaluations/`。返回摘要指向本次记录。可用文件工具或 Python 读取 `summary.json` 中的 `source_snapshot` 和 `details_file`，检查具体源码、解、指标和失败案例。研究员只读取本人的开发记录、基线和已发布的证据。

程序在每例执行前写入 attempt，返回后写入 result。完成时用 `completion.json` 提交摘要和案例日志的哈希。批次状态为每个评测 ID 索引已封存的版本，重算在同一 ID 下保存修订，旧摘要和日志可追溯。正式分数取自已封存测量。计算整组质量均值需要全组合法；probe、部分覆盖和失败可以提供诊断。

默认在评分后保留完整指标、轨迹摘要、有限的诊断输出和失败尾部。需要逐步交互轨迹时，在本批配置中将 `compute.trace_retention` 设为 `full`。

断线后用原请求 ID 取回同一次测量。若进程在提交期间中断，主会话使用 `anysolv result reconcile` 补登原回执。需要补算时用 `anysolv result retry`，保留匹配的已完成案例。SSH 优先查询原作业。异常恢复步骤见 [故障复跑](../../../../docs/RECOVERY.md)。
