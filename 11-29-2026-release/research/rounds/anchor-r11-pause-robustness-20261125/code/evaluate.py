"""R04 比较：同资金、同入金，冻结开盘口径 vs 10:00 发单。输出期末价值、最大回撤、成交次数、跳过与缺数据。"""
import json, sys
from pathlib import Path
from statistics import mean, median
HERE=Path(__file__).resolve().parent

def dd_unit(curve):
    """按入金调整的单位净值回撤（与冻结风险口径一致：剔除外部入金和划出）。"""
    unit=peak=1.; prev=0.; worst=0.
    for r in curve:
        base=prev+r['deposit']
        if base>0: unit*=(r['nav']+r['sweep'])/base
        prev=r['nav']; peak=max(peak,unit); worst=max(worst,1-unit/peak)
    return worst

def summary(path):
    res=json.loads(Path(path).read_text()); out={}
    for c,v in res['cases'].items():
        f=v['fills']
        out[c]=dict(final_nav=round(v['curve'][-1]['nav'],2), contributions=round(sum(r['deposit'] for r in v['curve']),2),
                    sweeps=round(sum(r['sweep'] for r in v['curve']),2), max_dd_unit=round(dd_unit(v['curve']),4),
                    buys=sum(x['side']=='BUY' for x in f), sells=sum(x['side']=='SELL' for x in f),
                    pauses=sum(e['event']=='PAUSE' for e in v['risk_events']), execution_counts=v['execution_counts'],
                    exec_missing=len(v.get('exec_missing',[])))
    return out

def drift(prices_path, base_path):
    """逐笔诊断：冻结口径各笔成交在 10:00 的价格偏离（买入正值=更贵，卖出正值=卖得更好）。"""
    px=json.loads(Path(prices_path).read_text()); res=json.loads(Path(base_path).read_text())
    out={}
    for c,v in res['cases'].items():
        b=[];s=[]
        for x in v['fills']:
            row=px.get(x['day'],{}).get(x['figi'])
            if not row: continue
            bp=(row['o1000']/row['o0930']-1)*1e4
            (b if x['side']=='BUY' else s).append(bp)
        out[c]=dict(buy_n=len(b),buy_mean_bp=round(mean(b),2) if b else None,buy_median_bp=round(median(b),2) if b else None,
                    sell_n=len(s),sell_mean_bp=round(mean(s),2) if s else None)
    return out

if __name__=='__main__':
    base,alt,prices=sys.argv[1:4]
    r=dict(baseline=summary(base),window_1000=summary(alt),per_fill_drift=drift(prices,base))
    px=json.loads(Path(prices).read_text()); alt_res=json.loads(Path(alt).read_text())
    r['fill_price_coverage']={c:dict(fills=len(v['fills']),measured=sum(1 for x in v['fills'] if px.get(x['day'],{}).get(x['figi'])))
                              for c,v in alt_res['cases'].items()}
    for c in r['baseline']:
        r.setdefault('delta',{})[c]=dict(final_nav=round(r['window_1000'][c]['final_nav']-r['baseline'][c]['final_nav'],2),
                                        max_dd_unit=round(r['window_1000'][c]['max_dd_unit']-r['baseline'][c]['max_dd_unit'],4))
    print(json.dumps(r,indent=1,ensure_ascii=False))
