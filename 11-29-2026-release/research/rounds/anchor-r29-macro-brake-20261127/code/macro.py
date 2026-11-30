"""R29 宏观警报：日度布尔序列（索引=日历日字符串），按发布滞后平移；调用方取前一交易日的值。"""
import pandas as pd
F = './research-workspace/r28/fred/'
def load(s, monthly=False, lag_days=0):
    x = pd.read_csv(F + s + '.csv'); x.index = pd.to_datetime(x.iloc[:, 0]); x = pd.to_numeric(x.iloc[:, 1], errors='coerce').dropna()
    if monthly: x.index = x.index + pd.offsets.MonthBegin(1)
    return x.set_axis(x.index + pd.Timedelta(days=lag_days))
IDX = pd.bdate_range('1953-01-01', '2026-12-31')
ff = lambda s: s.reindex(IDX.union(s.index)).ffill().reindex(IDX)
d10, d3m, g10, tb3 = ff(load('DGS10')), ff(load('DGS3MO')), ff(load('GS10', True)), ff(load('TB3MS', True))
spread = (g10 - tb3).where(d3m.isna(), d10 - d3m)
inv24 = (spread < 0).astype(float).rolling(21*24, min_periods=1).max().astype(bool)
baa, baa10y = ff(load('BAA', True)), ff(load('BAA10Y'))
cs = (baa - g10).where(baa10y.isna(), baa10y)
credit = (cs - cs.rolling(252, min_periods=60).min()) >= 1
un = ff(load('UNRATE', True, 7)); m3 = un.rolling(63, min_periods=40).mean()
sahm = (m3 - m3.rolling(252, min_periods=120).min()) >= .5
MACRO = (inv24 | credit | sahm)
MACRO_STR = {d.strftime('%Y-%m-%d'): bool(v) for d, v in MACRO.items()}
def on(day):
    """day: 'YYYY-MM-DD'（用前一交易日收盘时已知的状态，由调用方传 prior）"""
    return MACRO_STR.get(day, False)
if __name__ == '__main__':
    s = MACRO.loc['2017-01-01':'2026-11-30']
    chg = s[s != s.shift()]
    print('2017 以来警报切换：', [(d.date().isoformat(), bool(v)) for d, v in chg.items()])
    print('2018-01 至 2026-10 亮着的比例', round(float(MACRO.loc['2018-01-01':'2026-10-30'].mean())*100), '%')
    print('分项占比', {k: round(float(v.loc['2018-01-01':'2026-10-30'].mean())*100) for k, v in dict(倒挂24月=inv24, 信用=credit, 萨姆=sahm).items()})
