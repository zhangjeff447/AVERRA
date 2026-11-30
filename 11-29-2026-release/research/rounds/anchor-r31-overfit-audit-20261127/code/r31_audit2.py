import sys, json, math, numpy as np, pandas as pd
sys.path.insert(0, './research-workspace/r31'); sys.path.insert(0, './research-workspace/r16')
import r31sim as S
from r31sim import run, metrics, live_vectors
from signals import issuer_unique
import gzip
ALL = ('2018-01-02', '2026-10-30'); PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))
SYM = {}
for x in json.load(gzip.open('HISTORY-EXTENDED.json.gz'))['frozen']['schedule']:
    for m in x['selected']: SYM[m['figi']] = m['symbol']
f3 = lambda r: tuple(metrics(r['curve'], *ALL)[k] for k in ('CAGR_pct', 'maxDD_pct', 'Calmar'))
base = run(); B = f3(base); print('实盘复刻 2018-01–2026-10', B)
def sel_n(n):
    def s(day, nn=5):
        el = S.ranked(day)[:n]; w = min(1/n, 1/len(el)) if el else 0; return [(v['figi'], w) for v in el]
    return s
orig_ranked = S.ranked
import signals, sim
orig_feat = S.live_vectors
def with_score(kind):
    cache = {}
    def lv(day):
        if day in cache: return cache[day]
        prior = S.CAL[S.IDX[day]-1]; vec = []
        for m in sim.MEMBERS[day[:4]]:
            f, _ = signals.features(S.P[m['figi']], S.CAL, prior)
            if f:
                exp = [d for d in S.CAL if d <= prior][-253:]; c = [S.P[m['figi']]['split'][d]['c'] for d in exp]
                f = dict(f); f['score'] = {'12-1': c[-22]/c[-253]-1, '6-1': c[-22]/c[-127]-1, '9-1': c[-22]/c[-190]-1}[kind]
                f['eligible'] = f['close'] > f['ma50'] > f['ma200'] and f['score'] > 0
            vec.append(dict(m, features=f or {}))
        cache[day] = vec; return vec
    return lv
S.select = sel_n(5)
for kind in ('12-1', '6-1', '9-1'):
    S.live_vectors = with_score(kind); S.ranked = lambda day: issuer_unique(sorted([v for v in S.live_vectors(day) if v['features'].get('eligible')], key=lambda r: (-r['features']['score'], r['figi'])))
    print('动量只用', kind, f3(run()))
S.live_vectors = orig_feat; S.ranked = orig_ranked
for vt in (.20, .30):
    ov = S.vol_scale
    def vs(day, figis, weights, vt=vt, ov=ov): x = ov(day, figis, weights); return min(1., x*vt/.25) if x else x
    S.vol_scale = vs; print('波动目标', vt, f3(run())); S.vol_scale = ov
# 4) 压缩夏普
r = base['curve'].nav.pct_change().dropna(); r = r[(r.index >= ALL[0])]
sr = r.mean()/r.std(); T = len(r); sk = float(pd.Series(r).skew()); ku = float(pd.Series(r).kurt()) + 3
from statistics import NormalDist
N = NormalDist()
for n_trials in (50, 200, 500):
    emc = 0.5772156649
    v_sr = 1/T   # 各试验夏普方差的粗估（日度）
    sr0 = math.sqrt(v_sr)*((1-emc)*N.inv_cdf(1-1/n_trials) + emc*N.inv_cdf(1-1/(n_trials*math.e)))
    dsr = N.cdf((sr - sr0)*math.sqrt(T-1)/math.sqrt(1 - sk*sr + (ku-1)/4*sr**2))
    print(f'压缩夏普：年化夏普 {sr*math.sqrt(252):.2f}，假设试过 {n_trials} 个版本 → 真实夏普>0 的概率 {dsr*100:.1f}%（门槛年化夏普 {sr0*math.sqrt(252):.2f}）')
