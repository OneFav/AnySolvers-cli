<div align="center">

# AnySolvers

**一个轻量、可塑性强的 Autoresearch 元框架（Skill + CLI）**

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Dependencies: 2](https://img.shields.io/badge/dependencies-PyYAML%20%7C%20jsonschema-informational.svg)](pyproject.toml)
[![Harness-Agnostic](https://img.shields.io/badge/harness-Codex%20%7C%20Claude%20Code%20%7C%20dsh-black.svg)](#安装)

[为什么做](#为什么做-anysolvers) · [内容概述](#内容概述) · [安装](#安装) · [详细文档](#详细文档) · [分享与贡献](#分享与贡献)

</div>

---

## 为什么做 AnySolvers

> **核心判断**：当前的许多 autoresearch 对实际使用者而言本质上仍是黑盒——在真正跑出效果前，很难判断某个框架脱离新闻或论文语境后对手头问题是否依然有效。现阶段真正能被科研工作者用起来的框架，必须是**轻量的**（尽可能保留模型原生能力）和**可塑的**（针对具体问题 DIY 适配）。

相比于一般的 coding 任务，科研问题需要一套能**累积长时程资产**、提供**明确稳定评测反馈**的闭环约束。但不同领域的问题差异极大，而现有框架选择与改造门槛都很高。因此 AnySolvers 用 **Skill + CLI** 抽象出 autoresearch 的公共交集：

- **轻量，不破坏模型上限**：无常驻服务、无数据库、无 LLM SDK 绑定，仅依赖 `PyYAML` 与 `jsonschema`；遵循渐进式披露思想，用最少且必要的约束跑通科研闭环。
- **高可塑，支持自定义多版本**：把整套研究方法（Skill 协议 + CLI 实现）纳入本地 Git 方法库，支持 `fork` / `diff` / `save` / `use` 与按批次锁定 commit，方便针对手头问题 DIY 甚至复现其他框架。
- **题目与研究参数独立**：autoresearch对象由题面、目标和参考组成，具体科研轮次实施由另外的研究实例初始化保证。
- **Harness 无关**：不绑定特定 Agent 平台，可直接运行在 **Codex**、**Claude Code**、**DeepSeek Harness（`dsh`）**、**Antigravity**、**Cursor** 等任意编程 Agent 宿主中。

未来也许会出现足够强大的基础模型，在纯自动解决大部分科学问题上超过有人类参与的科研过程；**但在那之前，autoresearch 应该是一个开源社区**——面对不同问题，大家交流并开放各自合适的autoresearch，面对问题、解决问题。

---

## 内容概述

### 1. Autoresearch 的通用规范

AnySolvers 把一次完整的自动化研究抽象为**三种解耦的过程**。每一类职责只关心自己的输入、输出与边界：

```text
  [1. 问题建模]                    [2. 任务编排]                      [3. 研究员]
  $anysolvers-init                $anysolvers-run                    researcher.md
  anysolv benchmark               anysolv run / status / result      anysolv eva / research
         │                                │                                  │
         ▼                                ▼                                  ▼
   独立题包 benchmarks/NAME/  ──▶  编号批次 runs/STUDY/NNN/     ──▶  原生研究员独立会话
   (task / data / know / env)     (run.yaml 算力、名单与预算)        (写程序 → 评测 → 共享/交接)
                                          ▲                                  │
                                          └────── 开发证据、冻结候选与复盘 ─────┘
                                          │
                                          ▼
                                   终局选型、终测与交付

  ───────────────── 元方法版本层：$anysolvers-method / anysolv method ─────────────────
               统一管理上述三类职责对应的 Skill 协议与 CLI 实现版本，按批次锁定 commit
```

| 职责 | 关心什么 | 边界与产物 | 入口 |
| --- | --- | --- | --- |
| **问题建模** | 把模糊需求（或者已有的 benchmark）部署为完整问题：输入输出、约束目标、基线与评测、开发/终测划分 | 不指定具体研究轮次参数；产出独立可移植的 `benchmarks/NAME/` 题包 | `$anysolvers-init`<br>`anysolv benchmark` |
| **任务编排** | 为题包指定具体的轮次参数：模型、研究员数量、预算等；登记起始想法、委派与接替会话、核验与最终评测 | 持有全局视角，与用户主要交互的会话；通过 CLI 返回启动参数由宿主拉起原生会话 | `$anysolvers-run`<br>`anysolv run` / `status` / `research` / `result` |
| **研究员** | Subagent 在受控工作目录内开展算法探索：阅读题面和想法思路进行科研，分享与交流想法 | 仅接触开发材料、本人草稿与本批已公开证据；每轮受有效研究时间（自动扣除评测等待）与评测额度约束 | [研究员说明](.agents/skills/anysolvers-run/references/researcher.md)<br>`anysolv eva` / `anysolv research` |

核心原则：**Skill 负责灵活的协作与决策（怎么问清楚问题、怎么分工、何时交接），CLI 负责不可妥协的确定性（怎么校验数据、怎么扣减预算、怎么隔离执行环境、怎么记录与恢复回执）**。

### 2. 方法变化的三个层次

面对不同问题、不同算力条件与不同研究范式，AnySolvers 将定制拆分为**由轻到重的三个层次**：

| 层次 | 解决什么变化 | 修改哪里 | 影响范围 |
| --- | --- | --- | --- |
| **第一层：问题与算力层** | 切换研究领域（静态优化 / 在线交互仿真）、接入自定义评分器与依赖 Python 环境、在本地与 SSH 远端主机间切换执行算力 | `benchmarks/NAME/` 题包与 `compute.target` | 零代码改动，直接复用整套研究流程 |
| **第二层：组织与预算层** | 调整研究员人数、各自模型与推理强度、差异化研究指令（`instructions`）、轮次、个人与整批评测额度、并行度、单案限额及数据策略（如 `stratified-holdout` / `feedback-challenges`） | 本批 `run.yaml` 或可复用的 `plans/*.yaml` | 只影响当前或采用该方案的批次 |
| **第三层：元框架方法层** | 改变研究范式本身：如修改共享/交接约定（例：只在轮末共享失败案例）、调整候选选择或轨迹保留策略、增改 Skill 与 CLI 能力 | 通过 `anysolv method fork` 在独立方法草稿中编辑 `.agents/skills/` 或 `src/anysolvers/`，并 `save` / `use` | 保存为不可变 Git 版本；新批次可采用新默认，已有批次始终锁定原 commit，天然支持方法对照实验 |

---

## 安装

环境要求：**Python 3.10+**、**POSIX 环境（macOS / Linux）** 与 **Git**。核心依赖仅 `PyYAML` 和 `jsonschema`。

### 个人安装

**方式 A：源码目录虚拟环境安装（推荐用于本地开发或单仓库使用）**

```sh
git clone https://github.com/OneFav/AnySolvers.git
cd AnySolvers
python3 -m venv .venv
.venv/bin/python -m pip install -e .
. .venv/bin/activate
anysolv method default
anysolv --help
```

不激活虚拟环境时，也可在仓库根目录直接调用 `.venv/bin/python -m anysolv`。

**方式 B：全局共享启动器（推荐给多 Bash / 多研究员会话共用）**

```sh
git clone https://github.com/OneFav/AnySolvers.git
cd AnySolvers
pipx install .
anysolv method default
```

> 说明：`pipx install .` 只安装轻量启动器；首次在 AnySolvers 源码目录执行一次 `anysolv method default`，会将当前源码初始化到本机方法库（默认 `~/.local/share/anysolvers/methods`），此后在任意目录均可调用 `anysolv`。若将题目与实验数据存放在独立项目目录，设置 `export ANYSOLVERS_PROJECT_ROOT=/abs/path/to/project`。

### 让编程 Agent 自动安装（提示词）

将下面这段提示词直接发给你的编程 Agent（如 Codex、Claude Code、DeepSeek Harness (`dsh`)、Antigravity、Cursor 等），把 `<AnySolvers 路径>` 替换为本机仓库路径（或让它先从 `https://github.com/OneFav/AnySolvers.git` 克隆）：

```text
请在当前机器完成 AnySolvers 的安装与自检（仓库路径：<AnySolvers 路径>，若尚未克隆请先 git clone https://github.com/OneFav/AnySolvers.git）：
1. 检查 python3（>= 3.10）和 git 是否可用。
2. 进入 AnySolvers 仓库根目录：
   - 如果本机已安装 pipx 且我希望多会话共用命令，请用 `pipx install .` 安装；
   - 否则创建 `.venv` 并执行 `.venv/bin/python -m pip install -e .`，同时告诉我如何把 `.venv/bin` 加入 PATH。
3. 在 AnySolvers 源码目录执行 `anysolv method default` 初始化本机方法库（若未激活 venv，用 `.venv/bin/anysolv`）。
4. 运行 `anysolv method which` 与 `anysolv --help` 验证启动器正常可用（若使用了 `.venv`，也可运行 `.venv/bin/python -B -m unittest discover -s tests` 做完整自检）。
5. 完成后只向我汇报：实际安装方式、`anysolv` 可执行路径、当前默认方法版本与 commit、以及自检结果。
```

### 安装后：从对话开始

仓库根目录提供 [AGENTS.md](AGENTS.md) 与 `.agents/skills/`（支持原生发现该目录的 Codex、DeepSeek Harness (`dsh`)、Antigravity 等宿主；在其他宿主中可直接指定读取对应 `SKILL.md`）。在项目或仓库根目录开启 Agent 会话后，按任务触发对应 Skill：

- **建题包**：「使用 `$anysolvers-init`。我想解决……，数据在……，请把它做成带手算样例和评分器的 benchmark。」
- **配批并运行**：「使用 `$anysolvers-run`。用刚才的 benchmark 配一位研究员、两轮开发，评测跑在本地（或 SSH 主机 `gpu-box`）。先给我看配置。」（同样支持「启动这批实验」或「继续 `trial/001`」）
- **改研究方法**：「使用 `$anysolvers-method`。从默认版本开一个只在轮末共享失败案例的变体，给我看改动。」

---

## 详细文档

| 文档 | 内容 |
| --- | --- |
| [使用指南](docs/GUIDE.md) | 项目目录结构、4 文件题包构建与校验、`run.yaml` 与算力目标配置、委派与研究员评测、终局交付及方法定制实操 |
| [CLI 命令手册](docs/CLI.md) | `anysolv` 全部命令组、子命令参数、环境变量速查与兼容入口 |
| [模块开发与替换](docs/MODULES.md) | 修改或新增 Skill 与 CLI 模块、在方法草稿中定制研究策略与扩展点映射 |
| [版本选择与路径](docs/PATHS.md) | 启动器版本解析规则、方法库目录、研究员新 Bash 绑定与独立项目路径 |
| [迁机与故障续跑](docs/RECOVERY.md) | 评分器修订分级、评测中断重试、会话接替、迁机清单与旧版配置兼容 |
| [开发测试](docs/TESTING.md) | 快速单元测试、并行全量回归（`pytest -n auto`）与标准库测试运行方式 |

核心 Skill 入口：[初始化 Skill（`$anysolvers-init`）](.agents/skills/anysolvers-init/SKILL.md) · [编排 Skill（`$anysolvers-run`）](.agents/skills/anysolvers-run/SKILL.md) · [方法版本 Skill（`$anysolvers-method`）](.agents/skills/anysolvers-method/SKILL.md) · [运行配置示例](examples/autoresearch.yaml)

---

## 分享与贡献

AnySolvers 希望成为一个开放的研究方法社区——无论你是在调优一道具体的科研问题，还是在探索新的多 Agent 协作范式，都欢迎参与：

- **分享你的研究方法（Method 变体）**：如果你通过 `anysolv method fork` 针对某类问题改出了更有效的协作策略、交接约定或评测/选型模块，欢迎在 [GitHub Issues](https://github.com/OneFav/AnySolvers/issues) 或 PR 中附上 `anysolv method diff` 与适用场景说明。
- **提交问题与宿主适配经验**：欢迎反馈 Bug、提出架构建议，或补充不同 Agent Harness 的接入方式。
- **参与框架开发**：模块扩展点见 [模块开发与替换](docs/MODULES.md)，本地回归测试见 [开发测试](docs/TESTING.md)。

---

## License

本项目基于 [MIT License](LICENSE) 开源。
