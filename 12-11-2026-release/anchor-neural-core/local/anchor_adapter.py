"""Read-only view of Anchor's live records for the local Neural Core page.

Opens files read-only (SQLite with mode=ro). Never imports the trading code, never talks to a broker,
never writes. Each section fails on its own: a broken file shows as missing, not as a crash.
"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import os
import json
from pathlib import Path
import sqlite3
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / 'state/quant-anchor-live'
CODE = ROOT / 'work/quant-anchor-live-20261124'
DEBATE = ROOT / 'production/etf-duo-reporter/state/debate'
TAIL_BYTES = 3_000_000
CORE_SYMBOLS = ('QQQ', 'VOO', 'SMH')
def monthly_core_budgets():
    budgets = {}
    for regime in ("DEFENSIVE", "RECOVERY", "RISK_ON", "STRONG_BULL"):
        try:
            value = Decimal(os.environ.get(f"ANCHOR_CORE_MONTHLY_{regime}", "NaN"))
            if value.is_finite() and value >= 0 and value == value.quantize(Decimal("0.01")):
                budgets[regime] = int(value * 100)
        except InvalidOperation:
            continue
    return budgets


CORE_BUDGET_CENTS = monthly_core_budgets()
RULES = dict(core_first={regime: cents / 100 for regime, cents in CORE_BUDGET_CENTS.items()},
             sweep=dict(states=['RISK_ON', 'STRONG_BULL'], share=0.25, cap=100, reserve=300),
             core_symbols=list(CORE_SYMBOLS))


def _json(path):
    return json.loads(Path(path).read_text())


def _payload(path):
    data = _json(path)
    return data['payload'] if isinstance(data, dict) and 'payload' in data else data


def _utc(value):
    return datetime.fromisoformat(str(value).replace('Z', '+00:00')).astimezone(timezone.utc).isoformat()


def _tail_lines(path, limit=TAIL_BYTES):
    with open(path, 'rb') as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - limit))
        data = f.read()
    lines = data.splitlines()
    if size > limit:
        lines = lines[1:]  # first line may be cut
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


class AnchorReader:
    def __init__(self, root=ROOT, ttl=2.0, clock=time.time):
        self.root = Path(root)
        self.live = self.root / 'state/quant-anchor-live'
        self.code = self.root / 'work/quant-anchor-live-20261124'
        self.debate = self.root / 'production/etf-duo-reporter/state/debate'
        self.ttl, self.clock = ttl, clock
        self._lock = threading.Lock()
        self._cached, self._at = None, 0.0

    def snapshot(self):
        with self._lock:
            if self._cached is None or self.clock() - self._at >= self.ttl:
                self._cached, self._at = self._build(), self.clock()
            return self._cached

    # ----------------------------------------------------------------- sections
    def _build(self):
        errors = []
        out = dict(schema=1, generated_at=datetime.now(timezone.utc).isoformat(), errors=errors)
        for name in ('frame', 'release', 'roster', 'cycles', 'risk', 'debate', 'health', 'capital'):
            try:
                out.update(getattr(self, '_' + name)(out))
            except Exception as error:  # one broken source must not hide the others
                errors.append(f'{name}:{type(error).__name__}')
        return out

    def _frame(self, out):
        frame = _json(self.live / 'session-frame.json')['frame']
        basket = [b['symbol'] for b in frame.get('basket', [])]
        closes = {s: [[d, v] for d, v in sorted(frame.get('daily_close', {}).get(s, {}).items())][-260:] for s in basket}
        market = {s: {k: v for k, v in m.items() if k in ('previous_close', 'ma200', 'official_open')}
                  for s, m in frame.get('market', {}).items()}
        regimes = dict(list(sorted(frame.get('regimes_by_close', {}).items()))[-120:])
        return dict(asof=frame.get('fetched_at'), session=frame.get('session'), known_through=frame.get('known_through'),
                    regime=frame.get('regime'), prior_state=frame.get('prior_state'), stress=frame.get('stress'),
                    volatility=frame.get('volatility'), recovery_streak=frame.get('recovery_streak'),
                    paused=frame.get('paused'), regimes_by_close=regimes, basket=basket,
                    targets=frame.get('targets') or {}, market=market, closes=closes)

    def _release(self, out):
        return dict(release=(self.live / 'enabled').read_text().strip()[:8])

    def _roster(self, out):
        year = str(out.get('session') or '')[:4]
        files = sorted(self.code.glob('frozen-*-roster.json'))
        chosen = next((f for f in files if f.name == f'frozen-{year}-roster.json'), files[-1] if files else None)
        if chosen is None:
            return dict(roster=[])
        selected = _json(chosen)['selected']
        return dict(roster=[x['symbol'] if isinstance(x, dict) else x for x in selected], roster_year=chosen.name[7:11])

    def _cycles(self, out):
        rows = _tail_lines(self.live / 'cycles.jsonl')
        days = sorted({(r.get('checked_at') or '')[:10] for r in rows if r.get('checked_at')})[-5:]
        counts = Counter(((r.get('checked_at') or '')[:10], r.get('status')) for r in rows
                         if (r.get('checked_at') or '')[:10] in days)
        last = rows[-1] if rows else {}
        decision = last.get('decision') if isinstance(last.get('decision'), dict) else {}
        return dict(cycles=[[d, s, n] for (d, s), n in sorted(counts.items())],
                    last_cycle=dict(status=last.get('status'), checked_at=last.get('checked_at'), tick=last.get('tick'),
                                    orders=decision.get('orders'), mode=last.get('mode'),
                                    broker_writes_enabled=last.get('broker_writes_enabled')))

    def _risk(self, out):
        uri = f"file:{self.live / 'risk.sqlite'}?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=1) as con:
            row = con.execute('SELECT session, state FROM risk_checkpoints ORDER BY session DESC LIMIT 1').fetchone()
        if not row:
            return {}
        state = json.loads(row[1])
        return dict(quant_nav_cents=state.get('nav_cents'), risk_session=row[0], risk_paused=state.get('paused'),
                    risk_stage=state.get('stage'), cycle_peak=state.get('cycle_peak'))

    def _debate(self, out):
        runs = []
        for folder in sorted(p for p in self.debate.glob('*/*') if p.is_dir())[-8:]:
            try:
                p = _payload(folder / 'result.json')
                runs.append([folder.parent.name, folder.name, p.get('status'), p.get('error_code')])
            except Exception:
                runs.append([folder.parent.name, folder.name, 'NO_RESULT', None])
        return dict(debate=runs)

    def _health(self, out):
        h = _json(self.live / 'manual-notification-health.json')
        return dict(health=dict(checked_at=h.get('checked_at'), sources=h.get('sources')))

    def _capital(self, out):
        """分账：入金/期权盈利/分红/转账进哪个账本，核心与量化各买了什么。只读 journal.sqlite，金额单位为美分。"""
        events, bought = [], {'CORE': defaultdict(int), 'QUANT': defaultdict(int)}
        uri = f"file:{self.live / 'journal.sqlite'}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}

            def add(at, **e):
                try:
                    events.append(dict(at=_utc(at), **e))
                except (TypeError, ValueError):
                    pass
            if 'anchor_owner_cash_allocations' in tables:
                for key, at, book, amount in con.execute('SELECT id, at, book, amount_cents FROM anchor_owner_cash_allocations'):
                    if book in bought and int(amount) > 0:
                        add(at, kind='OPTION_PROFIT' if 'OPTION' in str(key).upper() else 'OWNER_CASH', book=book, cents=int(amount))
            if 'anchor_cash_receipts' in tables:
                deposits = []
                for (raw,) in con.execute('SELECT event FROM anchor_cash_receipts'):
                    e = json.loads(raw)
                    cents = round(float(e.get('net_amount', 0)) * 100)
                    if e.get('status') != 'completed' or cents <= 0:
                        continue
                    if e.get('kind') == 'DIVIDEND':
                        add(e.get('received_at'), kind='DIVIDEND', book='CORE' if e.get('symbol') in CORE_SYMBOLS else 'QUANT',
                            symbol=e.get('symbol'), cents=cents)
                    elif e.get('kind') == 'DEPOSIT':
                        deposits.append((e.get('received_at'), cents))
                self._split_deposits(deposits, out, add)
            if 'anchor_sweeps' in tables:
                for amount, reserved in con.execute('SELECT amount_cents, reserved_at FROM anchor_sweeps'):
                    if int(amount) > 0:
                        add(reserved, kind='SWEEP', book='CORE', source='QUANT', cents=int(amount))
            if {'etf_fills', 'etf_intents'} <= tables:
                rows = con.execute('SELECT f.executed_at, f.gross, i.symbol, i.side, i.plan FROM etf_fills f JOIN etf_intents i ON i.id = f.intent_id')
                for at, gross, symbol, side, plan in rows:
                    book = json.loads(plan).get('book')
                    cents = round(float(gross) * 100)
                    if book not in bought or side not in ('BUY', 'SELL') or cents <= 0:
                        continue
                    if side == 'BUY':
                        bought[book][symbol] += cents
                    add(at, kind=side, book=book, symbol=symbol, cents=cents)
            if 'anchor_manual_adjustments' in tables:                  # 手动记账的买入（持仓增加、现金减少），如 11-27 QQQ $2.50
                for at, pos, cash in con.execute('SELECT recorded_at, positions_json, cash_json FROM anchor_manual_adjustments'):
                    pos, cash = json.loads(pos or '{}'), json.loads(cash or '{}')
                    for book, held in pos.items():
                        spent = -int(cash.get(book, 0))
                        if book in bought and spent > 0 and len(held) == 1:
                            symbol = next(iter(held)); bought[book][symbol] += spent
                            add(at, kind='BUY', book=book, symbol=symbol, cents=spent)
            weeks = [[d, int(b)] for d, b in con.execute('SELECT first_day, budget FROM anchor_core_weeks ORDER BY first_day')] \
                if 'anchor_core_weeks' in tables else []
        self._account_history(bought, add)
        events.sort(key=lambda e: e['at'])
        return dict(capital=dict(events=events[-40:], bought={k: dict(v) for k, v in bought.items()}, core_weeks=weeks[-6:], rules=RULES))

    def _account_history(self, bought, add):
        """账户从开户到 Anchor 接管前的买入（用户：累计要从这个账户一开头算起）。
        1) opening.sqlite 里开账时手动对账的成交（11-25 VOO/SMH）；
        2) 可选文件 local/data/account-buys-before-anchor.json（由 Codex 用 Robinhood 只读接口导出，观察器自己不连券商）。"""
        seen = set()
        try:
            with closing(sqlite3.connect(f"file:{self.live / 'opening.sqlite'}?mode=ro", uri=True, timeout=1)) as con:
                for (raw,) in con.execute('SELECT evidence FROM opening'):
                    rec = json.loads(raw).get('manual_reconciliation') or {}
                    book = rec.get('allocation')
                    for f in rec.get('equity_fills') or []:
                        cents = round(float(f['price']) * float(f['quantity']) * 100 + float(f.get('fees') or 0) * 100)
                        if book in bought and cents > 0 and f['id'] not in seen:
                            seen.add(f['id']); bought[book][f['symbol']] += cents
                            add(f['timestamp'], kind='BUY', book=book, symbol=f['symbol'], cents=cents)
        except (sqlite3.Error, ValueError, KeyError, TypeError):
            pass
        hp = self.root / 'etf-neural-core/local/data/account-buys-before-anchor.json'
        hist = _json(hp) if hp.exists() else None
        for f in (hist or {}).get('buys') or []:
            try:
                book, cents = f['book'], int(f['cents'])
            except (KeyError, TypeError, ValueError):
                continue
            if book in bought and cents > 0 and f.get('id') and f['id'] not in seen:
                seen.add(f.get('id')); bought[book][f['symbol']] += cents
                add(f['at'], kind='BUY', book=book, symbol=f['symbol'], cents=cents)

    @staticmethod
    def _split_deposits(deposits, out, add):
        """入金按月累计：本月先补满核心门槛（按该月第一笔入金前一收盘的状态），超出部分进量化。仅供显示。"""
        regimes = out.get('regimes_by_close') or {}
        paid, limit = defaultdict(int), {}
        for at, cents in sorted(deposits, key=lambda x: _utc(x[0])):
            day = _utc(at)[:10]
            month = day[:7]
            if month not in limit:
                prior = [r for d, r in sorted(regimes.items()) if d < day]
                state = prior[-1] if prior else out.get('regime')
                limit[month] = CORE_BUDGET_CENTS.get(state)
            if limit[month] is None:
                add(at, kind='DEPOSIT', book='UNALLOCATED', cents=cents)
                continue
            before = paid[month]
            paid[month] += cents
            quant = max(0, paid[month] - limit[month]) - max(0, before - limit[month])
            add(at, kind='DEPOSIT', book='SPLIT', core_cents=cents - quant, quant_cents=quant, cents=cents)
