"""R02 成交质量（只读）：读取 Robinhood 上由 agent 下的已成交股票订单，对比回测假设价格。
每笔成交比较：
  - 成交那一分钟的典型价 (高+低+收)/3：衡量吃到的点差和冲击（一边成本）；
  - 当天 09:30 第一根分钟线开盘价：旧回测"开盘成交"假设；
  - 当天 10:00 分钟线开盘价：R04 的 10:00 假设。
符号约定：正数 = 对账户不利（买得更贵或卖得更便宜），单位 bp。
只开放 get_accounts、get_equity_orders、get_equity_historicals 三个读取工具。账号只保留后四位。
用法：/usr/bin/python3 -B r02_fills.py [--since 2026-10-01]   结果写入本目录 fills.json 与 summary.json"""
import argparse, json, re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from pathlib import Path
from statistics import mean, median
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ET = ZoneInfo('America/New_York')
CORE = {'VOO', 'SMH'}
ROSTER = HERE.parents[1]/'Agent Operations'/'quant-anchor-cutover-live-20261124'/'candidate'/'frozen-2026-roster.json'
QUANT = {m['symbol'] for m in json.loads(ROSTER.read_text())['selected']} if ROSTER.exists() else set()

def book_of(sym):
    # 量化 = 冻结 2026 名单里的个股；VOO/SMH = 核心；其余（如旧 ETF 策略的 QQQ/TQQQ）单列 OTHER
    return 'CORE' if sym in CORE else 'QUANT' if sym in QUANT else 'OTHER'
ALLOWED = ('get_accounts', 'get_equity_orders', 'get_equity_historicals')

def ts(s):
    s = s.strip().replace('Z', '+00:00')
    m = re.match(r'^(.*?T\d{2}:\d{2}:\d{2})(?:\.(\d+))?([+-]\d{2}:?\d{2})?$', s)
    if not m: raise ValueError('bad_timestamp')
    head, frac, tz = m.groups()
    s = head + ('.' + (frac + '000000')[:6] if frac else '') + (tz or '+00:00')
    return datetime.fromisoformat(s).astimezone(ET)

def data(x): return x.get('data', x) if isinstance(x, dict) else {}

def account(mcp):
    accts = [a for a in data(mcp.call('get_accounts', {})).get('accounts') or [] if a.get('agentic_allowed') is True and a.get('state', 'active') == 'active']
    if len(accts) != 1: raise SystemExit(f'可由 agent 交易的账户不是唯一的：{len(accts)}')
    return accts[0]['account_number']

def orders(mcp, acct, since):
    rows, cursor, seen = [], None, set()
    for _ in range(200):
        args = dict(account_number=acct, state='filled', created_at_gte=since)
        if cursor: args['cursor'] = cursor
        page = data(mcp.call('get_equity_orders', args))
        rows += page.get('orders') or []
        cursor = page.get('next')
        if not cursor: return rows
        if cursor in seen: raise SystemExit('订单分页循环')
        seen.add(cursor)
    raise SystemExit('订单分页过多')

def minute_bars(mcp, day, symbols):
    start = datetime.fromisoformat(day + 'T09:29:00').replace(tzinfo=ET).astimezone(timezone.utc)
    end = datetime.fromisoformat(day + 'T16:01:00').replace(tzinfo=ET).astimezone(timezone.utc)
    out = defaultdict(dict)
    res = data(mcp.call('get_equity_historicals', dict(symbols=sorted(symbols), start_time=start.isoformat().replace('+00:00', 'Z'),
                                                         end_time=end.isoformat().replace('+00:00', 'Z'), interval='minute', bounds='regular',
                                                         adjustment_type='none')))
    for r in res.get('results') or []:
        for b in r.get('bars') or []:
            if b.get('interpolated'): continue
            out[r['symbol']][ts(b['begins_at']).strftime('%H:%M')] = {k: float(b[k]) for k in ('open_price', 'high_price', 'low_price', 'close_price')}
    return out

def analyse(mcp, since):
    acct = account(mcp)
    raw = [o for o in orders(mcp, acct, since) if (o.get('placed_agent') == 'agentic' or o.get('agent_initiated')) and o.get('executions')]
    by_day = defaultdict(set)
    for o in raw:
        for e in o['executions']: by_day[ts(e['timestamp']).date().isoformat()].add(o['symbol'])
    bars = {d: minute_bars(mcp, d, s) for d, s in by_day.items()}
    fills = []
    for o in raw:
        sign = 1 if o['side'] == 'buy' else -1
        for e in o['executions']:
            t = ts(e['timestamp']); d = t.date().isoformat(); b = bars.get(d, {}).get(o['symbol'], {})
            px, qty = float(e['price']), float(e['quantity'])
            m = b.get(t.strftime('%H:%M'))
            rel = lambda ref: round(sign*(px/ref - 1)*1e4, 2) if ref else None
            fills.append(dict(day=d, time=t.strftime('%H:%M:%S'), symbol=o['symbol'], book=book_of(o['symbol']),
                              side=o['side'], order_type=o.get('type'), qty=qty, price=px, notional=round(px*qty, 2),
                              fees=float(e.get('fees') or 0),
                              in_minute_range=(m['low_price'] - 1e-9 <= px <= m['high_price'] + 1e-9) if m else None,
                              bp_vs_minute_typical=rel((m['high_price'] + m['low_price'] + m['close_price'])/3) if m else None,
                              bp_vs_open_0930=rel(b.get('09:30', {}).get('open_price')),
                              bp_vs_1000_open=rel(b.get('10:00', {}).get('open_price'))))
    return acct, fills

def summarize(fills):
    out = {}
    for book in ('CORE', 'QUANT', 'OTHER', 'ALL'):
        f = [x for x in fills if book == 'ALL' or x['book'] == book]
        if not f: out[book] = dict(n=0); continue
        s = dict(n=len(f), notional=round(sum(x['notional'] for x in f), 2), fees=round(sum(x['fees'] for x in f), 4))
        for k in ('bp_vs_minute_typical', 'bp_vs_open_0930', 'bp_vs_1000_open'):
            v = [x[k] for x in f if x[k] is not None]
            s[k] = dict(n=len(v), mean=round(mean(v), 2), median=round(median(v), 2)) if v else dict(n=0)
        s['fee_bp'] = round(s['fees']/s['notional']*1e4, 2) if s['notional'] else None
        s['outside_minute_range'] = sum(1 for x in f if x['in_minute_range'] is False)
        out[book] = s
    out['note'] = ('一边成本≈|bp_vs_minute_typical|+fee_bp；回测成本档 10bp/50bp 为单边。分钟典型价不是买卖中间价，只是代理；'
                   '要精确的点差需配合实盘日志中的决策时买一卖一。')
    return out

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('--since', default='2026-10-01'); a = ap.parse_args()
    from rh_readonly import ReadOnlyMCP
    acct, fills = analyse(ReadOnlyMCP(ALLOWED), a.since)
    summ = summarize(fills)
    meta = dict(account='••' + acct[-4:], since=a.since, generated_at=datetime.now(ET).isoformat())
    (HERE/'fills.json').write_text(json.dumps(dict(meta=meta, fills=fills), indent=1, ensure_ascii=False))
    (HERE/'summary.json').write_text(json.dumps(dict(meta=meta, **summ), indent=1, ensure_ascii=False))
    print(json.dumps(dict(meta=meta, **{k: v for k, v in summ.items() if k != 'note'}), indent=1, ensure_ascii=False))
