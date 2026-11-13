"""Reproducible P2 teacher figures; all marks from public aggregate results."""
from pathlib import Path
import sys,json,hashlib
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
TASK=Path(__file__).resolve().parents[1];ROOT=TASK.parent
sys.path.insert(0,str(TASK/'scripts'));sys.path.insert(0,str(TASK/'src'))
from build_figures import P,PALETTE_PATH
from front_metrics import evaluate_front
OUT=TASK/'reports/teacher_submission_20261113/figures';DATA=TASK/'results/teacher_submission_20261113'
COL={'greedy':P['C1'],'km':P['C2'],'qkm':P['C4']};LAB={'greedy':'Greedy nearest','km':'KM immediate','qkm':'Q-KM (beta=0.5)'}
STY={'greedy':'--','km':':','qkm':'-'}
plt.rcParams.update({'font.size':9.5,'axes.labelsize':9.5,'axes.titlesize':10,'legend.fontsize':8.5,'lines.linewidth':1.5})
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(fig,name,inputs,claim):
 OUT.mkdir(exist_ok=True,parents=True)
 for ext in ['pdf','svg','png']:fig.savefig(OUT/f'{name}.{ext}',dpi=300,bbox_inches='tight',pad_inches=.04)
 (OUT/f'{name}.json').write_text(json.dumps({'figure':name,'input_sha256':{str(p.relative_to(ROOT)):sha(p) for p in inputs},'script_sha256':sha(__file__),'palette_sha256':sha(PALETTE_PATH),'claim':claim,'design_width_inches':6.65,'report_width_mm':168},indent=2))
 plt.close(fig)
def grid(ax):ax.grid(axis='y',color=P['Rule'],lw=.6);ax.set_axisbelow(True)
def timeaxis(ax):ax.set(xticks=np.arange(6,25,3),xticklabels=[f'{h:02}:00' for h in range(6,25,3)],xlim=(6,24));grid(ax)
def main():
 w=pd.read_csv(DATA/'windows.csv');pair=pd.read_csv(DATA/'paired_windows.csv');day=pd.read_csv(DATA/'instances.csv')
 base=w[(w.cohort=='primary5')&(w.fleet==60)&(w.period==10)]
 hour=base[base.width_min==60];diff=pair[(pair.cohort=='primary5')&(pair.fleet==60)&(pair.period==10)&(pair.width_min==60)]
 fig,ax=plt.subplots(2,1,figsize=(6.65,4.5),sharex=True,gridspec_kw={'height_ratios':[1.25,1]},layout='constrained')
 for p in COL:
  x=hour[hour.policy==p];t=(x.start_min+x.end_min)/120
  ax[0].plot(t,x.revenue_mean,STY[p],marker={'greedy':'o','km':'s','qkm':'^'}[p],ms=3,color=COL[p],label=LAB[p])
 ax[0].set(ylabel='Accepted fare / 60 min',title='A  Where does income arise?  |  60 vehicles, five paired simulations')
 ax[0].legend(ncol=3,loc='upper center',bbox_to_anchor=(.5,1.01),frameon=False,fontsize=7.8)
 x=(diff.start_min+diff.end_min)/120
 ax[1].bar(x,diff.q_minus_k_mean,width=.7,color=[P['C4'] if v>=0 else P['C3'] for v in diff.q_minus_k_mean],zorder=2)
 ax[1].errorbar(x,diff.q_minus_k_mean,yerr=diff.q_minus_k_sd,fmt='none',ecolor=P['Muted'],lw=.7,capsize=1.5)
 ax[1].axhline(0,color=P['Ink'],lw=.8);ax[1].set(ylabel='Q-KM minus KM',xlabel='Simulation clock (window midpoint)',title='B  Paired hourly income difference  |  error bars: sample SD, n=5')
 for a in ax:timeaxis(a)
 save(fig,'income_candidate_A',[DATA/'windows.csv',DATA/'paired_windows.csv'],'Hourly increments and paired Q-K differences; all18hours; SD over5paired simulations. Negative hours visible. Selected main income figure.')
 # Candidate B is substantially different: cumulative development plus complete-period small multiples.
 cum=pd.read_csv(DATA/'cumulative.csv');fig=plt.figure(figsize=(6.65,4.8),layout='constrained');gs=fig.add_gridspec(2,4,height_ratios=[1.6,1])
 a=fig.add_subplot(gs[0,:])
 for p in COL:
  z=cum[(cum.cohort=='primary5')&(cum.fleet==60)&(cum.period==10)&(cum.policy==p)]
  a.step(z.boundary_min/60,z.revenue_mean/1000,where='post',color=COL[p],ls=STY[p],label=LAB[p])
 a.set(ylabel='Cumulative fare (thousands)',title='Cumulative view + complete, pre-defined time blocks');timeaxis(a);a.legend(frameon=False,ncol=3,loc='upper left',fontsize=8)
 for i,(start,end) in enumerate([(6,10),(10,16),(16,20),(20,24)]):
  a=fig.add_subplot(gs[1,i]);vals=[hour[(hour.policy==p)&(hour.start_min>=start*60)&(hour.start_min<end*60)].revenue_mean.sum()/1000 for p in COL]
  a.bar(range(3),vals,color=list(COL.values()),width=.6);a.set(xticks=range(3),xticklabels=['G','K','Q'],ylim=(0,7.5),title=f'{start:02}–{end:02}')
  if i==0:a.set_ylabel('Block fare (thousands)')
  grid(a)
 save(fig,'income_candidate_B',[DATA/'windows.csv',DATA/'cumulative.csv'],'Alternative cumulative and exhaustive four-block view. Curves conceal local reversals more than candidate A; retain as review evidence.')
 fig,a=plt.subplots(figsize=(6.65,1.9),layout='constrained')
 for policy in COL:
  z=cum[(cum.cohort=='primary5')&(cum.fleet==60)&(cum.period==10)&(cum.policy==policy)]
  a.step(z.boundary_min/60,z.revenue_mean/1000,where='post',color=COL[policy],ls=STY[policy],label=LAB[policy])
 a.set(ylabel='Cumulative fare (k units)');timeaxis(a);a.legend(frameon=False,ncol=3,loc='upper left',fontsize=8)
 save(fig,'cumulative_only',[DATA/'cumulative.csv'],'Mean cumulative accepted revenue of5primary60vehicle runs. BoundaryC(k)=step[k-1].revenue.')
 # Three aggregation widths from identical trajectories, no independent repeats fabricated.
 fig,axs=plt.subplots(3,1,figsize=(6.65,4.4),sharex=True,layout='constrained')
 for a,width in zip(axs,[10,30,60]):
  z=pair[(pair.cohort=='primary5')&(pair.fleet==60)&(pair.period==10)&(pair.width_min==width)]
  x=np.r_[z.start_min.to_numpy()/60,24];y=np.r_[z.q_minus_k_mean,z.q_minus_k_mean.iloc[-1]];s=np.r_[z.q_minus_k_sd,z.q_minus_k_sd.iloc[-1]]
  a.step(x,y,where='post',color=P['C4']);a.fill_between(x,y-s,y+s,step='post',color=P['P4'],alpha=.7)
  a.axhline(0,color=P['Muted'],lw=.7);a.set_ylabel(f'{width}-min fare Δ');a.text(.01,.84,f'{int((z.q_minus_k_mean < -1e-7).sum())}/{len(z)} mean windows < 0',transform=a.transAxes,fontsize=8);timeaxis(a)
 axs[0].set_title('Same simulation, different aggregation widths  |  Q-KM minus KM, mean ± SD')
 axs[-1].set_xlabel('Simulation clock (left-closed, right-open windows)')
 save(fig,'window_granularity',[DATA/'paired_windows.csv'],'Actual10/30/60min window amounts, no interpolation; bands sample SD over5paired simulations; time bins dependent, not extra replicates.')
 fig,axs=plt.subplots(1,2,figsize=(6.65,2.85),layout='constrained')
 for p in COL:
  d=day[(day.cohort=='primary5')&(day.fleet==60)&(day.policy==p)].groupby('period')
  stats=d[['revenue','answer_rate']].agg(['mean','std'])
  for a,key,scale in [(axs[0],'revenue',1000),(axs[1],'answer_rate',1)]:
   a.errorbar(stats.index,stats[key]['mean']/scale,yerr=stats[key]['std']/scale,color=COL[p],ls=STY[p],marker='o',ms=4,capsize=2,label=LAB[p]);a.set(xticks=[10,20,30],xlabel='Allowed decision period (min)');grid(a)
 axs[0].set(ylabel='Daily accepted fare (thousands)',title='A  Frozen-policy frequency transfer');axs[1].set(ylabel='Served / all 1,500 orders',title='B  Service opportunities also change');axs[1].legend(frameon=False,fontsize=7.5,loc='lower left')
 save(fig,'decision_frequency',[DATA/'instances.csv'],'Physical/state10min unchanged; dispatch only t modulo period/10=0. Mean±SD,5same primary inputs, no retraining; fair transfer not policy optimality.')
 # Pareto and convergence use exact public historical front inputs; no EA rerun.
 met=TASK/'public_results/evolution/metrics.json';rr=json.loads(met.read_text())['rows'];bid='inner_hour18_batchseed2024'
 select=lambda **kw:[r for r in rr if all(r.get(k)==v for k,v in kw.items())]
 base=select(batch_id=bid,n_obj=2,stage='baseline');km=select(batch_id=bid,n_obj=2,algorithm='weighted_km')[0]
 fig,axs=plt.subplots(1,2,figsize=(6.65,3.4),layout='constrained');inputs=[met]
 for algo,col,marker,label in [('nsga2',P['C1'],'o','NSGA-II'),('nsga3',P['C2'],'^','NSGA-III'),('weighted_km',P['C4'],'x','Weighted KM')]:
  r=km if algo=='weighted_km' else next(x for x in base if x['algorithm']==algo and x['seed']==0)
  F=np.asarray(r['metrics']['front']);axs[0].scatter(F[:,1],-F[:,0],s=16,marker=marker,color=col,label=label,alpha=.8)
  if algo=='weighted_km':axs[1].axhline(r['metrics']['HV'],ls=':',color=col,label='KM (41 solves)');continue
  curves=[]
  for r in [x for x in base if x['algorithm']==algo]:
   p=ROOT/r['path'];inputs.append(p);raw=json.loads(p.read_text());xx=[h['generation'] for h in raw['history']]
   curves.append([evaluate_front(h['F'],raw['ideal'],raw['nadir'])['HV'] for h in raw['history']])
  arr=np.array(curves);axs[1].plot(xx,arr.mean(0),color=col,label=label,ls='-' if algo=='nsga2' else '--');axs[1].fill_between(xx,arr.min(0),arr.max(0),color=col,alpha=.18)
 axs[0].set(xlabel='Total pickup distance (km)',ylabel='Simulated fare units',title='A  Same batch, fixed seed 0')
 axs[1].set(xlabel='Generation (population 100)',ylabel='Common normalized HV',title='B  Five algorithm seeds, min–max band')
 for a in axs:a.legend(frameon=False,fontsize=7.6,loc='lower right');grid(a)
 save(fig,'pareto_and_convergence',inputs,'Historical fixed18h input,40drivers/80orders,K6/radius3, same feasible graph/normalization. Front pre-fixed seed0. All5 convergence histories. No new115EA rerun.')
 distpath=DATA/'distance_pareto/metrics.json';dm=json.loads(distpath.read_text())
 fig,axs=plt.subplots(1,2,figsize=(6.65,3.25),layout='constrained')
 for a,kind in zip(axs,['distance','fare']):
  for algo,col,marker,label in [('nsga2',P['C1'],'o','NSGA-II'),('nsga3',P['C2'],'^','NSGA-III'),('weighted_km',P['C4'],'x','Weighted KM')]:
   if kind=='distance':
    row=next(r for r in dm['rows'] if r['algorithm']==algo and (r['seed']==0 or r['seed'] is None));F=np.asarray(row['front'])
   else:
    row=km if algo=='weighted_km' else next(r for r in base if r['algorithm']==algo and r['seed']==0);F=np.asarray(row['metrics']['front'])
   a.scatter(F[:,1],-F[:,0],s=16,color=col,marker=marker,label=label,alpha=.8)
  a.set_xlabel('Total pickup distance (km)');grid(a);a.legend(frameon=False,fontsize=7.7,loc='lower right')
 axs[0].set(ylabel='Delivered OD distance (km)',title='A  Distance objective (new control)')
 axs[1].set(ylabel='Simulated fare units',title='B  Fare objective (historical)')
 save(fig,'pareto_distance_and_fare',[distpath,met],'Same frozen batch and candidate graph. New10EA runs optimize pure delivered distance, historical115 set optimizes5+2d fare. Fixedseed0 shown forII/III; KM41directions, units separate. No posthoc reprojected objective mislabeling.')
 print('Exported seven figure sets, including two income candidates, PDF/SVG/PNG and provenance.')
if __name__=='__main__':main()
