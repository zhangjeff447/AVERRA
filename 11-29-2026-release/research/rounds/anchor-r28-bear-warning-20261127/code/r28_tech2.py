import sys, numpy as np, pandas as pd
exec(open('./research-workspace/r28/r28_tech.py').read().split('# --- 指标 ---')[0].replace("print('熊市次数', len(bears))", "").replace("for pk, tr, dd in bears: print('  ', pk.date(), '→', tr.date(), f'{dd*100:.1f}%', round((tr - pk).days/30.4), '个月')", ""))
src = open('./research-workspace/r28/r28_tech.py').read(); exec(src[src.index('# --- 指标 ---'):src.index('valid = ')])
valid = {k: (P.index >= pd.Timestamp('1990-01-02')) if k.startswith('T6') else (P.index >= P.index[252]) for k in IND}
rows = []
for name, sig in IND.items():
    sig = sig.fillna(False)
    for era, a in (('全部', '1927-07-01'), ('1950后', '1950-01-01')):
        on_peak, lag_m, dd_at, remain = 0, [], [], []; n = 0
        for pk, tr, dd in bears:
            if pk < pd.Timestamp(a) or not valid[name][P.index.get_loc(pk)]: continue
            n += 1
            j = P.index.get_loc(pk)
            if sig.iloc[max(0, j-20):j+1].any(): on_peak += 1
            after = sig.loc[pk:tr]
            if after.any():
                d = after.idxmax()
                lag_m.append((d - pk).days/30.4); dd_at.append((P[d]/P[pk] - 1)*100); remain.append((P[tr]/P[d] - 1)*100)
        rows.append(dict(指标=name, 时期=era, 熊市数=n, 高点前20天内已亮=on_peak, 高点后才亮=len(lag_m),
                         亮起距高点_月=round(np.median(lag_m), 1), 亮起时已跌_pct=round(np.median(dd_at), 1),
                         亮起后到低点还跌_pct=round(np.median(remain), 1), 熊市平均总跌幅_pct=round(np.mean([d*100 for p, t, d in bears if p >= pd.Timestamp(a) and valid[name][P.index.get_loc(p)]]), 1)))
df = pd.DataFrame(rows); print(df.to_string(index=False)); df.to_csv('./research-workspace/r28/r28-tech-timing.csv', index=False)
