# 科研图研究、候选与选择

问题是全天收入差由哪些时段产生，窗口变粗是否掩盖退化，以及送客距离/车费两种静态目标是否混称。

实际读取仓库`publication-plots/SKILL.md`及visual-design/tool-routing references，项目Visual System §§11–13与公共P2。正式使用Matplotlib原生PDF/SVG；颜色来自公共TeX唯一源，并用线型/点型区分G/K/Q，未采用Skill通用默认替换P2。

2026-11-13实际联网来源与用途：

- [Matplotlib: fill_between alpha](https://matplotlib.org/stable/gallery/lines_bars_and_markers/fill_between_alpha.html)，官方可访问；参考均值±样本SD区间表达，SD明确是模拟输入波动，不当置信区间。
- [Matplotlib: subplots](https://matplotlib.org/stable/gallery/subplots_axes_and_figures/subplots_demo.html)，官方可访问；采用共享时间轴与小多图，不用双纵轴把收入和服务率混叠。
- [Deb et al. NSGA-II原论文](https://web.njit.edu/~horacio/Math451H/download/2002-6-2-DEB-NSGA-II.pdf)，原论文公开镜像可访问；Pareto点集与共同目标空间表达，不把连接线冒称解析前沿。
- [Xu et al. KDD2018](https://doi.org/10.1145/3219819.3219824)，搜索取得出版方摘要，direct open后来403；只支持学习时空价值再做组合派单的动机，不声称下载并复现其全论文平台。
- [NSGA-III Part I DOI](https://doi.org/10.1109/TEVC.2013.2281535)，出版方网页反爬验证，完整正文不可访问；本轮实现沿用已审核历史，不据不可访问页创造新细节。作者研究组可访问的相关报告仅辅助参考方向概念，不替代Part I正文。

## 真实候选

A：`income_candidate_A`，上面18个小时的G/K/Q增量，下面Q-K配对差及5输入SD。负值有玫瑰色，完整覆盖全时域。优点是直接回答收入何时出现，局部退化可见；三曲线相近时，下图仍清楚。正式报告p3采用。

B：`income_candidate_B`，全天累计曲线加四个穷尽全范围的时段小柱图。累计可显示净积累，但近似重叠曲线掩盖早/午退化，小图总额对时段长度敏感，图注必须说明。真实样图保留作外审，不将更复杂布局自动作为正式主图。正式p5仅保留其累计视图辅助。

实际以300dpi导出并打开A/B查看，在10页报告168mm宽下再审核。A下图显示本轮前半段负差、晚段补回，无有利时段筛选。候选未用示例/虚构数字。

辅助正式视图：10/30/60窗口均差/SD共享横轴、各自金额单位；真实10/20/30频率用收入/服务率分面，冻结迁移；Pareto双面板将纯送客km新目标与历史5+2d fare分开。每个面板内三算法同输入/单位/归一化，不跨面板比较HV或纵轴比值。旧收敛图也保留原生图与输入，可追溯但不强塞教师正文。

全部图入口 `task2/scripts/build_teacher_figures.py`；绘图输入为安全聚合CSV/JSON，private事件不公开。每张图旁JSON保存实际输入SHA、执行时源码SHA、palette SHA和设计尺寸。主图A168mm约114mm高、窗口图约111mm高，Pareto双图约82mm高；正文实际嵌入尺寸由PDF图框核验。

作者实际逐页查看200dpi教师PDF全部10页；图例/单位/箭头（本轮无截图箭头）/表格/公式无裁切。独立数值采用另外程序，子Agent无法工具查看PDF，未冒称独立视觉目视PASS。原生成数据与候选比较、最终渲染的身份分别保留。
