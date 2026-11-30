"""探索（非预注册门槛）：只允许"按今天比例 $185 买得起"的合约——选最接近平值、成本/标的价 ≤ 185/(100×638) 的看涨/看跌。"""
import importlib.util, json, numpy as np
spec=importlib.util.spec_from_file_location('r','./research-workspace/r33/r33.py'); r=importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
CAP = 185/(100*638.12)
def afford(i, dte, call, k=.92, cap=CAP):
    for step in range(0, 400):
        m = step*0.0025
        K = r.strike(r.C[i], m, call)
        p = r.bs(r.C[i], K, dte/365, r.RT[i], r.iv(i, K, k), call)
        if (p + max(.01,.025*p))/r.C[i] <= cap: return m
    return None
def run(k=.92, cap=CAP):
    R = {}
    ma = r.D.ma200.values; fom = r.first_of_month()
    def go(name, entries, dte, call):
        out=[]
        for i,j in entries:
            m=afford(i,dte,call,k,cap)
            if m is None: continue
            t=r.trade(i,dte,m,call,j,k); t['mny']=m; out.append(t)
        R[name]=out
    go('B0c 30天 买得起', [(i,r.forward_index(i,25)) for i in fom if r.forward_index(i,25)<len(r.dates)-1], 30, True)
    go('S1 趋势 30天 买得起', [(i,r.forward_index(i,25)) for i in fom if r.C[i]>ma[i] and r.V[i]<.35 and r.forward_index(i,25)<len(r.dates)-1], 30, True)
    s4=[]; nxt=0
    for i in range(1,len(r.dates)-31):
        if i>=nxt and r.C[i]>ma[i] and r.D.vxq.iloc[i]==1: s4.append((i,i+30)); nxt=i+20
    go('S4 低波动 60天 买得起', s4, 60, True)
    import datetime
    wk=[]
    for i in range(1,len(r.dates)):
        if datetime.date.fromisoformat(r.dates[i]).weekday()!=0: continue
        j=i
        while j+1<len(r.dates) and datetime.date.fromisoformat(r.dates[j+1]).isocalendar()[1]==datetime.date.fromisoformat(r.dates[i]).isocalendar()[1]: j+=1
        if j>i and j<len(r.dates)-1 and r.C[i]>ma[i] and r.D.r20.iloc[i]>0: wk.append((i,j))
    R2={}
    for i,j in wk:
        dte=r.cal_days(i,j); m=afford(i,dte,True,k,cap)
        if m is None: continue
        t=r.trade(i,dte,m,True,j,k); t['mny']=m; R2.setdefault('S5 周度 买得起',[]).append(t)
    R.update(R2)
    return R
out={}
for k in (.92,1.0):
    S=r.summarize(run(k)); out[str(k)]=S
R=run(.92)
for n,ts in R.items():
    for p in ('dev','hold'):
        t=[x for x in ts if (x['d']<'2018-01-01')==(p=='dev')]
        out['0.92'][n][p]['mny_median']=round(float(np.median([x['mny'] for x in t]))*100,2) if t else None
json.dump(out,open('./research-workspace/r33/explore-budget.json','w'),ensure_ascii=False,indent=1)
for n,row in out['0.92'].items():
    print(n.ljust(16),' | '.join(f"{p}: n{v['n']} 虚值中位{v['mny_median']}% 均{v['mean']:+.1f}% 中{v['median']:+.1f}% 胜{v['win']:.0f}% 归零{v['zero']:.0f}% 去3{v['mean_ex3']:+.1f}% 账户{v['acct20']:.2f}" for p,v in row.items()), '| IV1.0均', out['1.0'][n]['dev']['mean'], out['1.0'][n]['hold']['mean'])
