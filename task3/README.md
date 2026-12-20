# 实验三

[正式 GPU 1 实验、两份 Notebook 与结果](formal/README.md)

# 实验三 R1.5.4-CPU

[本次 CPU 执行与复核入口](cpu/README.md)。下列说明记录原版本及其当时授权，现行分项按 R1.5.4-CPU 合并合同执行。

# 实验三 · 上海地铁半小时预测 · 最小 R1

R1 已验收。R1.5 提供排程恢复和跨 NumPy 复现修复。[R1.5 公开检查、固定 R1 历史验证及受控重建](review/r15.md) 适用于本次迁移审核。下文保留 R1 归档说明。

在 12 个归档验证日上，WEEK7 的 MAE 为 46.8997，只有它通过当前简单方法替换条件。删去最后一周后休息日保护退化，结论限本轮验证。[研究结果与反例](review/analysis.md) · [冻结合同](review/contract.md) · [教师与数据来源](review/sources.md) · [38 项验收](review/acceptance.csv) · [14＋16 项追溯](review/issues.csv) · [内部复核及失效记录](review/audit.md) · [后续有效排程](schedule/README.md)。

## R1.5.3 公开工程审查

当前公开检查直接核对冻结 R1 科学合同的真实字节。R1.5.3 状态、工作量、动态事实与资源准入采用单独的合成入口和版本清单。[当前复核入口](review/r153.md) · [R1.5.2 历史说明](review/r152.md) · [R1.5.1 历史说明](review/r151.md) · [R1.5 历史说明](review/r15.md)

## 冻结 R1 的离线复核

命令从仓库根或审核包解包根执行，PY 指向现有 Python 3.12.3、NumPy 1.26.4。公开检查不要求课程数据、torch、网络或测试分区。脚本以非零退出表示失败。若只拿到公开工程，可检查合成反例、冻结字节、静态计划、注册表、总量及 J2，不能据此声称原件已在本地复算。

```bash
PY=.venv/bin/python
"$PY" -B task3/review/check.py
"$PY" -B task3/advanced/test_cases.py
"$PY" -IB task3/advanced/reference.py selftest
"$PY" -B task3/schedule/check.py
```

真实复算另需受权原件目录 INPUT，包含两个原版教师 ZIP 和冻结 R1 委托 ZIP，名称与 SHA 见合同和 [输入索引](evidence/full/audit.json)。不下载任何资料。PRIVATE 是已存在的仓库外受保护父目录，各子目录必须不存在。实测 Linux WSL2、Bubblewrap 0.9.0、可用非特权命名空间、系统 /usr/bin/python3 与现有 venv ABI 一致、NumPy wheel 含 numpy.libs。环境缺失时不得降为无隔离运行。无需修改权限或安装。重建一次用 run.py 的第一条完整命令即可。

```bash
export OPENBLAS_NUM_THREADS=1
"$PY" -B task3/advanced/test_cases.py --sandbox
"$PY" -IB task3/advanced/run.py "$INPUT" "$PRIVATE/new"
"$PY" -IB task3/advanced/release.py export "$PRIVATE/new" "$PRIVATE/audit"
"$PY" -IB task3/advanced/run.py "$INPUT" "$PRIVATE/repeat"
"$PY" -IB task3/advanced/release.py replay "$PRIVATE/new" "$PRIVATE/repeat"
```

可选仅核源为 `run.py "$INPUT" "$PRIVATE/probe" --seal-only`。正式流程先执行 seal，再依次对每路执行 train → 12 次 predict → 锁定本路。两路齐锁后各自 score，最后 compare。禁止手工合并分区。成功打印 verified 后仍须检查 comparison、effects、访问记录与适用性。失败保留当轮，错误修复后新目录重建。输出字段、父链和限制见来源说明。release export 仅导出候审汇总，仍需权限审查。受控索引以当轮私有根为相对基准，含训练统计、共同四键、原始预测、来源、回退、真值和标志。两个完整运行的数值一致性按 replay 检查。数字身份另见 [事件](evidence/full/events.jsonl)、[逐项对账](evidence/full/comparison.json)、[总量重构](evidence/full/conservation.json)、[全量重放](evidence/replay.json)。不将 ZIP 时间或 run 名当数值。

## 范围与停止

已实施 A0c、A1 中四个无参参照与适用 M2/J2。按教师设定核 A01/A02，未做基础 T1/T2、进阶自选文字 T1、学生工具及成本实测 T2、教师提交。项目 P2 本轮有实质多上下文协作，P1 双报告、P3 原生证据、P4 正式架构图均未进入制作。T3 仅批准的诊断与反例，未扩展 T4。无训练、校准、岭、真实学生工具、封存评分、外部实验请求或新增数据与模型获取。内部工程核验与 GPT 远程二审、用户确认分别记录。整体 Deliverable 为 IMPLEMENTING，Understanding 为 LEARNING，Submission 为 NOT_READY，Evidence Lock 未启动。停在最小 R1 待二审，后续阶段未授权。
