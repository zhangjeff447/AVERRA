from pathlib import Path
import json
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from matplotlib import font_manager
HERE=Path(__file__).resolve().parent
font_manager.fontManager.addfont('/System/Library/Fonts/Hiragino Sans GB.ttc')
plt.rcParams.update({'font.family':'Hiragino Sans GB','font.size':11,'axes.unicode_minus':False})
examples=json.load(open(HERE/'examples.json'))
fig,axes=plt.subplots(3,1,figsize=(14,15),layout='constrained')
def candles(ax,bars):
 for i,r in enumerate(bars.itertuples()):
  color='#168578' if r.c>=r.o else '#bc4a57'
  ax.vlines(i,r.l,r.h,color=color,lw=1)
  ax.add_patch(Rectangle((i-.28,min(r.o,r.c)),.56,max(abs(r.c-r.o),.02),color=color))
 ax.set_xticks(range(0,len(bars),max(1,len(bars)//7)),bars.index[::max(1,len(bars)//7)],fontsize=9)
 ax.spines[['top','right']].set_visible(False);ax.grid(axis='y',alpha=.12)

for ax,kind in zip(axes,('W','M','R23')):
 example=examples[kind];bars=pd.read_csv(HERE/f'{kind}-bars.csv',index_col=0)
 candles(ax,bars)
 if kind in ('W','M'):
  p=example['pattern'];offset=example['slice_start']
  points=p['points'];x=[r['index']-offset for r in points];y=[r['price'] for r in points]
  left=bars.iloc[:x[0]]
  initial=int(left.h.argmax()) if kind=='W' else int(left.l.argmin())
  first_price=float(left.h.iloc[initial] if kind=='W' else left.l.iloc[initial])
  bx=p['break_at']-offset
  ax.plot([initial,*x,bx],[first_price,*y,float(bars.c.iloc[bx])],color='#d78918',lw=3.2,marker='o',markersize=7,label=f'{kind} 形关键转折')
  width=float(bars.h.max()-bars.l.min())
  labels=['底一','颈线高点','底二'] if kind=='W' else ['顶一','颈线低点','顶二']
  for xx,yy,label in zip(x,y,labels):
   below=(kind=='W' and label.startswith('底')) or (kind=='M' and label.startswith('颈'))
   ax.annotate(f'{label} {yy:.2f}',(xx,yy),xytext=(0,-27 if below else 17),textcoords='offset points',ha='center',
               color='#8e5c0c',fontsize=11,fontweight='bold')
  neck=p['neck'];ax.axhline(neck,color='#426eaa',ls='--',lw=1.6,label=f'颈线 {neck:.2f}')
  extreme=min(y) if kind=='W' else max(y)
  ax.axhspan(min(y[0],y[2])-.25*p['atr'],max(y[0],y[2])+.25*p['atr'],alpha=.08,color='#168578' if kind=='W' else '#bc4a57')
  for key,label,color,above in [('known_at','W底候选可识别' if kind=='W' else 'M顶候选可识别','#7854a0',kind=='M'),
                                ('break_at','收盘突破颈线' if kind=='W' else '收盘跌破颈线','#426eaa',kind=='W'),
                                ('retest_at','回踩颈线后收回' if kind=='W' else '反抽颈线受阻','#168578',kind=='W')]:
   at=p[key]-offset
   price=float(bars.c.iloc[at])
   ax.scatter(at,price,s=65,color=color,zorder=5)
   dx=-38 if key=='known_at' else -75 if key=='break_at' else -10
   dy=35 if above else -40
   if key=='retest_at':dy=-43 if kind=='W' else 42
   if key=='known_at' and kind=='M':dy=12;dx=-40
   ax.annotate(label+'\n'+bars.index[at],(at,price),xytext=(dx,dy),textcoords='offset points',ha='center',
               color=color,fontsize=10,arrowprops={'arrowstyle':'->','color':color,'lw':1})
  ax.set_title(f'{example["symbol"]} · {kind} {"底" if kind=="W" else "顶"}历史实例 · 先识别，再确认颈线，最后观察回踩',loc='left',fontsize=13,pad=15)
  ax.margins(y=.23)
  ax.legend(loc='upper left',frameon=False,ncol=2)
 else:
  start=example['selected_at']-example['slice_start']
  allowed=example['allowed_at']-example['slice_start']
  x=np.arange(len(bars))
  ceiling=bars.r23_support+bars.r23_atr
  ax.plot(x,bars.r23_support,color='#168578',lw=1.5,label='前20日支撑区参考')
  ax.plot(x,ceiling,color='#168578',lw=1.2,ls='--',label='支撑参考＋1 ATR')
  ax.plot(x,bars.r23_center,color='#7854a0',lw=1.2,label='20日中线（EN1 原规则）')
  ax.axvspan(start,allowed,alpha=.1,color='#d78918',label=f'等待 {example["waited_sessions"]} 个交易日')
  ax.axvline(start,color='#d78918',lw=1.2)
  ax.annotate('假设当日新入选\n'+bars.index[start],(start,bars.h.iloc[start]),xytext=(-30,32),textcoords='offset points',
    ha='center',color='#9c6717',arrowprops={'arrowstyle':'->','color':'#9c6717'})
  ax.scatter(allowed-1,bars.c.iloc[allowed-1],s=70,color='#168578',zorder=5)
  ax.annotate('前一收盘满足 EN1\n'+bars.index[allowed-1],(allowed-1,bars.c.iloc[allowed-1]),xytext=(-65,-42),textcoords='offset points',
    ha='center',color='#168578',arrowprops={'arrowstyle':'->','color':'#168578'})
  ax.axvline(allowed,color='#168578',ls=':',lw=1.5)
  ax.annotate('次日允许继续买入校验\n'+bars.index[allowed],(allowed,bars.h.iloc[allowed]),xytext=(40,36),textcoords='offset points',
    ha='center',color='#168578',arrowprops={'arrowstyle':'->','color':'#168578'})
  ax.set_title(f'{example["symbol"]} · R23 等回踩位置演示 · 假设新入选，最多等10个交易日',loc='left',fontsize=13,pad=15)
  ax.legend(loc='upper left',frameon=False,ncol=2,fontsize=9)
  ax.margins(y=.28)
fig.suptitle('Anchor 结构画线 · W底、M顶与 R23 等回踩',fontsize=19,fontweight='bold')
fig.supxlabel('历史图示；W/M为新增研究定义，EN1位置通过仍需原策略其他条件；未表示实际买卖',fontsize=11)
fig.savefig(HERE/'W底-M顶-R23回踩.png',dpi=150)
