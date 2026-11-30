"""R33 第二阶段 C：用真实期权价格校准后的模型，重跑 2001–2026 全部规则（预注册规则 + 买得起版）。
校准来源：Alpaca 2024-02–2026-11 QQQ 期权日线（phase2/hist-result.json）与 Robinhood 11/27 快照。"""
import importlib.util, json, math, datetime
import numpy as np

spec = importlib.util.spec_from_file_location('r', './research-workspace/r33/r33.py'); r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
eb = importlib.util.spec_from_file_location('e', './research-workspace/r33/explore_budget.py')

ATM = .91
XS = np.log([0.90, 0.95, 1.0, 1.05, 1.08, 1.10])
TAB = {'all': [1.363, 1.166, 1.0, .875, .844, .839], 'low': [1.462, 1.197, 1.0, .888, .888, .901]}
VXQ = r.D.vxq.values


def iv(i, K, k=ATM):
    x = math.log(K / r.C[i]); t = TAB['low' if VXQ[i] == 1 else 'all']
    if x < XS[0]:
        slope = (t[1] - t[0]) / (XS[1] - XS[0]); m = t[0] + slope * (x - XS[0])
    elif x > XS[-1]:
        m = t[-1]
    else:
        m = float(np.interp(x, XS, t))
    return k * r.V[i] * min(1.8, max(.5, m))


def half_spread(p, x, dte):
    ax = abs(x)
    h = (.01 if ax <= .03 else .015 if ax <= .08 else .03) if dte > 7 else (.015 if ax <= .01 else .05 if ax <= .03 else .15)
    return max(.01, p * h)


def trade(i, dte, mny, call, exit_i, k):
    S = r.C[i]; K = r.strike(S, mny, call)
    p0 = r.bs(S, K, dte / 365, r.RT[i], iv(i, K, k), call)
    left = dte - r.cal_days(i, exit_i)
    if left <= 0:
        p1 = max(r.C[exit_i] - K, 0) if call else max(K - r.C[exit_i], 0); s1 = 0
    else:
        p1 = r.bs(r.C[exit_i], K, left / 365, r.RT[exit_i], iv(exit_i, K, k), call); s1 = half_spread(p1, math.log(K / r.C[exit_i]), left)
    buy = p0 + half_spread(p0, math.log(K / S), dte) + .0005
    sell = max(p1 - s1 - (.0005 if p1 > 0 else 0), 0)
    return dict(d=r.dates[i], x=r.dates[exit_i], S=S, K=K, p0=p0, cost=buy, R=sell / buy - 1, und=r.C[exit_i] / S - 1)


CAP = 185 / (100 * 650.76)


def afford(i, dte, call, k=ATM):
    for step in range(0, 600):
        m = step * .0025
        K = r.strike(r.C[i], m, call)
        p = r.bs(r.C[i], K, dte / 365, r.RT[i], iv(i, K, k), call)
        if (p + half_spread(p, math.log(K / r.C[i]), dte)) / r.C[i] <= CAP: return m
    return None


r.iv = iv; r.trade = trade          # 预注册规则函数 rules() 内部调用 r.trade / r.iv
out = {}
for k in (.85, ATM, 1.0):
    R = r.rules(k)
    # 买得起版本（同样的进出场，只换行权价）
    ma = r.D.ma200.values; fom = r.first_of_month()
    def go(entries, dte, call):
        res = []
        for i, j in entries:
            m = afford(i, dte, call, k)
            if m is not None: res.append(trade(i, dte, m, call, j, k))
        return res
    R['B0c 30天 买得起'] = go([(i, r.forward_index(i, 25)) for i in fom if r.forward_index(i, 25) < len(r.dates) - 1], 30, True)
    R['S1 趋势30天 买得起'] = go([(i, r.forward_index(i, 25)) for i in fom if r.C[i] > ma[i] and r.V[i] < .35 and r.forward_index(i, 25) < len(r.dates) - 1], 30, True)
    s4, nxt = [], 0
    for i in range(1, len(r.dates) - 31):
        if i >= nxt and r.C[i] > ma[i] and VXQ[i] == 1: s4.append((i, i + 30)); nxt = i + 20
    R['S4 低波动60天 买得起'] = go(s4, 60, True)
    out[str(k)] = r.summarize(R)
out['note'] = 'ATM=0.91×VXN；偏斜按真实日线中位数分"一年最低20%"与其他两套；价差按真实快照分档'
json.dump(out, open('./research-workspace/r33/r33-calibrated-result.json', 'w'), ensure_ascii=False, indent=1)
base = out[str(ATM)]
for n, row in base.items():
    s = []
    for p in ('dev', 'hold'):
        v = row[p]
        if not v.get('n'): s.append(f'{p}: n0'); continue
        s.append(f"{p}: n{v['n']} 均{v['mean']:+.1f}% 中{v['median']:+.1f}% 胜{v['win']:.0f}% 归零{v['zero']:.0f}% 去3{v['mean_ex3']:+.1f}% 账户{v['acct20']:.2f}")
    hi = out['1.0'][n]
    s.append(f"IV×1.0/0.91均 dev{hi['dev'].get('mean')} hold{hi['hold'].get('mean')}")
    print(n.ljust(20), ' | '.join(s))
