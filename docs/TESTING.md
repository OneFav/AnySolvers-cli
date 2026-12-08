# 开发测试

在源码仓库根目录安装开发依赖。测试会用当前 Python 启动临时项目中的 CLI。

```sh
.venv/bin/python -m pip install -e '.[dev]'
```

编辑配置状态、研究预算、计时、原子写入或样例评分器时，可以先运行快速测试。这里的用例直接调用函数。

```sh
.venv/bin/python -m pytest -q tests/unit
```

提交前可以并行跑全量回归，覆盖真实 CLI 子进程、临时 Git 方法库、账本恢复和本地模拟的 SSH worker。用 `-n auto` 自动选择进程数，资源有限的机器可以指定 `-n 2`。单独复查某个场景时，也可以传入文件或测试名。

```sh
.venv/bin/python -m pytest -q -n auto
.venv/bin/python -m pytest -q tests/test_scorer_revisions.py
```

只安装了运行时依赖的环境可继续通过标准库运行完整套件。

```sh
.venv/bin/python -B -m unittest discover -s tests
```
