# 实验二教师最终提交修订：外审入口

审查本次发布的固定Git提交及对应GPT Review ZIP。最终完整SHA由外审包的`FIXED_COMMIT.json`与成员Git对象表明确给出；本文件作为该提交内的审查入口，不自行嵌入其自身不可预知的commit哈希。

先检查[最新教师要求矩阵](../../docs/TEACHER_SUBMISSION_20261113_REQUIREMENTS.md)，对照[实际PPT身份与全文](../../evidence/teacher_submission_20261113/teacher_ppt_audit.json)。原26页研究报告仅为受保护历史成果，教师包正式Experiment为新10页，不以另附26页规避页限。

建议顺序：

1. 教师PPT2第24/25/26页 → 新矩阵 → 教师ZIP成员清单；邮箱与12.8截止只记录，未发送。
2. [冻结时间定义/输入/有限预算](../../docs/TEACHER_TIME_METHOD_20261113.md) → contract/provenance/instances/windows/paired/cumulative → [独立事件账本核验](../../evidence/teacher_submission_20261113/independent/event_ledger_audit.json)。
3. [纯送客距离额外对照](../../results/teacher_submission_20261113/distance_pareto/contract.json) → metrics → [独立候选/解码/KM/HV](../../evidence/teacher_submission_20261113/independent/distance_pareto_audit.json)。不能将fare=5+2d与sum(d)混称。
4. [图型研究和真实候选](FIGURE_RESEARCH.md) → [教师10页PDF](../../reports/teacher_submission_20261113/Experiment_Report_Teacher.pdf)及main.tex、figures → PDF页面审核记录。
5. [Notebook最终审核](../../evidence/teacher_submission_20261113/notebooks/final_notebook_audit.json)与两份fresh执行回执；末Cell19直接回答A4/B5，教师原Cells31/33测试保留。
6. [教师ZIP独立验收](../../evidence/teacher_submission_20261113/independent/teacher_package_audit.json)，核对CRC、成员SHA、117成员、隔离import和测试、可重画图/可编PDF/获取数据后可重放的区别。
7. [历史保护复核](../../evidence/teacher_submission_20261113/protected_recheck.json)与[真实核验职责限制](REVIEW_CONTEXTS.md)。Process为原16页SHA c96c96bd…803e2f，不新编不加截图，不新增Lock。

本轮内部作者制作、主线程执行的独立参考计算、子上下文文本审查、未来网页GPT二审、用户确认分别记身份。原生子上下文无执行工具；未伪造其运行或视觉审查。报告实际全部10页200dpi由作者查看，独立程序核对账本/矩形并集/包工件，未宣称外部二审PASS。

公开内容不含逐条签到、代理OD、membership/genes、原始派单或私人录屏。完整账本留受保护本地；公开clone/教师包需按作者来源合法获取数据。实际全新下载、输入hash重建及冻结重放回执在independent目录；不把重放算新独立试验。没有重训所有历史模型、复跑旧115EA或修改Project Sources/UI。

最终允许状态为READY_FOR_GPT_EXTERNAL_REVIEW、TEACHER_SUBMISSION_PACKAGE_READY。Deliverable待真实外部审核及用户确认；Understanding未替学生验收；Submission未发送。
