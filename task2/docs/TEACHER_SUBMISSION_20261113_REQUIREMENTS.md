# 实验二最新教师提交要求矩阵

本矩阵独立验证2026-11-13收到的两份PPT，不复制旧矩阵PASS。基线为`6e0854fd787b5f4892bc10abaf6e331fe77b1142`；原26页研究归档、16页Process、旧115EA和Project Sources身份不变。固定发布版本以本次外审包的Git对象清单为准。

教师来源：根目录`实验2-任务分配（1）.pptx`，14页，9,548,795字节，SHA `91163129555d832e28c3be28a7f33c3ad00fcfc4a88020099ff7592c4a04b1ed`；`实验2-任务分配(2) 多目标与强化学习派单.pptx`，26页，9,563,389字节，SHA `79fa9a444c66486888889aa8ba7b0030f40519598ca80361089c0effd54a83e2`。XML全文与实际第25页画面均已核对，审计在`task2/evidence/teacher_submission_20261113/teacher_ppt_audit.json`。

下表路径除ZIP内位置外均相对仓库。教师ZIP顶层统一`Experiment2_Teacher_Submission_FINAL/`，最终工件位于`releases/teacher-submission/Experiment2_Teacher_Submission_FINAL_20261113.zip`。精确成员/哈希与实际解包结果由teacher_package_audit及FILE_SHA256核验；发布/外审状态另见review入口。

| 来源/类别 | 实际要求 | 已有基础/本次动作 | 代码、数据与Notebook落点 | 教师PDF页/图表 | ZIP内对应 | 实际核验/状态 |
|---|---|---|---|---|---|---|
| PPT1 p13 / T1 | 填任务分配Notebook，贪心与批次KM、竞争比 | 复用TBG TODO1–5、finalize、BB及独立离线参考 | `task2/notebooks/作业2_运力调度_完成版.ipynb` Cells3/5/7/9；`src/online.py` | p6基础任务口径 | 同名Notebook、src、合成测试 | fresh Kernel7/7；27核心测试中的在线反例通过 |
| PPT1 p13 / T1 | 基础NSGA2最小接驾/最大送客与实例比 | 保留原欧氏20×20模型，非动态全天收入 | 基础Notebook Cell11，`src/evolution.py` | p6 | 基础Notebook | 原尺度与单位区分、精确KM标量参考可访问 |
| PPT2 p24 / T1 | Part A运行II/III与四道思考题 | 保留代码执行，末Markdown直接四题答案 | 进阶Notebook Cells3/5/7/9/19 | p7–8 | `多目标与强化学习派单_完成版.ipynb` | fresh Kernel10/10，A1–A4自包含 |
| PPT2 p24 / T2 | KM混合初始化、报告HV变化 | 重用原同预算/扩预算/组合与未来批次，补直接答案 | 进阶Cell9/19，`results/evolution/summary.csv` | p8表5/6 | Notebook和summary | 额外41求解成本未省略；旧115EA不覆盖 |
| PPT2 p24 / T1 | Part B TODO1–3原单测、训练、三策略 | 原教师Cells31/33测试全文保留；实际300回合教学训练 | 进阶Cells11/12/14/16/18；`src/rl_dispatch.py` | p2/5/6/9 | Notebook、src、最小Q模型 | 两原测试代码块逐字匹配，执行无error；31/33是原Cell索引，不是通过比例 |
| PPT2 p24及原Notebook / T2 | Part B五题、车数与beta敏感性 | 五题直接Markdown；历史敏感性不冒称新训 | 进阶Cell19；ACTIVE_RUNS所列day_metrics | p6/9 | Notebook及所有其读取的历史汇总 | 9题均不依赖原26页才能阅读；所有读取路径存在 |
| PPT2 p25代码 / T1 | 两本完整Notebook | 本次真实fresh Kernel输出 | `task2/notebooks/*完成版.ipynb` | p10复现说明 | 顶层两本，各一份 | JSON/schema、执行计数/输出、依赖检查 |
| PPT2 p25报告 / T1 | 实验报告不超过10页，包括参考文献 | 新增独立教师版，原26页不覆盖 | `task2/reports/teacher_submission_20261113/main.tex`、tables/figures | 1–10共10页 | 顶层`Experiment_Report.pdf` | XeLaTeX0、10页、200dpi逐页作者目视，无溢出/未定义引用 |
| PPT2 p25(1) / T1 | G/K/Q多个时间间隙收入比较 | 新增50次冻结评估，85历史trace重聚合 | `scripts/teacher_time_income.py`；`results/teacher_submission_20261113/{contract,provenance,instances,windows,paired_windows,cumulative}` | p2–6；图1–4、表2–4 | 安全汇总、图、冻结模型、replay脚本 | 输入哈希配对，135运行/127710派单/14580步独立事件复算 |
| 时间解释 / 批准补充 | 区分时段、统计粒度和真实频率 | 10/30/60统计；实际10/20/30决策；gamma仍10min | `docs/TEACHER_TIME_METHOD_20261113.md`、contract | p2/4/5 | README、图和contract | 守恒、取消/未完成、频率门控通过；不冒称新周期最优Q |
| PPT2 p25(2) / T1 | II/III/加权KM：接驾与送客距离前沿 | 原车费目标不等价，新增字面距离对照10EA+41KM | `scripts/teacher_distance_pareto.py`；`results/.../distance_pareto/{contract,metrics}.json` | p7图5左；原fare右 | 新distance metrics、图和脚本 | 同批次/同候选，975解标量复算、KM重解、HV矩形并集差3.11e-15 |
| PPT2 p25(3) / T1 | 上述两组真实可视化 | 真实候选A/B试作，正式选A，保留累计/窗口/频率；Pareto双口径 | `scripts/build_teacher_figures.py`，report/figures PDF/SVG | 图1–5 | 矢量图与安全绘图输入 | 语义核对与200dpi实际页面检查，原生源可重建 |
| PPT2 p24拓展及p25(4) / T2 | Double或SARSA、V调度、Q+NSGA | 重用有效Double/调度/融合、负结果与回退；未伪称SARSA实测 | 进阶末答案、ACTIVE汇总、历史源码 | p9表7 | Notebook/代码/必要汇总 | 收入/响应/接驾/额外空驶分开，舍入与成本边界说明 |
| PPT2 p25 AI报告 / T1、P1 | 真实AI过程报告 | 直接复用已批准16页，不改截图/箭头/正文 | `task2/reports/process/Process_Report.pdf` | 独立16页 | 顶层`Process_Report.pdf`，一份 | SHA=`c96c96bd267aaffd99232d23432bfe9dbc4804352acd0c25c145e9ddfa803e2f`；逐字节一致 |
| PPT2 p25/26 / T1提交方式 | 12.8前打包邮件、教师邮箱 | 记录正式要求，不代发 | ZIP README、teacher_ppt_text | 不占正文页 | README | 邮箱52285903012@stu.ecnu.edu.cn；Submission未发送 |
| P2 / 工程独立核验 | 实际核验、反馈、修复闭环 | 独立事件/HV程序；子上下文纯文本审查，明确无工具限制 | `evidence/.../independent/`及验证脚本 | p4/7/10简述 | 教师包留必要结果，完整审查在GPT包 | 不把作者目视冒称独立Agent视觉审核，不新增Evidence Lock |
| P3/P4 / 历史保护 | Process承接、技术图原生源 | 本轮不接管Process/不新增无意义框架图，保留原图 | protected_baseline与保护复查 | 历史成果仍独立 | 不放多份26页报告 | 无新Process内容；Project Sources不变 |
| 最终工件 / 批准要求 | ZIP独立解压、隐私、可复现、固定版本 | 显式安全allowlist、CRC/成员SHA/代码与PDF重建 | `scripts/{package_teacher_submission,validate_teacher_package}.py` | 完整教师PDF | 117个文件（以最终receipt实算为准） | 最终验收、远程SHA与GPT包另见`review/teacher_submission_20261113/REVIEW_INDEX.md` |

外部GPT二审、用户最终文稿确认、个人Understanding与邮件Submission分别待其真实动作；本矩阵只登记已执行范围，不把内部通过升级为外部通过。
