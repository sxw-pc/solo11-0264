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

升级会话（`session` 模块）在离线槽位上执行可重放的安装交割，提供两种合同：

- `continuous`：每个槽步之后 `program` 仍须能解析出一条落到实装制品的完整无环依赖链；可暂借一个 `extra` 槽放桥接制品，确认前必须归还。解析所需的显式绑定（`set_binds`/`drop_binds`）只能随产生它的那次槽更新一起入账，歧义永远不会被当作暂时成功。
- `downtime`：只有 `program`、`runtime` 两槽，允许中途断链；新启动请求保留为待启动，直到两件目标制品都到位，再按真实占用统一裁定并签发回执。

会话开启时用 BFS 穷举每次只换一个槽的安全路线（缺 ABI 或依赖环不可修复，歧义可由同一步绑定修复）；任何一步若断链、离路或让既有绑定失效都会被拒绝。`rollback` 规划回到会话初始槽位（f1、lib1 并释放 extra）的多步路线，全程不撤销已授权的启动回执。`catalog_bridge2_only.json` 与 `catalog_no_bridge.json` 用缩减目录验证规划器会重新搜索；接手进程可直接重开同一事件库，从最后已提交的槽位与授权继续，重复操作号只返回原回执。

```sh
python -m preemptcourt package --db state.sqlite --fixture fixtures/packages_start.json
python -m preemptcourt session --db state.sqlite --fixture fixtures/session_normal.json
python -m preemptcourt replay --db state.sqlite
```

