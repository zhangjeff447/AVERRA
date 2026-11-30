"""R15 第一步：一只一只地把已下载完的股票变成"每日特征 + 未来收益标签"。只读 K 线，不联网、不下单。
用法：python3 features.py [数据根目录]   （默认 ~/averra-data；已处理且源文件没变的股票会跳过）"""
import json, re, sys, gzip, math
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path.home()/'averra-data')
HERE = Path(__file__).resolve().parent; OUT = HERE/'feat'; OUT.mkdir(exist_ok=True)
CAL = pd.Index(sorted(json.load(open(ROOT/'SP500-data-20261125/calendar.json'))))
IV = json.load(open(ROOT/'membership/intervals.json'))['intervals']

def finished():
    log = (ROOT/'SP500-data-20261125/download.log').read_text()
    return [m.group(1) for m in re.finditer(r'\d+/\d+ (\S+?)：(新下载|跳过|无数据|没有)', log)] if log else []

def intraday(sym):
    rows = []
    for f in sorted((ROOT/'SP500-5min-2018-2026'/sym).glob('*.csv.gz')):
        df = pd.read_csv(f)
        if len(df): rows.append(df)
    if not rows: return None
    b = pd.concat(rows); t = pd.to_datetime(b['t'], utc=True).dt.tz_convert('America/New_York')
    b['day'] = t.dt.strftime('%Y-%m-%d'); b['hm'] = t.dt.hour*60 + t.dt.minute
    b = b[(b.hm >= 570) & (b.hm < 960)].sort_values('t')
    def agg(g):
        if len(g) < 12: return pd.Series(dict(first30=np.nan, last30=np.nan, rv=np.nan))
        c = g['c'].to_numpy(); o0 = g['o'].iloc[0]
        lr = np.diff(np.log(c))
        return pd.Series(dict(first30=c[5]/o0-1, last30=c[-1]/c[-7]-1, rv=float((lr**2).sum())))
    return b.groupby('day').apply(agg, include_groups=False)

def build(sym):
    p = ROOT/'SP500-daily-2018-2026'/sym/'daily-all.csv'
    if not p.exists(): return None, 'no_daily'
    d = pd.read_csv(p).set_index('day').reindex(CAL)
    if d['c'].notna().sum() < 300: return None, 'short'
    o, h, l, c, v, n = (d[k].astype(float) for k in 'ohlcvn')
    r = c/c.shift(1) - 1; lr = np.log(c/c.shift(1))
    f = pd.DataFrame(index=CAL)
    for k in (1, 5, 21, 63, 126): f[f'r{k}'] = c/c.shift(k) - 1
    f['mom12_1'] = c.shift(21)/c.shift(252) - 1; f['mom6_1'] = c.shift(21)/c.shift(126) - 1
    f['mom_score'] = .5*(f.mom12_1 + f.mom6_1)
    f['vol21'] = lr.rolling(21).std(); f['vol63'] = lr.rolling(63).std()
    f['d_ma50'] = c/c.rolling(50).mean() - 1; f['d_ma200'] = c/c.rolling(200).mean() - 1
    f['h52'] = c/h.rolling(252).max()
    dv = c*v; f['dv_ratio'] = dv.rolling(5).mean()/dv.rolling(60).mean(); f['log_dv60'] = np.log(dv.rolling(60).mean())
    f['udv50'] = (v.where(r > 0, 0).rolling(50).sum())/(v.where(r < 0, 0).rolling(50).sum()+1)
    clv = (((c-l)-(h-c))/(h-l)).where(h > l, 0)
    f['cmf50'] = (clv*v).rolling(50).sum()/v.rolling(50).sum()
    f['vcr'] = lr.rolling(20).std()/lr.rolling(100).std()
    f['on21'] = np.log(o/c.shift(1)).rolling(21).sum(); f['id21'] = np.log(c/o).rolling(21).sum()
    f['clv21'] = clv.rolling(21).mean()
    ts = v/n; tsm = ts.rolling(60).mean()
    f['ts_rel'] = ts.rolling(5).mean()/tsm
    f['bigbuy21'] = (np.sign(r)*(ts/tsm - 1)).rolling(21).sum()
    it = intraday(sym)
    if it is not None:
        it = it.reindex(CAL)
        f['first30_21'] = it.first30.rolling(21, min_periods=15).mean()
        f['last30_21'] = it.last30.rolling(21, min_periods=15).mean()
        f['rv21'] = np.sqrt(it.rv.rolling(21, min_periods=15).mean())
    else:
        f['first30_21'] = f['last30_21'] = f['rv21'] = np.nan
    # 标签：明天开盘买 → 21 个交易日后开盘卖；5 日版同理
    f['y21'] = o.shift(-22)/o.shift(-1) - 1; f['y5'] = o.shift(-6)/o.shift(-1) - 1
    f['in_sp'] = [any(a <= x < b for a, b in IV.get(sym, [])) for x in CAL]
    f['sym'] = sym
    f = f[(f.index >= '2019-01-02') & f.in_sp & f.mom12_1.notna() & f.vol63.notna()]
    return f.drop(columns='in_sp'), 'ok'

if __name__ == '__main__':
    done = finished(); stat = {}
    for i, sym in enumerate(done):
        src = ROOT/'SP500-daily-2018-2026'/sym/'daily-all.csv'
        out = OUT/f'{sym}.csv.gz'
        if out.exists() and src.exists() and out.stat().st_mtime > src.stat().st_mtime:
            stat[sym] = 'cached'; continue
        f, why = build(sym); stat[sym] = why
        if f is not None and len(f):
            f.to_csv(out, index_label='day', float_format='%.6g', compression=dict(method='gzip', mtime=0))
            stat[sym] = f'ok:{len(f)}'
        print(f'{i+1}/{len(done)} {sym} {stat[sym]}', flush=True)
    json.dump(stat, open(HERE/'features-status.json', 'w'), ensure_ascii=False, indent=0)
