"""R28 技术面：熊市前后各指标何时亮起、误报多少、照做有没有用。"""
import sys, math, json, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r27'); import os; os.chdir('./research-workspace/r27')
from r27 import FF, VIX
MKT = (FF['Mkt-RF'] + FF.RF); RF = FF.RF
P = (1 + MKT).cumprod()
# --- 20% 之字形划分高低点 ---
def zigzag(p, th=.20):
    pts, mode, ext_i = [], 'up', 0
    for i in range(1, len(p)):
        if mode == 'up':
            if p.iloc[i] > p.iloc[ext_i]: ext_i = i
            elif p.iloc[i] <= p.iloc[ext_i]*(1 - th): pts.append(('peak', ext_i)); mode, ext_i = 'down', i
        else:
            if p.iloc[i] < p.iloc[ext_i]: ext_i = i
            elif p.iloc[i] >= p.iloc[ext_i]*(1 + th): pts.append(('trough', ext_i)); mode, ext_i = 'up', i
    if mode == 'down': pts.append(('trough', ext_i))
    return pts
z = zigzag(P)
bears = [(P.index[a[1]], P.index[b[1]], P.iloc[b[1]]/P.iloc[a[1]] - 1) for a, b in zip(z, z[1:]) if a[0] == 'peak' and b[0] == 'trough']
print('熊市次数', len(bears))
for pk, tr, dd in bears: print('  ', pk.date(), '→', tr.date(), f'{dd*100:.1f}%', round((tr - pk).days/30.4), '个月')
# --- 指标 ---
r = MKT; ma50, ma200 = P.rolling(50).mean(), P.rolling(200).mean()
IND = {
 'T1 跌破200日线': P < ma200,
 'T2 50日线<200日线': ma50 < ma200,
 'T3 12-1月收益<0': (P.shift(21)/P.shift(252) - 1) < 0,
 'T4 20日波动>25%': r.rolling(20).std()*math.sqrt(252) > .25,
 'T5 距一年高点跌≥10%': P/P.rolling(252).max() - 1 <= -.10,
 'T6 VIX≥30': (VIX.reindex(P.index) >= 30),
}
valid = {k: (P.index >= pd.Timestamp('1990-01-02')) if k.startswith('T6') else (P.index >= P.index[252]) for k in IND}
def onsets(sig, ok):
    s = (sig & ok).astype(bool); on = s & ~s.shift(1, fill_value=False); idx = list(s.index[on])
    out = []
    for d in idx:
        if out and P.index.get_loc(d) - P.index.get_loc(out[-1]) < 20 and s.loc[out[-1]:d].all(): continue
        if out and P.index.get_loc(d) - P.index.get_loc(out[-1]) < 20: continue
        out.append(d)
    return out
res = {}
for name, sig in IND.items():
    sig = sig.fillna(False); ok = valid[name]
    cover, leads, already, saved = 0, [], [], []
    nb = 0
    for pk, tr, dd in bears:
        if pk < P.index[ok.argmax()] if ok.any() else True: continue
        nb += 1
        start = pk - pd.DateOffset(months=12)
        win = sig.loc[start:tr]
        if win.any():
            d = win.idxmax(); cover += 1
            leads.append(round((d - pk).days/30.4, 1))
            already.append(round((P[d]/P[pk] - 1)*100, 1))
            saved.append(round((1 - (P[tr]/P[d]))*100, 1))     # 亮起后到低点还会再跌多少（= 若亮起即走可避开）
    ons = onsets(sig, ok)
    fwd = []
    hits = 0
    for d in ons:
        j = P.index.get_loc(d); seg = P.iloc[j:j+252]
        if len(seg) < 252: continue
        hits += int((seg.min()/P.iloc[j] - 1) <= -.10)
        fwd.append([P.iloc[min(j+k, len(P)-1)]/P.iloc[j] - 1 for k in (63, 126, 252)])
    fwd = np.array(fwd)
    allf = np.array([[P.iloc[j+k]/P.iloc[j] - 1 for k in (63, 126, 252)] for j in range(252, len(P)-252, 5) if valid[name][j]])
    # 照做：亮时空仓
    pos = (~sig).shift(1, fill_value=True).astype(float)
    def strat(a, b):
        m = (P.index >= a) & (P.index <= b); x = pos[m]; rr = r[m]; rf = RF[m]
        nav = (1 + x*rr + (1 - x)*rf - .001*x.diff().abs().fillna(0)).cumprod(); bh = (1 + rr).cumprod()
        f = lambda s: (round((s.iloc[-1]**(252/len(s)) - 1)*100, 1), round((s/s.cummax() - 1).min()*100, 1))
        return dict(timing=f(nav), buyhold=f(bh), invested=round(float(x.mean())*100))
    res[name] = dict(bears=nb, covered=cover, lead_months_median=float(np.median(leads)) if leads else None,
                     lead_months=leads, drop_already_pct=already, further_drop_after_pct=saved,
                     onsets=len(fwd), hit_rate_pct=round(hits/len(fwd)*100) if len(fwd) else None,
                     fwd_avg_pct=[round(x*100, 1) for x in fwd.mean(0)] if len(fwd) else None,
                     all_avg_pct=[round(x*100, 1) for x in allf.mean(0)],
                     use_1927=strat('1927-07-01', '2026-09-30') if not name.startswith('T6') else None,
                     use_1990=strat('1990-01-02', '2026-09-30'))
    v = res[name]
    print(f"\n{name}: 覆盖 {cover}/{nb} 次熊市；亮起相对高点 中位 {v['lead_months_median']} 个月；亮起时已跌 中位 {np.median(already) if already else None}%；亮起后还会再跌 中位 {np.median(saved) if saved else None}%")
    print(f"   亮起 {v['onsets']} 次，其中 {v['hit_rate_pct']}% 之后一年内再跌≥10%；亮起后 3/6/12 月平均 {v['fwd_avg_pct']}% vs 平时 {v['all_avg_pct']}%")
    print(f"   照做（亮时空仓）1927–2026 {v['use_1927']}  1990–2026 {v['use_1990']}")
json.dump(dict(bears=[(str(a.date()), str(b.date()), round(c*100, 1)) for a, b, c in bears], indicators=res),
          open('./research-workspace/r28/r28-tech-result.json', 'w'), ensure_ascii=False, indent=1, default=str)
