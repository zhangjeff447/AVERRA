"""R09 前瞻纸面记录（只读，不下单）。
规则（2026-11-24 冻结，见 anchor-intraday-momentum-full-20261124）：
  15:40 时标的最新价相对官方昨收涨跌 ≥0.5% → 反向（涨买 Put、跌买 Call），1DTE、Delta 约 0.20，15:58 平。
每个交易日都记录，没有信号也记，用来测每 bp 价值和点差。
  python3 r09_logger.py entry    # 15:40 运行
  python3 r09_logger.py exit     # 15:58 运行
  python3 r09_logger.py report   # 随时运行，汇总纸面结果
加 --force 可在非规定时点测试（结果写入 test- 前缀目录，不计入统计）。"""
import argparse, json, re, math, shutil, sys, time
from datetime import datetime, date, timedelta
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
LOGS = HERE/'logs'
MIRROR = Path('<EXTERNAL_DRIVE>/Averra Archives/Quant Research/anchor-r09-forward-20261125/logs')
ET = ZoneInfo('America/New_York')
UNDERLYINGS = ('QQQ', 'SPY', 'SMH')
OPTION_UNDERLYINGS = ('QQQ', 'SPY')          # SMH 只记标的，没有每日到期
THRESHOLD = D('0.005'); TARGET_DELTA = 0.20; BAND = 0.03
ALLOWED = ('get_equity_quotes', 'get_option_chains', 'get_option_instruments', 'get_option_quotes')

def now_et(): return datetime.now(ET)
def num(x):
    try: return D(str(x))
    except Exception: return None

def parse_ts(s):
    s = s.strip().replace('Z', '+00:00')
    m = re.match(r'^(.*?T\d{2}:\d{2}:\d{2})(?:\.(\d+))?([+-]\d{2}:?\d{2})?$', s)
    if not m: raise ValueError('bad_timestamp')
    head, frac, tz = m.groups()
    s = head + ('.' + (frac + '000000')[:6] if frac else '') + (tz or '+00:00')
    return datetime.fromisoformat(s).astimezone(ET)

def results(payload):
    data = payload.get('data', payload) if isinstance(payload, dict) else {}
    return data.get('results') or []

def sale_fee(proceeds):
    """Robinhood 每张卖出 $0.04 + SEC（按卖出额，向上取到分）+ FINRA TAF（每张 $0.00329，取到分）。"""
    if proceeds <= 0: return D(0)
    sec = (proceeds*D('0.0000206')).quantize(D('.01'), rounding=ROUND_CEILING)
    taf = D('0.00329').quantize(D('.01'), rounding=ROUND_HALF_UP)
    return D('0.04') + sec + taf

class Run:
    def __init__(self, mcp, force=False):
        self.mcp, self.force, self.t = mcp, force, now_et()
        self.day = self.t.date().isoformat()
        self.dir = LOGS/(('test-' if force else '') + self.day)

    def save(self, name, obj):
        self.dir.mkdir(parents=True, exist_ok=True)
        p = self.dir/name; tmp = p.with_suffix('.tmp')
        tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False, default=str)); tmp.replace(p)

    def equity(self):
        rows = {}
        for r in results(self.mcp.call('get_equity_quotes', {'symbols': list(UNDERLYINGS)})):
            q, c = r.get('quote') or {}, r.get('close') or {}
            sym = q.get('symbol') or c.get('symbol')
            last, ts = num(q.get('last_trade_price')), q.get('venue_last_trade_time')
            prev = num(c.get('price')) or num(q.get('previous_close'))
            rows[sym] = dict(last=str(last), last_time=ts, prev_close=str(prev),
                             prev_close_date=c.get('date') or q.get('previous_close_date'),
                             prev_source='official_close' if num(c.get('price')) else 'previous_close',
                             bid=q.get('bid_price'), ask=q.get('ask_price'), state=q.get('state'))
        return rows

    def fresh(self, ts, minutes):
        if self.force: return True
        try: t = parse_ts(ts)
        except Exception: return False
        return t.date() == self.t.date() and abs((self.t - t).total_seconds()) <= minutes*60

    def option_quotes(self, ids):
        out = {}
        for i in range(0, len(ids), 20):
            for r in results(self.mcp.call('get_option_quotes', {'instrument_ids': ids[i:i+20]})):
                q = r.get('quote') or {}
                if q.get('instrument_id'): out[q['instrument_id']] = q
        return out

    def chain_snapshot(self, sym, spot):
        chains = (self.mcp.call('get_option_chains', {'underlying_symbol': sym}).get('data') or {}).get('chains') or []
        chains = [c for c in chains if c.get('symbol') == sym and c.get('can_open_position') is not False]
        if len(chains) != 1: return dict(error=f'chain_not_unique:{len(chains)}')
        chain = chains[0]
        exps = sorted(d for d in (chain.get('expiration_dates') or []) if d > self.day)
        if not exps: return dict(error='no_future_expiration')
        exp = exps[0]
        insts, cursor = [], None
        for _ in range(30):
            args = {'chain_id': chain['id'], 'expiration_dates': exp, 'state': 'active'}
            if cursor: args['cursor'] = cursor
            page = self.mcp.call('get_option_instruments', args).get('data') or {}
            insts += page.get('instruments') or []
            cursor = page.get('next')
            if not cursor: break
        lo, hi = spot*D(1-BAND), spot*D(1+BAND)
        cand = [x for x in insts if x and x.get('tradability', 'tradable') == 'tradable'
                and ((x.get('type') == 'call' and spot < num(x['strike_price']) <= hi) or
                     (x.get('type') == 'put' and lo <= num(x['strike_price']) < spot))]
        quotes = self.option_quotes([x['id'] for x in cand])
        contracts = []
        for x in cand:
            q = quotes.get(x['id'], {})
            contracts.append(dict(id=x['id'], type=x['type'], strike=x['strike_price'], expiration=x.get('expiration_date'),
                                  sellout=x.get('sellout_datetime'), multiplier=x.get('trade_value_multiplier'),
                                  bid=q.get('bid_price'), ask=q.get('ask_price'), bid_size=q.get('bid_size'), ask_size=q.get('ask_size'),
                                  mark=q.get('mark_price'), delta=q.get('delta'), iv=q.get('implied_volatility'),
                                  volume=q.get('volume'), open_interest=q.get('open_interest'), updated_at=q.get('updated_at')))
        pick = {}
        for side in ('call', 'put'):
            ok = [c for c in contracts if c['type'] == side and num(c['bid']) and num(c['ask']) and num(c['bid']) > 0
                  and num(c['ask']) > 0 and c['delta'] is not None and (c['multiplier'] in (None, '100', '100.0000'))]
            if ok: pick[side] = min(ok, key=lambda c: (abs(abs(float(c['delta'])) - TARGET_DELTA), float(c['strike'])))['id']
        return dict(chain_id=chain['id'], expiration=exp, quoted=len(contracts), contracts=contracts, pick=pick)

    def entry(self):
        eq = self.equity()
        if not all(self.fresh(eq.get(s, {}).get('last_time') or '', 3) for s in OPTION_UNDERLYINGS):
            self.save('entry-skipped.json', dict(time=self.t.isoformat(), reason='stale_or_closed', equity=eq)); return 'SKIP_STALE'
        snap = dict(time=self.t.isoformat(), rule='15:40 |r|>=0.5% reverse, 1DTE ~0.20 delta, exit 15:58', equity=eq, signals={}, options={})
        for s in UNDERLYINGS:
            last, prev = num(eq[s]['last']), num(eq[s]['prev_close'])
            r = last/prev - 1
            snap['signals'][s] = dict(r=str(r), r_bp=float(r*10000), signal=abs(r) >= THRESHOLD,
                                      side=('put' if r > 0 else 'call') if abs(r) >= THRESHOLD else None)
        for s in OPTION_UNDERLYINGS:
            b, a = num(eq[s].get('bid')), num(eq[s].get('ask'))
            spot = (b + a)/2 if b and a and b > 0 and a > 0 else num(eq[s]['last'])   # 选行权价用当前买卖中间价
            snap['options_spot'] = dict(snap.get('options_spot', {}), **{s: str(spot)})
            try: snap['options'][s] = self.chain_snapshot(s, spot)
            except Exception as e: snap['options'][s] = dict(error=f'{type(e).__name__}: {str(e)[:300]}')
        self.save('entry.json', snap)
        return 'OK ' + ' '.join(f"{s}:{snap['signals'][s]['r_bp']:+.1f}bp{'*' if snap['signals'][s]['signal'] else ''}" for s in UNDERLYINGS)

    def exit(self):
        p = self.dir/'entry.json'
        if not p.exists(): return 'NO_ENTRY'
        snap = json.loads(p.read_text())
        eq = self.equity()
        if not all(self.fresh(eq.get(s, {}).get('last_time') or '', 3) for s in OPTION_UNDERLYINGS):
            self.save('exit-skipped.json', dict(time=self.t.isoformat(), reason='stale_or_closed', equity=eq)); return 'SKIP_STALE'
        ids = [c['id'] for o in snap['options'].values() for c in o.get('contracts', [])]
        q = self.option_quotes(ids) if ids else {}
        self.save('exit.json', dict(time=self.t.isoformat(), equity=eq,
                  quotes={i: {k: v.get(k) for k in ('bid_price','ask_price','bid_size','ask_size','mark_price','delta','updated_at')} for i, v in q.items()}))
        return f'OK {len(q)} quotes'

def paper(day_dir):
    """单日纸面结果：按卖一买、买一卖，扣 Robinhood 费用。"""
    e, x = json.loads((day_dir/'entry.json').read_text()), json.loads((day_dir/'exit.json').read_text())
    out = []
    for s, sig in e['signals'].items():
        und = float((num(x['equity'][s]['last'])/num(e['equity'][s]['last']) - 1)*10000)
        row = dict(day=day_dir.name, symbol=s, r_bp=sig['r_bp'], signal=sig['signal'], side=sig['side'],
                   reverse_move_bp=(-und if sig['r_bp'] > 0 else und))
        o = e['options'].get(s) or {}
        for side in ('call', 'put'):
            cid = (o.get('pick') or {}).get(side)
            c = next((c for c in o.get('contracts', []) if c['id'] == cid), None)
            xq = x['quotes'].get(cid or '', {})
            exit_bid = num(xq.get('bid_price'))
            if not c or exit_bid is None: continue
            buy = num(c['ask'])*100 + D('0.04'); sell = exit_bid*100
            net = sell - sale_fee(sell) - buy
            mid_chg = (num(xq.get('mark_price') or 0) - num(c['mark'] or 0))*100
            row[side] = dict(strike=c['strike'], delta=c['delta'], entry_ask=c['ask'], entry_bid=c['bid'], exit_bid=xq['bid_price'],
                             spread_usd=float((num(c['ask'])-num(c['bid']))*100), net_usd=float(net), mid_change_usd=float(mid_chg), underlying_bp=und)
        out.append(row)
    return out

def report():
    rows = []
    for d in sorted(p for p in LOGS.glob('20??-??-??') if (p/'entry.json').exists() and (p/'exit.json').exists()):
        rows += paper(d)
    sig = [r for r in rows if r['signal'] and r.get(r['side'] or '')]
    def summ(rs):
        if not rs: return dict(n=0)
        net = [r[r['side']]['net_usd'] for r in rs]; mv = [r['reverse_move_bp'] for r in rs]
        return dict(n=len(rs), underlying_hit=round(sum(m > 0 for m in mv)/len(rs), 3), underlying_mean_bp=round(sum(mv)/len(mv), 2),
                    option_wins=sum(n > 0 for n in net), option_mean_net_usd=round(sum(net)/len(net), 2), option_total_usd=round(sum(net), 2))
    # 每 bp 价值：所有日子所选合约的中间价变化 / 标的变动（Call 正向、Put 反向）
    pairs = [(r[s]['underlying_bp']*(1 if s == 'call' else -1), r[s]['mid_change_usd']) for r in rows for s in ('call','put') if r.get(s)]
    slope = None
    if len(pairs) >= 5:
        mx = sum(a for a, _ in pairs)/len(pairs); my = sum(b for _, b in pairs)/len(pairs)
        den = sum((a-mx)**2 for a, _ in pairs)
        if den: slope = round(sum((a-mx)*(b-my) for a, b in pairs)/den, 3)
    spreads = [r[s]['spread_usd'] for r in rows for s in ('call','put') if r.get(s)]
    rep = dict(days=len({r['day'] for r in rows}), signals_by_symbol={s: summ([r for r in sig if r['symbol'] == s]) for s in OPTION_UNDERLYINGS},
               usd_per_bp_mid=slope, median_spread_usd=sorted(spreads)[len(spreads)//2] if spreads else None,
               gate='QQQ 累计 ≥40 次信号后：标的反向命中 ≥55% 且期权扣费平均净值 >0，才考虑用 $300 实盘', rows=rows)
    LOGS.mkdir(exist_ok=True); (LOGS/'report.json').write_text(json.dumps(rep, indent=1, ensure_ascii=False))
    return rep

def mirror():
    try:
        if MIRROR.parent.exists():
            MIRROR.mkdir(exist_ok=True)
            for p in LOGS.rglob('*'):
                if p.is_file() and not p.name.endswith('.tmp'):
                    t = MIRROR/p.relative_to(LOGS); t.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(p, t)
    except Exception as e:
        print('外置盘同步失败（不影响本地记录）:', type(e).__name__)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument('mode', choices=('entry', 'exit', 'report')); ap.add_argument('--force', action='store_true')
    a = ap.parse_args()
    LOGS.mkdir(exist_ok=True)
    if a.mode == 'report':
        rep = report(); mirror()
        print(json.dumps({k: v for k, v in rep.items() if k != 'rows'}, indent=1, ensure_ascii=False)); return
    t = now_et()
    window = {'entry': (15*60+39, 15*60+45), 'exit': (15*60+57, 15*60+59)}[a.mode]
    if not a.force and (t.weekday() >= 5 or not window[0] <= t.hour*60+t.minute <= window[1]):
        print('不在记录时段，跳过'); return
    from rh_readonly import ReadOnlyMCP
    status, err = None, None
    for attempt in range(4):              # 令牌临近过期时等实盘服务刷新，最多约 3 分钟
        try:
            run = Run(ReadOnlyMCP(ALLOWED), force=a.force)
            status = getattr(run, a.mode)(); break
        except SystemExit as e:
            err = str(e)
            if 'TOKEN_NEAR_EXPIRY' not in err: break
            time.sleep(45)
        except Exception as e:
            err = f'{type(e).__name__}: {str(e)[:300]}'; break
    with open(LOGS/'runs.jsonl', 'a') as f:
        f.write(json.dumps(dict(time=t.isoformat(), mode=a.mode, force=a.force, status=status, error=err), ensure_ascii=False) + '\n')
    mirror()
    print(status or ('失败: ' + str(err)))

if __name__ == '__main__':
    main()
