# AnySolvers 的入口与边界

从用户意图选择仓库中的 Skill。问题建模和独立题包读 [anysolvers-init](.agents/skills/anysolvers-init/SKILL.md)，启动、续接研究或交付终局读 [anysolvers-run](.agents/skills/anysolvers-run/SKILL.md)，创建、比较或切换研究方法读 [anysolvers-method](.agents/skills/anysolvers-method/SKILL.md)。研究批次按固定方法版本读取操作说明。当前 shell 找不到 `anysolv` 时，从检出根目录用 `.venv/bin/python -m anysolv` 执行同样的命令。

- 主会话负责与用户沟通、题包、每批配置与预算、实际启动及结束原生会话、终局评测和交付。研究员在各自会话编写方法、用 `anysolv eva` 运行开发评测、分享和登记复用。
- 预算、模型、数据范围、最终测试及额外算力遵循用户已授权的范围。显示启动参数或登记会话后，仍须取得平台实际 native_id 才能激活。开发授权限本批开发材料、自己的记录和已公开的他人证据。它是会话协议，进程以本机用户权限运行。
- 正式成绩使用评测账本。每个请求、候选版本和结果都有可追溯身份。遇到未决请求、基础设施失败或清理状态未知时沿用原 ID 恢复。新增研究和终局选择遵守数据隔离。最终测试在冻结候选后进行，成绩只供报告使用。
- 研究、远端评测和持续监控须有对应授权。开发框架时使用临时项目和小样例。保护工作区的其他项目、凭据及用户数据。
- 接口参数看 `anysolv <family> --help`。每个编号批次的 run.yaml 指定 benchmark、研究员、算力和预算。更新协作手册请编辑对应 Skill，调整可执行行为请编辑 src/anysolvers 下对应的 CLI 能力。把起始想法放进本批 research/ideas/。添加或替换能力见[模块开发说明](docs/MODULES.md)。
