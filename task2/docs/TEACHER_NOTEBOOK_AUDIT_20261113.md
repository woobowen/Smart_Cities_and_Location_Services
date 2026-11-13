# 两本Notebook最终教学验收

Cell按0基索引，原教师Cells31/33指索引，不是通过数。执行回执、最终sha与代码身份见`evidence/teacher_submission_20261113/notebooks/`；隔离ZIP执行见independent目录。

| 任务 | 完成版落点 | 实际验收 |
|---|---|---|
| TBG TODO1–5、finalize | 基础Cells3/5，src/online.py | 原有7个代码单元fresh通过；覆盖无供给、阈值、速度、到达/终止等反例 |
| BB/KM、竞争比 | 基础Cells7/9 | sum/bottleneck分别参考，回收/discard和基数/零分母边界 |
| 基础NSGA-II | 基础Cell11 | 欧氏送客目标、5seed100/300，与同目标精确KM对照 |
| 真实代理扩展 | 基础Cell13 | 从合法数据入口加载，训练先验与代理/模拟身份明确 |
| Part A II/III/3目标/DTLZ2 | 进阶Cells3/5/7 | fresh执行；历史全套没有再跑115次 |
| KM初始化与HV | 进阶Cell9、Cell19 A3 | 实际历史summary+精确编码断言；额外41求解和预算区别 |
| A1–A4 | 进阶Cell19上半 | 四题直接完整回答，不依赖原26页报告 |
| Q TODO1–3及原测试 | 进阶Cells11/12 | 原教师两个测试代码块逐字一致、实际通过 |
| 教学训练与beta | 进阶Cells14/16 | 实际300回合，验证扫描；不覆盖冻结正式模型 |
| 车数、Double/调度/融合 | 进阶Cell18与19 | 从ACTIVE_RUNS精确读取所有day_metrics，标为历史有效结果 |
| B1–B5 | 进阶Cell19下半 | 直接给数值、机制、等待合同、未执行SARSA和成本边界 |
| 新时间/距离对照 | 进阶Cell19末 | 定义10/30/60统计与20/30频率，字面送客距离另列脚本/results |

修改只在进阶末Markdown补自包含九题/新要求说明；两本Notebook重新执行产生真实输出。代码与基线逐cell完全一致。首次fresh基础7/7、8.08秒；进阶10/10、74.16秒。后续Markdown补未舍入成本和纯距离对照时没有伪造执行计数，代码未变。最终NotebookSHA另按实际文件计算。

教学与正式研究分开：Notebook会运行自己的EA参考与300回合训练，但不重训三个正式full70 Q模型，不重跑115次历史EA。Markdown历史数值不是该Kernel刚重新训练所有正式模型的声明。报告/图重建、历史汇总阅读、数据取得后完整Notebook运行是不同层次。

独立ZIP从全新目录核验import在解包树内；没有原始数据时，README明确哪些可直接读/重画/测试，哪些需合法获取。实际公开作者下载恢复原教师字节，附回执后再运行两本Notebook，不借用原仓库数据或代码路径。解释器复用现有项目venv，不冒称干净重装全部环境。
