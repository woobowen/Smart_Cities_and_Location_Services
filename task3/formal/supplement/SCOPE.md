# 迁移与后续课程交件准备

上海 B_SH30 已完成次日双向任务。使用 2017 年、302 站、06:00–23:00 的 34 个半小时运营槽。上海 D29 为 10,268 个站时键、20,536 个预测值。教师 2019 年原题口径是 81 站 × 144 个十分钟槽，11,664 个站时键。上海实验是方法迁移，现有材料未给出教师等价认定。

| 原题能力 | 现有证据与受影响范围 |
| --- | --- |
| H25 | 原课件、`Metro.ipynb` 和样例存在，缺 2019 年 1–25 日同版合法双向记录，无法进行原题开发回测 |
| R | 缺同版带 ID 行列标记的路网，无法核对原题图轴和邻站输入 |
| P28 | 缺 1 月 28 日同口径历史，无法构造 29 日真实预测输入 |
| M | 样例五列、键数可作格式参考，正式 29 日模板身份未认证 |
| Y | 缺独立同口径 29 日真值，无法计算原题分数 |

## 两本 Notebook 默认回放的依赖

本轮静态检查了全部代码单元、导入和相对路径，沿用上一轮新内核运行记录。Basic 为 8 个代码单元，Advanced 为 6 个代码单元。建议保留仓库相对目录作为后续提交准备的基础。

| Notebook | 默认运行的最小文件集 |
| --- | --- |
| [Basic.ipynb](https://github.com/woobowen/Smart_Cities_and_Location_Services/blob/5ed974f8445590d8e9ffe6dbdc0e5fb1d21e91c5/task3/formal/Basic.ipynb) | 从仓库根或 `task3/formal` 启动。保留 `basic_plot.py`，`results/basic/daily.csv` 和同目录的 `freeze.json`、`tree_receipts.json`、`deep_receipt.json`、`metrics.json`、`D29_freeze.json`、`D29_metrics.json`、`weekend_gap.json`，另需 `audit/basic` 下的 `custody.json`、`feature_audit.json`、`D29_audit.json`。图在临时目录重画，绘图栈为 Matplotlib/Agg、NumPy、IPython，默认图使用 DejaVu Sans |
| [Advanced.ipynb](https://github.com/woobowen/Smart_Cities_and_Location_Services/blob/5ed974f8445590d8e9ffe6dbdc0e5fb1d21e91c5/task3/formal/Advanced.ipynb) | 通过 `task3/formal/a_evaluate.py` 的存在定位仓库根，重画由 `a_plot.py` 执行。保留 `results/advanced/{val,test}` 各自的 `metrics.csv`、`daily.csv`、`groups.csv`、`comparison.json`、`activity.json`、`decision.json`。完整教学回放另带 `audit/advanced/text-audit.json` 和 `results/agent/summary.json`。依赖公共 P2 色源 `templates/latex/common/p2_cloud_sorbet_colors.tex`，Python 内核、Matplotlib/Agg、NumPy、IPython 和已安装的中文字体，例如 Droid Sans Fallback 或 Noto Sans CJK。默认相对输出目录为 `a-notebook-figures/` |

公开默认回放读取既有汇总、复算分数和重画图，Advanced 读此前 16 次正式问答的脱敏摘要。离线权重、逐键预测、教师原始资料和定标输入属于受控重建的另一个入口。仅交裸 Notebook 会缺模块和回放数据。未来按教师通知准备两本对应版本、上表依赖与必要结果、学生 Agent 源码和最简运行说明，并在获权后配套正式报告。最后核命名、提交格式、截止时间、渠道及 2019 缺件状态。本轮只交准备说明，Understanding 为 LEARNING，Submission 为 NOT_READY。
