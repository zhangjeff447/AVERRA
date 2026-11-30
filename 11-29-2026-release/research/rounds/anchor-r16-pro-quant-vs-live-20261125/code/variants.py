"""R16 变体对比（按预注册）。"""
import json, pickle, math
import numpy as np, pandas as pd
import sim
from sim import run, metrics, eligible_sorted, live_select, CAL, IDX, P

M = pickle.load(open('preds.pkl', 'rb'))
PR, REG, BASE = M['preds'], M['regime'], M['base']
def prior(day): return CAL[IDX[day]-1]

def buffer_pick(day, held, order):
    top10 = [v['figi'] for v in order[:10]]
    keep = [f for f in top10 if f in held]
    out = keep + [v['figi'] for v in order if v['figi'] not in keep][:max(0, 5-len(keep))]
    return out[:5]

def weights(fs):
    w = min(.2, 1/len(fs)) if fs else 0
    return [(f, w) for f in fs]

def meta_mult(day, f):
    p = PR.get((prior(day), f)); b = BASE.get(int(day[:4]))
    if p is None or b is None: return 1.
    p = p['p_meta']
    return 1. if p >= b else .5 if p >= b - .05 else 0.

def blend_order(day):
    el = eligible_sorted(day)
    if not el: return el
    ps = [PR.get((prior(day), v['figi'])) for v in el]
    if any(p is None for p in ps): return el
    mom = pd.Series([v['features']['score'] for v in el]).rank(pct=True)
    tail = pd.Series([p['p_tail'] for p in ps]).rank(pct=True)
    s = .5*mom + .5*tail
    return [el[i] for i in s.sort_values(ascending=False, kind='stable').index]

def regime_exposure(day):
    p = REG.get(prior(day))
    if p is None: return 1.
    return 1. if p < .45 else .75 if p < .55 else .5 if p < .65 else .25

def V1(day, held): return weights(buffer_pick(day, held, eligible_sorted(day)))
def V2(day, held): return [(f, w*meta_mult(day, f)) for f, w in live_select(day, held)]
def V4(day, held): return weights([v['figi'] for v in blend_order(day)[:5]])
def V5(day, held): return [(f, w*meta_mult(day, f)) for f, w in V1(day, held)]
def V6(day, held): return [(f, w*meta_mult(day, f)) for f, w in weights(buffer_pick(day, held, blend_order(day)))]
def V7(day, held):
    sel = live_select(day, held)
    if not sel: return sel
    total = sum(w for _, w in sel)
    iv = []
    for f, _ in sel:
        off = IDX[day]; h = CAL[off-64:off]
        c = pd.Series([P[f]['split'][d]['c'] for d in h]); iv.append(1/max(c.pct_change().std(), 1e-4))
    return [(f, total*x/sum(iv)) for (f, _), x in zip(sel, iv)]

VARIANTS = dict(V0=(live_select, None), V1=(V1, None), V2=(V2, None), V3=(live_select, regime_exposure),
                V4=(V4, None), V5=(V5, regime_exposure), V6=(V6, regime_exposure), V7=(V7, None))
PER = dict(dev=('2019-01-02', '2022-12-30'), hold=('2023-01-03', '2026-10-30'))

if __name__ == '__main__':
    out = {}; curves = {}
    for bps in (10, 50):
        for name, (sel, ex) in VARIANTS.items():
            r = run(sel, bps=bps, exposure=ex, name=name)
            curves[(name, bps)] = r['curve']
            out[f'{name}_{bps}'] = {p: metrics(r['curve'], *se) for p, se in PER.items()}
            out[f'{name}_{bps}']['pauses'] = sum(1 for e in r['events'] if e[1] == 'PAUSE')
            print(name, bps, out[f'{name}_{bps}'], flush=True)
    json.dump(out, open('variants-result.json', 'w'), ensure_ascii=False, indent=1, default=float)
    pd.DataFrame({f'{n}_{b}': c.nav for (n, b), c in curves.items()}).to_csv('variants-curves.csv')
