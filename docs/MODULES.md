# 修改一个 Skill 或 CLI

研究方法由 Skill 和 CLI 组成。与用户商定题面、配置预算、安排研究或决定何时交接，这些步骤写进 Skill。需要可复现执行的步骤放进 CLI，包括启动登记、预算扣减、运行评测和冻结结果。一个能力可以提供其中一种入口，也可以两者都提供。

| 想改什么 | 从哪里开始 |
| --- | --- |
| 建题时该问什么、怎样写样例 | [建题 Skill](../.agents/skills/anysolvers-init/SKILL.md) |
| 编排怎么启动、接手或结束研究 | [编排 Skill](../.agents/skills/anysolvers-run/SKILL.md) |
| 要求研究员怎样实验、何时交接 | [研究员说明](../.agents/skills/anysolvers-run/references/researcher.md) |
| 题包校验、算力与批次配置 | [benchmark](../src/anysolvers/benchmark/) 和 [run](../src/anysolvers/run/) |
| 委派、记录发现、与研究员交换材料 | [research](../src/anysolvers/research/) |
| 候选如何在本地或 SSH 环境执行并计分 | [evaluation](../src/anysolvers/evaluation/) |
| 怎样按开发证据选候选、交付或归档 | [results](../src/anysolvers/results/) |

## 在方法草稿中修改

用 `anysolv method default` 取得起始版本，执行 `anysolv method fork REF NAME`。在回执的目录里改相应的 Skill 或 CLI 实现。例如要改变每轮结束时的交接要求，可以只编辑研究员说明。要改变计分后的轨迹保留规则，则编辑 [retention.py](../src/anysolvers/evaluation/retention.py)。某一次实验的人员和预算直接写在该批 `run.yaml`。[保存与切换版本](../.agents/skills/anysolvers-method/SKILL.md)

添加 Skill 时，在 `.agents/skills/<name>/SKILL.md` 写明触发条件和工作流程。添加新顶级 CLI 命令时，在相应能力目录实现 `main(argv=None, *, prog=None)`，然后在命令表中登记名称、入口和帮助。给已有命令组增加子命令时，直接修改该组的参数解析和实现。[CLI 命令表](../src/anysolvers/commands.json)

自定义顶级命令可将批次编号设为位置参数，或接受 `--run STUDY/NNN` 和 `--run=STUDY/NNN`。启动器优先读取显式 `--run`，其次识别第一个形如 `STUDY/NNN` 的参数，再从该批固定的方法版本加载命令。其他参数也可能形似批次编号时，使用显式 `--run`。传给外部程序的参数放在 `--` 后面。

批次保存实际使用的方法 commit、输入与评测记录。新 Bash 可从批次目录或委派环境恢复原版本。要给后续实验换方法，在新版本准备好后切换本机默认，再创建新批次。[版本与路径](PATHS.md)

紧凑题包的新版研究计划可在顶层设置 `dataset_strategy: feedback-challenges`，允许根据开发反馈构造 challenge。默认值为 `stratified-holdout`。已有批次可编辑 `run.yaml`，在所有会话结束后、终局选择前执行 `anysolv run resume STUDY/NNN` 接受策略变更。

使用已保存方法创建的这类批次以 Git commit 固定可执行代码，读取时校验对应检出，同时保留题包、交付契约和评测记录的内容摘要。旧配置中的 `modules`、自定义描述文件和 `run bind` 继续使用文件级校验。新研究计划需要调整实现时，在方法草稿里编辑并保存新版本。
