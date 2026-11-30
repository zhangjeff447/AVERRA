"""R28 宏观面：python3 r28_macro.py <FRED csv 目录>。只用发布后才能知道的数据（按发布滞后平移）。"""
import sys, os, math, json, numpy as np, pandas as pd
D = sys.argv[1]
exec(open('./research-workspace/r28/r28_tech.py').read().split('# --- 指标 ---')[0].replace("print('熊市次数', len(bears))", "").replace("for pk, tr, dd in bears: print('  ', pk.date(), '→', tr.date(), f'{dd*100:.1f}%', round((tr - pk).days/30.4), '个月')", ""))
def fred(s, lag_days=0, monthly=False):
    f = os.path.join(D, s + '.csv')
    if not os.path.exists(f): return None
    x = pd.read_csv(f); x.index = pd.to_datetime(x.iloc[:, 0]); x = pd.to_numeric(x.iloc[:, 1], errors='coerce').dropna()
    if monthly: x.index = x.index + pd.offsets.MonthBegin(1)          # 月度数据：下月初才知道
    x.index = x.index + pd.Timedelta(days=lag_days)
    return x.reindex(P.index, method='ffill')
dgs10, dgs2, dgs3m = fred('DGS10'), fred('DGS2'), fred('DGS3MO')
gs10, tb3 = fred('GS10', monthly=True), fred('TB3MS', monthly=True)
baa, baa10y = fred('BAA', monthly=True), fred('BAA10Y')
un = fred('UNRATE', lag_days=7, monthly=True); icsa = fred('ICSA', lag_days=5); nfci = fred('NFCI', lag_days=5)
ff = fred('FEDFUNDS', monthly=True)
IND, START = {}, {}
def add(name, sig, start):
    if sig is not None: IND[name] = sig.fillna(False); START[name] = pd.Timestamp(start)
if dgs10 is not None and dgs2 is not None: add('M1 10年-2年利差<0', (dgs10 - dgs2) < 0, '1976-07-01')
if gs10 is not None and tb3 is not None:
    s3 = (dgs10 - dgs3m) if dgs3m is not None else None
    sp = (gs10 - tb3).where(s3.isna() if s3 is not None else True, s3) if s3 is not None else (gs10 - tb3)
    add('M2 10年-3月利差<0', sp < 0, '1954-01-01')
cs = (baa - gs10) if (baa is not None and gs10 is not None) else None
if cs is not None and baa10y is not None: cs = cs.where(baa10y.isna(), baa10y)   # 1986 起用日度 BAA10Y，之前用月度 BAA−GS10
if cs is not None: add('M3 信用利差一年扩大≥1点', cs - cs.rolling(252).min() >= 1, '1954-01-01')
if un is not None:
    m3 = un.rolling(63).mean(); add('M4 萨姆规则', m3 - m3.rolling(252).min() >= .5, '1949-01-01')
if nfci is not None: add('M5 NFCI>0（金融条件偏紧）', nfci > 0, '1971-01-15')
if icsa is not None:
    a = icsa.rolling(130).mean(); add('M6 首申26周均值较52周低点升≥20%', a/a.rolling(252).min() - 1 >= .20, '1968-01-01')
if ff is not None: add('M7 一年内加息≥2点', ff - ff.shift(252) >= 2, '1955-01-01')
out = {}
for name, sig in IND.items():
    st = START[name]; bs = [(p, t, d) for p, t, d in bears if p - pd.DateOffset(months=24) >= st]
    warn, leads = 0, []
    for pk, tr, dd in bs:
        w = sig.loc[pk - pd.DateOffset(months=24):pk]
        if w.any(): warn += 1; leads.append(round((pk - w.idxmax()).days/30.4, 1))
    s = sig.loc[st:]; on = s & ~s.shift(1, fill_value=False); ons = []
    for d in s.index[on]:
        if ons and (d - ons[-1]).days < 180: continue
        ons.append(d)
    hit = sum(1 for d in ons if any(d <= p <= d + pd.DateOffset(months=24) for p, t, _ in bears))
    on_days = s.mean()
    pos = (~sig).shift(1, fill_value=True).astype(float); m = P.index >= st
    nav = (1 + pos[m]*MKT[m] + (1 - pos[m])*RF[m] - .001*pos[m].diff().abs().fillna(0)).cumprod(); bh = (1 + MKT[m]).cumprod()
    f = lambda x: (round((x.iloc[-1]**(252/len(x)) - 1)*100, 1), round((x/x.cummax() - 1).min()*100, 1))
    out[name] = dict(start=str(st.date()), bears=len(bs), warned_within_24m=warn, lead_months=leads,
                     lead_median=float(np.median(leads)) if leads else None, onsets=len(ons),
                     onsets_followed_by_bear_peak_24m=hit, on_share_pct=round(on_days*100),
                     timing=f(nav), buyhold=f(bh))
    v = out[name]
    print(f"{name}（{v['start']}起）: 高点前24个月内亮过 {warn}/{len(bs)} 次熊市，提前 中位 {v['lead_median']} 个月 {leads}；"
          f"亮起 {len(ons)} 次，其中 {hit} 次在之后24个月内迎来熊市高点；亮着的时间占 {v['on_share_pct']}%；照做 {v['timing']} vs 持有 {v['buyhold']}", flush=True)
json.dump(out, open('./research-workspace/r28/r28-macro-result.json', 'w'), ensure_ascii=False, indent=1)
