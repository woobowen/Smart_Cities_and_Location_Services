# 实验三 · 地铁客流预测报告

[技术报告 PDF](Experiment_Report.pdf)的第 1 页说明共同数据及上海迁移。第 2–4 页为基础题，第 5–9 页为进阶题和学生 Agent，第 10–11 页列结论、文献及附表。二审修订、静态复算及审阅范围见[公开审核 ZIP](review/Lab3_Public_Review.zip)。科学依据为主体冻结提交 `5ed974f8445590d8e9ffe6dbdc0e5fb1d21e91c5` 和 CPU 补充 `b1022fefc69e0758250c1f65c424eac0753a4a3d`。

在此目录运行 `./build.sh` 重画统计图、生成数据表、从 draw.io 原生源导出技术图，并编译到 `build/Experiment_Report.pdf`。依赖 Bash、Python 3、NumPy、Matplotlib、fontconfig/Droid Sans Fallback、XeLaTeX/latexmk、TeX Live 的 CTeX、DejaVu 与 Noto CJK 系统字体。已验证 Python 3.12、Matplotlib 3.6.3、NumPy 1.26.4、TeX Live 2026、latexmk 4.88 与 Poppler 24.02.0。统一色源为[公共 P2 文件](../../../templates/latex/common/p2_cloud_sorbet_colors.tex)。图表输入直接引用 [formal/](../../formal/) 已发布的汇总。构建直接读取 CSV/JSON，不需要训练或模型。技术册为个人信息省略的公开构建。过程册审阅稿与互动证据规格保存在受控交付目录。

完整课程实验的公开回放入口为 [基础 Notebook](../../formal/Basic.ipynb) 和 [进阶 Notebook](../../formal/Advanced.ipynb)。本报告的构建和公开汇总复算与实验复跑是不同操作。
