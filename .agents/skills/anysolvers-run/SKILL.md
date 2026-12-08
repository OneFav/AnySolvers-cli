---
name: anysolvers-run
description: 为已有 AnySolvers benchmark 配置研究批次，按用户要求启动实验，或从现有批次的研究进度继续运行。
---

# 配置、启动或继续一批实验

先定位用户指定的项目、题包和批次。已给出批次编号时，读取该批 `runs/STUDY/NNN/run.yaml`。批次已有 `state.json` 时，运行 `anysolv status STUDY/NNN`，用实际会话、评测回执、剩余额度和交付记录决定下一步。绑定 `ANYSOLVERS_RUN` 后可省去重复的批次参数。多个批次均符合请求且上下文无法区分时，再请用户指定。

新批次用 `anysolv method which`，已有批次用 `anysolv method which --run STUDY/NNN` 取得 `engine_root`。若当前 Skill 来自另一个目录，转到该路径下的 `.agents/skills/anysolvers-run/SKILL.md` 执行，并从同一版本读取研究员说明。准备新批次时，将本次解析出的完整 `commit` 作为 `ANYSOLVERS_METHOD_COMMIT` 传给后续建批命令，避免用户在准备期间切换默认版本影响本批。交接时向研究员传入回执的工作目录和完整环境，让新 Bash 也能使用原版本。管理新批次的默认方法见 [anysolvers-method](../anysolvers-method/SKILL.md)。

## 准备配置

新批次用 `anysolv benchmark check NAME` 核对题包。需要制作题包时使用 [anysolvers-init](../anysolvers-init/SKILL.md)。参照[运行配置样例](../../../examples/autoresearch.yaml)，把以下设置写入本批的 `run.yaml`。

- 在 `compute.target` 中选择本地或 SSH 主机，可指定任务的 Python 解释器。用 `compute.max_parallel_evaluations` 设置评测并发。
- 在 `researchers` 下按研究员 ID 填写 `model`、`reasoning_effort`、`instructions`、`rounds`、`session_wall_s` 和 `evaluation_calls`。名字就是委派时的 `--actor`。把研究方向、方法限制和交付要求写进 `instructions`。整批时间、整批测量额度放在 `budgets`，单次评测及单例限额放在 `compute`。
- 确定测量额度和最终评测授权。研究员有效时间会扣除评测等待。可用 `anysolv run resources` 查看本批估算；有限额度要给基线和已授权的终测留量。

一次性实验可直接写 `runs/STUDY/NNN/run.yaml` 后执行 `anysolv run init STUDY/NNN`。需要复用时，把方案写入项目的 `plans/NAME.yaml`，执行 `anysolv run init STUDY --benchmark BENCHMARK --plan NAME`。也可使用方法自带的 `--plan examples/autoresearch.yaml`。建批后以本批 `run.yaml` 为准，另开一批对照时加 `--new-batch`。用户只要初始化时，交付配置路径、采用的算力和预算，以及实际完成的检查。

## 启动或接手研究

1. 已获启动或继续授权时，查看 `anysolv status`。已有活动研究员先按原生会话 ID 确认平台状态；未激活的登记先核对原启动结果。待回执的评测沿用原编号恢复。看到 `changes.action` 为 `inspect_successor` 时，按 `successor_run` 查看已生成的新批。配置或评分器需要采用（`changes.action` 为 `resume`）时执行 `anysolv run resume STUDY/NNN`，以后续回执返回的批次编号为准。若仍在原批，在已授权的范围用 `anysolv result retry --evaluation ID` 重算待更新的评测，再据新成绩选定方法。若返回新编号，从新批的开发基线和起点开始研究。用户只要求配置或修订时，报告采用的编号和待办即可。[恢复说明](../../../docs/RECOVERY.md)
2. 根据开发材料准备[起始想法](references/ideas.md)，用 `result deliver` 登记。开发基线已有有效回执时复用，否则用 `anysolv result measure` 正式测量。
3. 从本批名单选一位研究员，用 `anysolv research start --actor ACTOR --idea IDEA` 登记第一轮。按回执的 `spawn_options` 启动独立原生会话，将 `researcher.instructions` 原文写入委派消息，一并交接起点、个人预算、工作目录、环境、题面及回执中 `researcher_guide` 指向的[研究员说明](references/researcher.md)。旧批次使用原有 profile 和任务交接。用 `anysolv research activate` 绑定真实 native_id。研究员用 `anysolv eva` 做[开发评测](references/evaluation.md)。收到结束信号并核对回执后，用 `anysolv research end` 结束该轮。后续轮次用同一研究员的 `--iteration` 接续，按[迭代格式](references/iterations.md)记录改动和依据。[会话生命周期](references/collaboration.md)
4. 研究结束后用 `anysolv run check` 核对记录，再用 `anysolv result select` 冻结开发集上合格的候选。已完成的步骤沿用原回执。终测按本批授权对基线和固定候选执行，报告分别给出开发与终测结果、覆盖率和未完成部分。

将冻结程序、报告和图交付给用户，用 `result deliver` 登记报告和图的数据来源。[终局指南](references/final.md)
