# 工作负载抢占赔付庭

本项目离线模拟共享集群中对已运行工作负载的中断许可、替代席位与停机损失赔付。使用 Python 3.11+ 标准库和 SQLite，不调度真实容器。

三个入口 `guard`、`plan`、`loss` 分别保存服务最低存活契约和双角色豁免、固定抢占候选及替代席位、停机窗口与赔付回执。计划只可在契约代际不变、目标席位已确认、源实例未重建的情况下执行；损失窗口只可从真实执行回执开启。账单式赔付保留冲正记录，不删除原回执。

```sh
python -m preemptcourt demo --db demo.sqlite
python -m preemptcourt replay --db demo.sqlite
python -m unittest discover -s tests -v
```

单入口可用 `python -m preemptcourt guard --db state.sqlite --fixture fixtures/guard_normal.json`，在同一个新库按 `guard`、`plan`、`loss` 顺序运行正常样例，再运行对应失败样例。原始命令、业务决定和各表状态可从事件重放复核。

`package` simulates publication, installation and removal of ABI-bearing build artifacts in local logical slots. `loader resolve` checks ABI dependencies transitively and encounters missing or ambiguous providers explicitly. Use the `packages_start.json`, `packages_app_first.json` and `packages_resolve.json` fixtures in sequence, then use `replay` to verify.
