# 实验三 R1.5.4-CPU

此次授权只在 full 原父目标下增加 CPU 子作业。原神经路线、正式学生后验、封存确认、正式自主规划和提交不在本轮运行范围内。公开目录不含课程数据和逐键输出。

## 无数据复核

在仓库根选择与 /usr/bin/python3 ABI 相同、使用 NumPy CPU wheel 的项目解释器。进程链另需 Linux、Bubblewrap 与非特权命名空间。环境不满足时停止相应检查。禁止自动发现设备或下载模型。

```bash
export CUDA_VISIBLE_DEVICES='' NVIDIA_VISIBLE_DEVICES=void OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$PY" -IB task3/cpu/test_cpu.py
"$PY" -IB task3/cpu/test_independent.py
"$PY" -IB task3/cpu/basic_test.py
"$PY" -IB task3/cpu/test_facts.py
"$PY" -IB task3/cpu/react_agent_student.py
```

所有示例只用合成输入。学生入口直接构造 StudentReActAgent，热命中和预测只用明示替身。实际模型登记为空时返回 NOT_READY。H 只传已知日历和资格，SE 能复核归档资料，编码器资格另验。

## 受控过程

[执行器](queue_cpu.py)只向已在校机私有根签发许可的固定版本开放真实操作。原 [合成账](../schedule/ledger.py) 不产生任何现场资格。每次短作业独占写锁，落账后启动限时进程，保留 receipt、实际启动数、资源和结果摘要。重开只结算同一未决凭据。无回执的在途作业保持预扣，禁止重发。中断和失败均留耗。只读查询 `"$PY" -B task3/cpu/queue_cpu.py "$ACCOUNT" query` 不发作业。真实部署、许可和交还须按受控审核包查证。

- [保管](views.py)校验教师输入、原日账、时钟和站序，仅发布训练、逐原点历史、评分和非流量事实子视图。预测每次只挂载一个原点和冻结参数。训练与评分独立进程，未给模型旧预测目录。
- [岭](ridge.py)对 86 天原站槽双通道定标，以过去 12 槽、6 步日历与留一先验解释出站残差。按天合并中心矩，解一次共享的六输出线性方程。截距免罚。
- [独立复算](independent.py)重列历史和时钟、检验一阶条件、按反向站序与四键复核全部预测及评分。原四个基线依冻结摘要复用。[裁决](scoring.py)以原人次池化并列示所有保护和删块，不用测试标签。
- [文本与活动](facts.py)区分事实、映射和语义向量。[基础题](basic.py)的历史、图、模板、28 日及计分资格分别核查。缺件时仅走合成验证。

## 历史缺陷与边界

计量证明按首次完整内容登记，冲突和迟到不得换值。科学事实以独立上游收件记录保留未确认项。完全不可写时需可信发送方持有未确认消息并重述。跨窗以采样事件、既存作业和本代预扣核销。空间决定见 [B4](../schedule/b4.py)，使用点按实际特征核图。历史 R1 锁及教学材料不因本次工程更新改变身份。独立内部检查、外部复核和课程验收分开记录。
