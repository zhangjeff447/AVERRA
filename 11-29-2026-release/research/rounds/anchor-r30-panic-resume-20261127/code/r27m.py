"""R27：动量 + 实盘风控刹车 的长期压力测试（描述性）。"""
import io, json, zipfile, math, numpy as np, pandas as pd
D = './research-workspace/r27/data/'
import sys; sys.path.insert(0, './research-workspace/r29'); import macro
def french(z, section=0):
    t = zipfile.ZipFile(D + z).read(zipfile.ZipFile(D + z).namelist()[0]).decode('latin1').splitlines()
    blocks, cur = [], None
    for l in t:
        if l.startswith(','): cur = [l]; blocks.append(cur); continue
        if cur is not None and l[:8].strip().isdigit(): cur.append(l)
        elif cur is not None and cur[1:]: cur = None
    df = pd.read_csv(io.StringIO('\n'.join(blocks[section])), index_col=0)
    df.index = pd.to_datetime(df.index.astype(str)); df = df.astype(float)
    assert not (df <= -99.99).any().any()
    return df/100
VW, EW, FF = french('10_Portfolios_Prior_12_2_Daily_CSV.zip', 0), french('10_Portfolios_Prior_12_2_Daily_CSV.zip', 1), french('F-F_Research_Data_Factors_daily_CSV.zip')
idx = VW.index.intersection(FF.index)
RF = FF.RF.reindex(idx); MKT = (FF['Mkt-RF'] + FF.RF).reindex(idx)
def cboe(f):
    s = pd.read_csv(D + f); s.index = pd.to_datetime(s.DATE, format='%m/%d/%Y'); return s.CLOSE.astype(float)
VIX = cboe('VIX-cboe-original.csv')
VXN = cboe('VXN-cboe-original.csv')
try:
    yv = pd.read_csv(D + 'VXN-yahoo-daily.csv'); dcol = yv.columns[0]
    ccol = yv.columns[1]
    yv.index = pd.to_datetime(yv[dcol]); VXN = pd.concat([yv[ccol].astype(float)[yv.index < VXN.index[0]], VXN])
except FileNotFoundError:
    pass
VIX = VIX.reindex(idx).ffill(limit=3); VXN = VXN.reindex(idx).ffill(limit=3)
Q = json.load(open('./research-workspace/r27/data/chained-daily.json'))['QQQ'] if __import__('os').path.exists('./research-workspace/r27/data/chained-daily.json') else None
QQQ = pd.Series({pd.Timestamp(d): v['adj']['c'] for d, v in Q.items()}).sort_index() if Q else None

def recovery(px):
    r = px.pct_change(); ma50, ma200 = px.rolling(50).mean(), px.rolling(200).mean()
    ok = (px > ma200) & (ma50 > ma200) & (px/px.shift(20) - 1 > 0) & (r.rolling(20).std()*math.sqrt(252) < .35)
    streak = ok.astype(int).groupby((~ok).cumsum()).cumsum()
    return streak

def run(ret, start, end, *, brakes=True, rec_px=None, drag=0., cost=.001, th=.10, use_trend=True, use_stress=True, use_vol=True, th_off=None, stress_mode='always', panic_resume=None):
    ret = ret.loc[start:end]; days = ret.index
    allr = ret if rec_px is None else ret
    full = (1 + VW_cache[ret.name]).cumprod() if ret.name in VW_cache else None
    P = (1 + RETS[ret.name]).cumprod(); ma200 = P.rolling(200).mean(); vol63 = RETS[ret.name].rolling(63).std()*math.sqrt(252)
    rec = recovery(rec_px if rec_px is not None else (1 + MKT).cumprod())
    nav, e_prev, peak, paused, pause_i, stage, resume_i = 1., 0., 1., False, None, 1., None
    month, sc, banned = None, 1., False; out, ev = [], []
    for i, d in enumerate(days):
        j = RETS.index.get_loc(d); prior = RETS.index[j-1]
        if brakes:
            streak = rec.get(prior, 0)
            panic_prior = (VIX.get(prior, 0) or 0) >= 30 or (VXN.get(prior, 0) or 0) >= 35
            early = (panic_resume is not None and paused and i - pause_i >= panic_resume and panic_prior
                     and not macro.on(prior.strftime('%Y-%m-%d')))
            if early: ev.append((d, 'EARLY_RESUME'))
            if paused and (early or (i - pause_i >= 30 and streak >= 5)):
                paused = False; peak = nav; stage = .5; resume_i = i; ev.append((d, 'RESUME'))
            elif not paused and stage < 1 and resume_i is not None and streak >= 5:
                stage = .75 if stage == .5 and i - resume_i >= 5 else 1. if stage == .75 and i - resume_i >= 10 else stage
            if d.strftime('%Y-%m') != month:
                month = d.strftime('%Y-%m'); banned = False
                v = vol63.get(prior); sc = (min(1., .25/v) if v and v > 0 else 1.) if use_vol else 1.
            trend = (P[prior] > ma200[prior] if not math.isnan(ma200[prior]) else True) if use_trend else True
            if not trend: banned = True
            want = 0. if (paused or banned) else stage*sc
            stress = (VIX.get(prior, 0) or 0) >= 30 or (VXN.get(prior, 0) or 0) >= 35
            mon = macro.on(prior.strftime('%Y-%m-%d'))
            gate = use_stress and (stress_mode == 'always' or (stress_mode == 'macro' and mon))
            e = min(want, e_prev) if (stress and gate) else want
        else:
            e = 1.
        r = ret[d]; rf = RF[d]
        nav *= 1 + e*(r - drag/252) + (1 - e)*rf - cost*abs(e - e_prev)
        e_prev = e
        if brakes:
            peak = max(peak, nav)
            th_now = th if (th_off is None or macro.on(d.strftime('%Y-%m-%d'))) else th_off
            if th_now is not None and not paused and nav <= (1-th_now)*peak:
                paused = True; pause_i = i; e_prev_pause = e; ev.append((d, 'PAUSE'))
        out.append((d, nav, e))
    return pd.DataFrame(out, columns=['day', 'nav', 'exp']).set_index('day'), ev

def stats(c, ev=()):
    s = c.nav/c.nav.iloc[0]; yrs = len(s)/252
    dd = s/s.cummax() - 1
    under, longest, cnt = s < s.cummax(), 0, 0
    for u in under: cnt = cnt + 1 if u else 0; longest = max(longest, cnt)
    yr = s.groupby(s.index.year).last()/s.groupby(s.index.year).first().shift(1).fillna(1.) - 1
    yr = s.resample('YE').last().pct_change(); yr.iloc[0] = s.resample('YE').last().iloc[0] - 1
    return dict(CAGR=round((s.iloc[-1]**(1/yrs) - 1)*100, 1), maxDD=round(dd.min()*100, 1),
                worst_year=f"{yr.idxmin().year} {yr.min()*100:.1f}%", underwater_yrs=round(longest/252, 1),
                invested=round(float(c.exp.mean())*100) if 'exp' in c else 100, pauses=sum(1 for e in ev if e[1] == 'PAUSE'))

RETS = pd.DataFrame({'HiVW': VW['Hi PRIOR'], 'HiEW': EW['Hi PRIOR'], 'MKT': MKT}).reindex(idx)
VW_cache = {}
def window_ret(c, a, b):
    s = c.nav.loc[a:b]; return round((s.iloc[-1]/s.iloc[0] - 1)*100, 1), round(((s/s.cummax()) - 1).min()*100, 1)

if __name__ == '__main__':
    res = {}
    WIN = {'2000–02 泡沫': ('2000-03-01', '2002-10-31'), '2007–09 金融危机': ('2007-10-01', '2009-03-09'),
           '2009 动量崩盘': ('2009-03-09', '2009-05-29'), '2020 疫情': ('2020-02-19', '2020-04-30'), '2022': ('2022-01-03', '2022-12-30')}
    for period, (a, b) in {'1990–2026': ('1990-01-02', '2026-09-30'), '1927–1989（无VIX）': ('1927-07-01', '1989-12-29')}.items():
        rows = {}
        for name, key, br, drag in [('动量最强10% 一直持有', 'HiVW', False, 0), ('动量最强10% + 实盘刹车', 'HiVW', True, 0),
                                    ('同上，每年扣2%成本', 'HiVW', True, .02), ('等权版 + 实盘刹车', 'HiEW', True, 0),
                                    ('全市场 一直持有', 'MKT', False, 0)]:
            c, ev = run(RETS[key].rename(key), a, b, brakes=br, drag=drag)
            st = stats(c, ev); st['windows'] = {w: window_ret(c, *se) for w, se in WIN.items() if period.startswith('1990')}
            rows[name] = st; print(period, name, {k: v for k, v in st.items() if k != 'windows'}, flush=True)
            if period.startswith('1990'):
                for w, v in st['windows'].items(): print('    ', w, '收益%/区间最大回撤%', v)
            if name == '动量最强10% + 实盘刹车' and period.startswith('1990'):
                print('    暂停/恢复:', [(str(d.date()), e) for d, e in ev][:60])
        res[period] = rows
    json.dump(res, open('r27-result.json', 'w'), ensure_ascii=False, indent=1, default=str)
