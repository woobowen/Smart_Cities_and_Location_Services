"""Render the B_SH30 feature and peak comparison from published metric files."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np


def render(directory, output):
    scores = json.loads((directory/'metrics.json').read_text())
    feature = ['F0_F'+str(i) for i in range(1,6)] + ['F_COMBO']
    sets = ['Historical mean','Yesterday','Week lag','Historical median','Selected XGBoost','Graph']
    models = ['mean','yesterday','week','median',scores['tree'],'B_DEEP']
    output.mkdir(parents=True,exist_ok=True)
    with (output/'basic_values.csv').open('w',newline='') as fp:
        table = csv.writer(fp)
        table.writerow(['partition','comparison','metric','group','direction','value'])
        for arm in feature:
            for i,d in enumerate(('in','out')):
                delta = scores['dev']['F0']['mae'][i]-scores['dev'][arm]['mae'][i]
                table.writerow(['dev',arm,'parent_minus_child_mae','all',d,delta])
        for arm in models:
            for peak,value in scores['confirm'][arm]['peaks'].items():
                table.writerow(['confirm',arm,'mean_absolute_error',peak,'in_out',value])

    plt.rcParams.update({'svg.fonttype':'none','pdf.fonttype':42,'axes.spines.top':False,
                         'axes.spines.right':False,'font.family':'DejaVu Sans','text.color':'#2D3238',
                         'axes.labelcolor':'#2D3238','xtick.color':'#2D3238','ytick.color':'#2D3238'})
    fig, (a,b) = plt.subplots(1,2,figsize=(11.2,6.1),layout='constrained',gridspec_kw={'wspace':0.12})
    fig.suptitle('Shanghai next-day metro demand  |  B_SH30',x=.015,ha='left',fontsize=17,fontweight='bold')
    idx = np.arange(len(feature))
    for i,(label,mark,color) in enumerate([('Inflow','o','#5B9FBE'),('Outflow','D','#8177A8')]):
        delta = [scores['dev']['F0']['mae'][i]-scores['dev'][arm]['mae'][i] for arm in feature]
        a.scatter(delta,idx+.12*(2*i-1),label=label,marker=mark,color=color,edgecolors='#2D3238',
                  linewidths=.5,s=42,zorder=3)
    a.axvline(0,color='#70757A',linewidth=.85)
    a.set_yticks(idx,['Daily shape','Recent trend','Weekly recurrence','Adjacent stations','Business calendar / history','Combined groups'])
    a.invert_yaxis()
    a.set_xlabel('MAE reduction vs. F0 (passengers per cell)')
    a.set_title('Feature additions, 27 May–2 Jun',loc='left',pad=10)
    a.grid(axis='x',color='#DDE3E7')
    a.set_axisbelow(True)
    a.legend(loc='upper right',frameon=False)
    y = np.arange(len(models))
    for j,(peak,style,color) in enumerate([('am','/','#D3EAF5'),('pm','\\','#F5D9B8')]):
        val = [scores['confirm'][m]['peaks'][peak] for m in models]
        b.barh(y+.15*(2*j-1),val,height=.27,label=('07:00–09:00' if peak=='am' else '17:00–19:00'),
               color=color,edgecolor='#2D3238',linewidth=.5,hatch=style)
    b.set_yticks(y,sets)
    b.invert_yaxis()
    b.set_xlim(left=0)
    b.set_xlabel('MAE (passengers per cell)')
    b.set_title('Peak windows, 3–9 Jun',loc='left',pad=10)
    b.grid(axis='x',color='#DDE3E7')
    b.set_axisbelow(True)
    b.legend(loc='upper right',frameon=False)
    fig.text(.016,-.035,'302 stations, 7 dates per panel. A cell is one station × half hour × direction.',fontsize=9,color='#70757A')
    for ext in ('svg','pdf','png'):
        fig.savefig(output/('basic_results.'+ext),dpi=210, bbox_inches='tight',pad_inches=.14)
    plt.close(fig)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('result_dir',type=Path)
    parser.add_argument('figure_dir',type=Path)
    opts=parser.parse_args()
    render(opts.result_dir,opts.figure_dir)
