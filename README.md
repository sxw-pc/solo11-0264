# 工作负载抢占赔付庭

本项目离线模拟共享集群中对已运行工作负载的中断许可、替代席位与停机损失赔付。使用 Python 3.11+ 标准库和 SQLite，不调度真实容器。

三个入口 `guard`、`plan`、`loss` 分别保存服务最低存活契约和双角色豁免、固定抢占候选及替代席位、停机窗口与赔付回执。计划只可在契约代际不变、目标席位已确认、源实例未重建的情况下执行；损失窗口只可从真实执行回执开启。账单式赔付保留冲正记录，不删除原回执。

```sh
python -m preemptcourt demo --db demo.sqlite
python -m preemptcourt replay --db demo.sqlite
python -m unittest discover -s tests -v
```

单入口可用 `python -m preemptcourt guard --db state.sqlite --fixture fixtures/guard_normal.json`，在同一个新库按 `guard`、`plan`、`loss` 顺序运行正常样例，再运行对应失败样例。原始命令、业务决定和各表状态可从事件重放复核。

`notice` 为租户记录离线联系人、发送案情状态并接收原收件方签收。`archive` 为已回退的案件或恢复已经结束的执行案件保留审阅副本，到期后可关闭档案读取。两者均能走原事件重放。运行原三个 normal 样例后，可对同一库运行下列两个样例。

```sh
python -m preemptcourt notice --db state.sqlite --fixture fixtures/notice_normal.json
python -m preemptcourt archive --db state.sqlite --fixture fixtures/archive_normal.json
```
