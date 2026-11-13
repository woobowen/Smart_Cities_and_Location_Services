"""Generate teacher tables and compile the separate <=10-page XeLaTeX report."""
from pathlib import Path
import json,subprocess,shutil
import pandas as pd
import numpy as np
from scipy.stats import t
TASK=Path(__file__).resolve().parents[1];OUT=TASK/'reports/teacher_submission_20261113';DATA=TASK/'results/teacher_submission_20261113'
def table(name,columns,head,rows,caption,label):
 s='\\begin{table}[H]\\centering\\small\n\\caption{'+caption+'}\\label{'+label+'}\n\\begin{tabularx}{\\linewidth}{'+columns+'}\\toprule\n'+head+r'\\\midrule'+'\n'
 s+='\n'.join(' & '.join(row)+r'\\' for row in rows)+'\n'+r'\bottomrule\end{tabularx}\end{table}'+'\n'
 (OUT/'tables'/name).write_text(s)
def main():
 (OUT/'tables').mkdir(exist_ok=True)
 d=pd.read_csv(DATA/'instances.csv');w=pd.read_csv(DATA/'windows.csv');p=pd.read_csv(DATA/'paired_windows.csv')
 primary=d[(d.cohort=='primary5')&(d.period==10)]
 rows=[]
 for fleet in [40,60,100]:
  for policy,label in [('greedy','G'),('km','K'),('qkm','Q')]:
   x=primary[(primary.fleet==fleet)&(primary.policy==policy)]
   rows.append([str(fleet),label,f'{x.revenue.mean():,.2f}',f'{x.revenue.std(ddof=1):.2f}',f'{x.answer_rate.mean():.4f}',f'{x.avg_pickup.mean():.3f}'])
 table('fleets.tex','rYrrrr','车数 & 策略 & 全天收入 & 日间SD & 服务率 & 接驾/km',rows,'首批5个共同模拟输入；收入为派单确认车费，SD按模拟日。','tab:fleets')
 rows=[]
 b=w[(w.cohort=='primary5')&(w.fleet==60)&(w.period==10)&(w.width_min==60)]
 for start,end in [(6,10),(10,16),(16,20),(20,24)]:
  x=b[(b.start_min>=start*60)&(b.end_min<=end*60)]
  rev={k:x[x.policy==k].revenue_mean.sum() for k in ['greedy','km','qkm']}
  rows.append([f'{start:02}:00--{end:02}:00',f'{x[x.policy=="km"].arrivals_mean.sum():.1f}',*[f'{rev[k]:,.2f}' for k in ['greedy','km','qkm']],f'{rev["qkm"]-rev["km"]:+.2f}'])
 table('blocks.tex','Yrrrrr','时段 & 到达单 & G收入 & K收入 & Q收入 & Q$-$K',rows,'60车固定四段分解：完整覆盖06:00--24:00，均值按5个模拟输入。','tab:blocks')
 rows=[]
 for cohort in ['primary5','secondary20']:
  x=d[(d.cohort==cohort)&(d.fleet==60)&(d.period==10)].pivot(index='seed',columns='policy',values='revenue')
  for left,right in [('qkm','km'),('qkm','greedy')]:
   delta=x[left]-x[right];mean=delta.mean();half=t.ppf(.975,len(delta)-1)*delta.std(ddof=1)/np.sqrt(len(delta))
   rows.append(['首批' if cohort=='primary5' else '补充',str(len(delta)),'Q$-$K' if right=='km' else 'Q$-$G',f'{mean:+.2f}',f'[{mean-half:.2f}, {mean+half:.2f}]'])
 table('paired.tex','Yrlrr','批次 & $n$ & 对比 & 配对均差 & 描述性t95区间',rows,'60车两批模拟分别报告；区间仅描述同代理池的重采样波动。','tab:paired')
 # Public summaries for transparent manuscript checks.
 records=[]
 for width in [10,30,60]:
  x=p[(p.cohort=='primary5')&(p.fleet==60)&(p.period==10)&(p.width_min==width)]
  for policy in ['greedy','km','qkm']:
   z=w[(w.cohort=='primary5')&(w.fleet==60)&(w.period==10)&(w.width_min==width)&(w.policy==policy)]
   records.append(dict(width_min=width,policy=policy,mean_fare_per_window=z.revenue_mean.mean(),mean_across_seed_sd=z.revenue_sd.mean(),negative_mean_qk_windows=int((x.q_minus_k_mean < -1e-7).sum()),total_windows=len(x)))
 pd.DataFrame(records).to_csv(DATA/'window_descriptives.csv',index=False)
 cmd=['latexmk','-g','-xelatex','-interaction=nonstopmode','-file-line-error','-halt-on-error','-outdir=build','main.tex']
 result=subprocess.run(cmd,cwd=OUT,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
 e=TASK/'evidence/teacher_submission_20261113';e.mkdir(parents=True,exist_ok=True);(e/'teacher_latex_build.txt').write_text(result.stdout)
 if result.returncode:raise SystemExit(result.stdout[-6000:])
 shutil.copyfile(OUT/'build/main.pdf',OUT/'Experiment_Report_Teacher.pdf')
 print(subprocess.check_output(['pdfinfo',str(OUT/'Experiment_Report_Teacher.pdf')],text=True))
if __name__=='__main__':main()
