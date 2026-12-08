# 实现与项目目录

## 启动器与方法版本

在所有 Bash 进程都能访问的 PATH 中保留同一个 `anysolv` 启动器。可以全局安装，或将安装它的虚拟环境的绝对 `bin` 路径提供给宿主和研究员。把 `ANYSOLVERS_PROJECT_ROOT` 设为独立数据项目的绝对路径。首次使用时，在本地 AnySolvers 源码目录执行 `anysolv method default`，生成 `default/v1`。开发者可以为单次调用设置 `ANYSOLVERS_ENGINE_ROOT`，显式选择源码检出目录；平时让该变量保持未设置即可跟随本机默认。

| 调用位置 | 如何选版本 |
| --- | --- |
| 新建批次的普通 shell | 采用本机默认方法，建批时把版本与完整 commit 写入 `runs/STUDY/NNN/method.json`。 |
| 带已有批次编号的命令 | 例如 `anysolv status trial/001`，读取该批固定的 commit。 |
| 研究员的 Bash，包括新打开的 Bash | 宿主使用委派回执的 `working_directory` 和 `environment`。在研究员工作目录启动的新 Bash 可从所属批次找回固定版本；在其他目录新开 Bash 时传入回执环境。 |

用 `anysolv method default` 查看本机默认，用 `anysolv method which --run trial/001` 查看该批实际使用的 `commit` 和 `engine_root`。运行和续接该批时，从这个 `engine_root` 读取编排 Skill、研究员说明及其引用的文件。

尚未建批时，也可以在当前 Bash 固定一个版本。其子进程继承这个绑定；由宿主独立启动的 Bash 需要宿主再次传入同一变量。

```sh
export ANYSOLVERS_METHOD_COMMIT="$(anysolv method default --commit)"
anysolv method which
```

本机方法库默认在 `~/.local/share/anysolvers/methods`。使用独立版本库时，给管理终端和研究员设置相同的 `ANYSOLVERS_METHOD_HOME` 绝对路径。迁机时备份方法库及实验项目，恢复后用 `anysolv method which --run STUDY/NNN` 核对绑定。Git 工作目录记录绝对路径，移动版本库后可能需要按 Git 的 `worktree repair` 流程修复关联。

## 项目目录

- 所选版本的 `.agents/skills/` 存放操作说明，`src/anysolvers/` 按 CLI 能力放置批次、研究员、评测和结果管理的实现。旧版本从其原有入口加载。用户项目的 `benchmarks/` 存放题包，`plans/` 可存放跨批复用的配置，`runs/` 存放实际运行。建批时复制所选方案，续跑只读取该批 `run.yaml` 和已登记的记录。
- 新题包从根目录的 task.md 开始阅读，数据、参考资料和评测代码分别在 data/、know/、env/。原有带 benchmark.yaml 的题包继续按清单读取。批次内的候选、快照、评测、起点和报告使用批次相对路径。
- 使用紧凑题包、研究员名单和已保存方法的批次，通过方法 commit 与所选内置策略计算 `implementation_sha`，加载时检查检出版本和源码是否干净。使用旧模块绑定或直接从未固定的源码运行时，摘要沿用运行时代码和方法文件的内容指纹。参数、输入和预算另由批次配置固定。
- 迁机后，先恢复该批所用的方法版本，再通过 `anysolv run resume STUDY/NNN` 续接原编号。历史测量保留在原批次内。紧凑题包的封存副本位于同一 study 的 `.benchmarks/`，迁机时一并复制。
- 手工维护的领域页默认保存在项目的 `wiki/`，已有 `dream/wiki/` 的项目可继续使用原目录。
- 本地评测使用系统临时目录。SSH 传输当前作业的代码、案例、评分器及所声明的支持文件，远端按内容缓存。本地项目保留原件和正式结果。解释器以对应机器的登录用户权限运行。

以下示例检查独立项目中已初始化的批次。

```sh
export ANYSOLVERS_PROJECT_ROOT='/absolute/path/to/project'
export ANYSOLVERS_RUN=study/001
anysolv run check
```

也可用安装好依赖的源码检出目录的绝对路径调用启动器，例如 `/path/to/AnySolvers/.venv/bin/python /path/to/AnySolvers/anysolv.py run check`。迁移前停止并核对原生会话与评测，按恢复说明续接未决作业。[恢复说明](RECOVERY.md)
