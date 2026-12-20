# 实验三核验入口

| 真正执行的核验 | 证据 |
|---|---|
| 独立计算角色从教师计数重建标签、天气旗标分组、活动门和验证配对。检查完整键、训练区间、留日先验和固定 H 的未来扰动。冻结后以独立分组求和复算 15 臂 | [输入抽检](advanced/input-audit.json)、[运行身份](advanced/run-audit.json)、[验证复算](../results/advanced/val/independent.json)、[确认复算](../results/advanced/test/independent.json) |
| 基础题先逐日冻结输出再释放标签。另一执行上下文对公开日表和教师原始日向总量独立复算。主执行另外从导出 CSV 重建 D29 主键和绝对误差 | [基础独立复算](basic/independent-cross-context.json)、[D29 逐键核验](basic/d29-key-reconciliation.json) |
| 活动日经已训练 SE 的零门权重扰动，核真实站点向量与 Q 远站供体。Agent 按实际动作、工具和原答验证，不以直接工具演示推定模型自主完成 | [文本检查](advanced/text-audit.json)、[学生核验](agent/README.md) |
| 串行卡 1 日志校对训练次数、权重、峰值和退出。配置、数据与权重冻结先于正式评分和题套 | [冻结](advanced/freeze.json)、[冷启动和热复用](advanced/student-lifecycle.json)、[显存和释放](environment/gpu1-usage.json) |
| 作者与交叉复查将实际结果表重算为可编辑图表。Notebook 新内核运行独立于深度拟合 | [基础结果](../results/basic/)、[进阶结果](../results/advanced/)、[进阶图件](../figures/advanced/) |

余下外审由 GPT 阅读固定 GitHub 版本或完整审核 ZIP 后完成。公开核验范围是工程、可编辑图件、指标汇总、配置和脱敏会话结果。逐键真值、预测、权重和私有原话由获权读者在受控目录中复查。
