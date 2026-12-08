---
name: anysolvers-method
description: 在本机创建、比较和保存可复用的 AnySolvers 研究方法，为新批次选择默认版本，或查明已有批次采用的方法。
---

# 管理研究方法版本

方法版本包括编排 Skill、研究员说明和本地 CLI 实现。只调整某批的人员、预算或任务要求时，使用 [anysolvers-run](../anysolvers-run/SKILL.md) 编辑本批 `run.yaml`。

- **查看版本。** 用 `anysolv method list` 读取当前默认、已发布版本和草稿。用 `anysolv method which --run STUDY/NNN` 查看具体批次固定的版本和实现目录。报告时给出方法名与版本号；核对两次运行是否使用同一份实现时，比较完整 commit。
- **开变体。** 若用户指定从当前默认方法开始，用 `anysolv method default` 读取实际的 `ref`。用 `anysolv method fork REF share-failures` 创建草稿，在回执的 `directory` 中编辑方法。例如要改变研究员的交接要求，可以只改草稿里的 `.agents/skills/anysolvers-run/references/researcher.md`。方法名用小写单词和连字符。
- **核对改动。** 用 `anysolv method diff REF share-failures` 比较来源版本和当前草稿。说明改动会在哪个环节起作用。两个已发布版本也可以直接比较。
- **保存版本。** 用 `anysolv method save share-failures` 保存草稿，并向用户返回实际生成的版本及 commit。修订号按同名方法递增，例如 `share-failures/v1` 的 Git 标签为 `method/share-failures/v1`。
- **切换或切回。** 用户希望将某版设为本机默认时，运行 `anysolv method use share-failures/v1`，切回时传目标旧版。后续新建批次使用新默认，已登记的批次继续使用各自固定的 commit。

研究员在新 Bash 进程中的版本绑定见[路径与版本说明](../../../docs/PATHS.md)。
