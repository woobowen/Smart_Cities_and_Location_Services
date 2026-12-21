# 实验三 · 地铁客流预测

[匿名实验报告（13 页）](Experiment_Report.pdf)与[公开技术核验附件](review/Lab3_Public_Review.zip)配套。两道题共用上海 MetroFlow 半小时档案，分别评估次日完整运营日双向客流和日内滚动出站客流。上海迁移保留了 2019 年原题的资料缺口。

| 页码 | 阅读重点 |
|---|---|
| 1–4 | 两项任务、基础题特征、工休错位、确认周与 D29 |
| 5–8 | 进阶题的验证和确认、站点表示与活动增量 |
| 9–11 | 学生 Agent 架构、本地失败、选型、人民广场六工具及六窗、八题与独立恢复 |
| 12–13 | 结论、复现范围、AI 使用、文献、峰段与分步附表 |

## 离线重建

在本目录运行 `bash build.sh`。从[公共 P2 色源](../../../templates/latex/common/p2_cloud_sorbet_colors.tex)、[实验汇总](../../formal/results/)、[日历配对](../../formal/supplement/calendar/pairs.csv)及[问答摘要](data/)重建。图 3 和图 5 以 figures 中的 draw.io 原生文件为编辑源。脚本重画图形、导出 SVG/PDF 并生成表格，调用 XeLaTeX 和 latexmk，输出 `build/Experiment_Report.pdf`。不需模型、联网或额外数据。

已验证 Bash、Python 3.12、NumPy 1.26.4、Matplotlib 3.6.3、fontconfig、Droid Sans Fallback、DejaVu、Noto CJK SC、TeX Live 2026（含 CTeX）和 latexmk 4.88。页图检查使用 Poppler 24.02.0。

## 实验依据

冻结主体 `5ed974f8445590d8e9ffe6dbdc0e5fb1d21e91c5`，CPU 补充 `b1022fefc69e0758250c1f65c424eac0753a4a3d`，规划器选型 `8c145e26cba940a3581eb4b703735433337f6bc2`，Agent 结果 `cc3552c1dfef5da675b2f0da43af808dff7c3329`。

[基础 Notebook](../../formal/Basic.ipynb) 和 [进阶 Notebook](../../formal/Advanced.ipynb)承接原比较与本地阶段。学校模型的[演示 Notebook](../../formal/agent_final/Demo.ipynb)和[演示程序](../../formal/agent_final/demo.py)默认读取[脱敏会话](../../formal/agent_final/replay.json)。八个原题是同一项选做的功能用例，最终配置整批通过七题，Q8 单独复验后八题各有完整例子。展示值的一致性只衡量转录。
