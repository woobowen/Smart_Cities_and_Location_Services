"""Build minimal teacher ZIP from an explicit, public-safe allowlist; no raw data.
The accepted PDFs and notebooks are single copies at archive root. Relative
imports, font palette and report sources retain their actual project structure.
"""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import argparse,hashlib,json,zipfile
ROOT=Path(__file__).resolve().parents[2];TASK=ROOT/'task2'
def sha(b):return hashlib.sha256(b).hexdigest()
README='''# 《智慧城市与位置服务》实验二提交说明

学生：吴博闻（10245102410）。本包对应最新两份教师PPT，第25页实验报告≤10页。

- `Experiment_Report.pdf`：10页教师版，含时间收入、10/30/60分钟统计窗口、10/20/30分钟实际决策频率、NSGA-II/III/加权KM的纯送客距离主目标及历史车费对照、拓展讨论。
- `Process_Report.pdf`：原已认可16页AI过程报告，字节保持不变。
- `作业2_运力调度_完成版.ipynb`：基础TBG TODO1–5、finalize、BB/KM、竞争比、基础NSGA-II。
- `多目标与强化学习派单_完成版.ipynb`：Part A/B、教师原测试、300回合教学训练、九题直接答案、混合初始化和全部拓展结果。
- `task2/src/`和所需scripts保留真实import层级；`task2/results/`存安全汇总与最小三个冻结模型；`task2/public_results/evolution/`存无逐单membership的真实前沿/收敛输入。
- 教师版LaTeX源和SVG/PDF位于`task2/reports/teacher_submission_20261113/`，公共P2配色位于`templates/latex/common/`。

## 阅读与执行

解压整个目录，先读两个PDF，再按“基础→进阶”打开两本Notebook。必须保留`task2/`和`templates/`相对层级。Notebook读取部分真实历史汇总，也执行自己的参考实验；加载汇总不等于重训全部正式模型。

依赖已在Linux CPython3.12.3及requirements版本上核验。另需Jupyter前端（自行选用）；Kernel可使用Python3/项目venv：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m ipykernel install --prefix .venv --name smartcities_dispatch --display-name 'Smart Cities project .venv'
.venv/bin/python task2/scripts/fetch_public_data.py
```

公开数据来源：[Dingqi Yang Foursquare研究数据页](https://sites.google.com/site/yangdingqi/home/foursquare-dataset)。脚本从作者公开来源获取ZIP，核验SHA和固定转换规则，保留作者获取回执。没有额外再分发授权，所以包内不含原始Foursquare CSV、教师数据ZIP、逐条签到、代理OD、逐单派单、视频或私人聊天原帧。取得数据前，可直接阅读全部Notebook已核验输出与报告、重画公开统计图、运行合成数学测试；运行含真实代理数据的Cell须先合法获取数据。

两本Notebook已在原工作区fresh Kernel通过；本包独立解包另核对所有import/历史文件并执行合成核心测试和数据来源获取/重放验证，实际范围见交付审查记录。进阶Notebook自己的默认参考实验会运行多组EA和300回合教学模型，不会改写三个冻结正式Q模型，也不重跑115次历史EA。

## 三个不同层次的复现入口

从包根目录运行（命令可将`.venv/bin/python`换成当前环境Python）：

```bash
# 无原始数据即可从安全汇总重画全部新图，包括两个图型候选
.venv/bin/python task2/scripts/build_teacher_figures.py
# 按公开逐实例表重算统计表并编译10页教师PDF
.venv/bin/python task2/scripts/build_teacher_report.py
# 取得数据后，固定原Q模型/seed，重放135条既有比较；输出目录必须全新
OPENBLAS_NUM_THREADS=1 .venv/bin/python task2/scripts/replay_teacher_time_income.py --output task2/results/local_time_replay
# 取得数据后，重算纯送客距离对照10次EA；输出目录必须全新
OPENBLAS_NUM_THREADS=1 .venv/bin/python task2/scripts/teacher_distance_pareto.py --output task2/results/local_distance_replay
# 无原始数据的合成数学、边界和原教师测试
.venv/bin/python -m pytest -q task2/tests/test_online.py task2/tests/test_evolution.py task2/tests/test_rl.py
```

PDF编译另需Linux XeLaTeX/latexmk、Poppler(pdfinfo)、DejaVu Serif/Sans、Noto Serif/Sans/Mono CJK SC（字体二进制未分发）。先读源码字体声明并安装系统所需工具；不要求Office/Windows TeX。正式Process PDF直接保留获准字节，本包不声称可逐像素重编该历史Process。

本次新增50次冻结动态策略评估；85份历史trace重聚合；纯送客距离另10次EA+41权重KM。原115次EA及全套RL训练没有重新运行。首批5与补充20是同代理池的模拟重采样，不是自然运营日期。10/30/60分钟仅统计聚合；20/30分钟是冻结策略不同调度频率迁移，未重新训练Q表。新报告与26页完整研究归档分离，包内无另附26页报告。

收入是派单确认的`5+2d`教学车费，完成收入另列；纯距离Pareto用总送客km，不能把二者等同。Q-KM不是各车队/各时段全面优于KM；额外调度成本分析不等于利润。所有思考题已在Notebook直接作答，不需访问GitHub。

`FILE_SHA256.txt`覆盖包内除自身以外所有文件。只向课程教师提交本包；本次未自动发送邮件。教师PPT记录12月8日前打包，邮箱52285903012@stu.ecnu.edu.cn；以教师后续正式通知为准。
'''
def main():
 parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path);args=parser.parse_args()
 date=datetime.now(ZoneInfo('America/New_York')).strftime('%Y%m%d')
 out=args.output or ROOT/f'releases/teacher-submission/Experiment2_Teacher_Submission_FINAL_{date}.zip'
 if out.exists():parser.error('Refuse overwrite existing package; use a fresh output filename')
 payload={}
 def add(source,target=None):
  source=Path(source);assert source.is_file() and not source.is_symlink(),source
  name=target or str(source.relative_to(ROOT));assert name not in payload,name;payload[name]=source.read_bytes()
 add(TASK/'reports/teacher_submission_20261113/Experiment_Report_Teacher.pdf','Experiment_Report.pdf')
 add(TASK/'reports/process/Process_Report.pdf','Process_Report.pdf')
 assert sha(payload['Process_Report.pdf'])=='c96c96bd267aaffd99232d23432bfe9dbc4804352acd0c25c145e9ddfa803e2f'
 add(TASK/'notebooks/作业2_运力调度_完成版.ipynb','作业2_运力调度_完成版.ipynb')
 add(TASK/'notebooks/实验3_多目标与强化学习派单_完成版.ipynb','多目标与强化学习派单_完成版.ipynb')
 add(TASK/'requirements.txt','requirements.txt')
 for p in (TASK/'src').glob('*.py'):add(p)
 scripts=['build_figures.py','build_teacher_figures.py','build_teacher_report.py','fetch_public_data.py','run_rl.py','experiment_cli.py','teacher_time_income.py','replay_teacher_time_income.py','teacher_distance_pareto.py']
 for name in scripts:add(TASK/'scripts'/name)
 for name in ['test_online.py','test_evolution.py','test_rl.py']:add(TASK/'tests'/name)
 add(ROOT/'templates/latex/common/p2_cloud_sorbet_colors.tex');add(TASK/'reports/common.tex')
 report=TASK/'reports/teacher_submission_20261113';add(report/'main.tex')
 for p in (report/'tables').glob('*.tex'):add(p)
 for p in (report/'figures').iterdir():
  if p.suffix in ['.pdf','.svg','.json']:add(p)
 add(TASK/'results/evolution/summary.csv')
 active=json.loads((TASK/'results/rl/ACTIVE_RUNS.json').read_text());add(TASK/'results/rl/ACTIVE_RUNS.json')
 for p in active['active_day_metrics']:add(TASK/p)
 for fleet in [40,60,100]:
  for name in ['model.npz','manifest.json']:add(TASK/f'results/rl/final_v1/q_f{fleet}'/name)
 for p in (TASK/'results/teacher_submission_20261113').iterdir():
  if p.is_file():add(p)
 for p in (TASK/'results/teacher_submission_20261113/distance_pareto').iterdir():
  if p.is_file():add(p)
 add(TASK/'public_results/evolution/metrics.json')
 provenance=json.loads((report/'figures/pareto_and_convergence.json').read_text())
 for name in provenance['input_sha256']:
  p=ROOT/name
  if str(p.relative_to(ROOT)) not in payload:add(p)
 payload['README_提交说明.md']=README.encode()
 payload['FILE_SHA256.txt']=''.join(f'{sha(data)}  {name}\n' for name,data in sorted(payload.items())).encode()
 prefix='Experiment2_Teacher_Submission_FINAL/'
 out.parent.mkdir(parents=True,exist_ok=True)
 stamp=datetime.now(ZoneInfo('America/New_York'));dt=(stamp.year,stamp.month,stamp.day,stamp.hour,stamp.minute,stamp.second)
 with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
  for name,data in sorted(payload.items()):
   entry=zipfile.ZipInfo(prefix+name,date_time=dt);entry.compress_type=zipfile.ZIP_DEFLATED;entry.external_attr=0o100644<<16;z.writestr(entry,data)
 receipt={'path':str(out),'bytes':out.stat().st_size,'sha256':sha(out.read_bytes()),'members':len(payload),'created_local':stamp.isoformat(),'root':prefix,'scope':'explicit safe allowlist; no raw data; independent unpack validation required'}
 (TASK/'evidence/teacher_submission_20261113/teacher_zip_build.json').write_text(json.dumps(receipt,indent=2))
 print(json.dumps(receipt,indent=2))
if __name__=='__main__':main()
