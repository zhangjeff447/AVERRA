"""本月已因跌破 200 日线卖出的股票，当月不再买回（与回测/复刻一致；用户 2026-11-28 确认）。"""
import json
import sqlite3

from anchor_cycle import cycle, month_ma200_exits
from paper_forward import ET
from quant_plan import quant_plan
from test_native_order import BrokerFixture, NOW
from test_quant_plan import scenario  # noqa: F401  (pytest fixture)


def below(frame):
    frame['market']['CRWD'].update(previous_close='190', official_open='191', ma200='200')


def test_not_held_below_ma200_without_ban_still_buys_like_backtest(scenario):
    frame, books, snapshot = scenario
    below(frame)
    result = quant_plan(frame, books, snapshot, NOW)
    assert [(d['order']['side'], d['order']['symbol']) for d in result['decisions']] == [('BUY', 'CRWD')]


def test_banned_symbol_is_not_bought_back(scenario):
    frame, books, snapshot = scenario
    below(frame)
    result = quant_plan(frame, books, snapshot, NOW, frozenset({'CRWD'}))
    assert result['decisions'] == []
    frame['market']['CRWD'].update(previous_close='250', official_open='249')   # 本月内重新站上 200 日线也不买
    assert quant_plan(frame, books, snapshot, NOW, frozenset({'CRWD'}))['decisions'] == []
    assert quant_plan(frame, books, snapshot, NOW, frozenset({'AMGN'}))['decisions'][0]['order']['symbol'] == 'CRWD'


def test_held_below_ma200_exit_is_tagged(scenario):
    frame, books, snapshot = scenario
    below(frame)
    books['positions']['QUANT'] = {'CRWD': '0.2'}
    books['quant_basis'] = {'CRWD': '240'}
    snapshot['positions']['CRWD'] = dict(quantity='0.2', sellable='0.2')
    exit_, = quant_plan(frame, books, snapshot, NOW)['decisions']
    assert exit_['order']['side'] == 'SELL'
    assert exit_['order']['id'] == f"{NOW.astimezone(ET).date().isoformat()}:CRWD:ma200-exit"
    assert exit_['eligible_buys'] == []


def test_ordinary_target_trim_keeps_plain_exit_id(scenario):
    frame, books, snapshot = scenario
    frame['targets']['CRWD'] = '.1'
    books['positions']['QUANT'] = {'CRWD': '0.2'}
    books['quant_basis'] = {'CRWD': '240'}
    snapshot['positions']['CRWD'] = dict(quantity='0.2', sellable='0.2')
    exit_, = quant_plan(frame, books, snapshot, NOW)['decisions']
    assert exit_['order']['id'].endswith(':CRWD:exit')


def ledger_with(rows):
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE native_intents (ref TEXT PRIMARY KEY, state TEXT NOT NULL, order_json TEXT NOT NULL, broker_id TEXT)')
    for i, (oid, state) in enumerate(rows):
        db.execute('INSERT INTO native_intents VALUES (?,?,?,NULL)', (f'r{i}', state, json.dumps(dict(id=oid))))
    return db


def test_month_ban_reads_only_this_months_submitted_ma200_exits():
    month = NOW.astimezone(ET).strftime('%Y-%m')
    db = ledger_with([
        (f'{month}-02:CRWD:ma200-exit', 'FILLED'),
        (f'{month}-03:AMGN:ma200-exit', 'EXECUTION_UNKNOWN'),
        (f'{month}-04:MRK:ma200-exit', 'REJECTED_BEFORE_SUBMIT'),
        (f'{month}-05:TXN:ma200-exit', 'REJECTED'),
        (f'{month}-06:ADI:exit', 'FILLED'),
        ('2020-01-02:NVDA:ma200-exit', 'FILLED'),
        (f'{month}-02:CORE:VOO', 'FILLED'),
    ])
    assert month_ma200_exits(db, NOW) == frozenset({'CRWD', 'AMGN'})
    assert month_ma200_exits(sqlite3.connect(':memory:'), NOW) == frozenset()


def test_cycle_applies_journal_ban(tmp_path, scenario):
    from strategy_b.policy import load_policy
    frame, books, snapshot = scenario
    below(frame)
    frame['targets']['CRWD'] = '.24'
    snapshot['funds']['cash'] = '86.63'
    opening = dict(account_hash=books['account_hash'], opening_snapshot=dict(asof=NOW.isoformat(), books={
        'CORE': {'cash_cents': 25, 'positions': {}}, 'QUANT': {'cash_cents': 8638, 'positions': {}},
    }))
    broker = BrokerFixture(); broker.snapshot = snapshot
    path = tmp_path / 'cycle.sqlite'
    policy = load_policy()
    assert cycle(path, broker, opening, frame, policy, now=lambda: NOW) == {'status': 'READ_ONLY_ORDER_CANDIDATES', 'orders': 1}
    month = NOW.astimezone(ET).strftime('%Y-%m')
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS native_intents (ref TEXT PRIMARY KEY, state TEXT NOT NULL, order_json TEXT NOT NULL, broker_id TEXT)')
        db.execute('INSERT INTO native_intents VALUES (?,?,?,NULL)', ('x', 'FILLED', json.dumps(dict(id=f'{month}-02:CRWD:ma200-exit'))))
    result = cycle(path, broker, opening, frame, policy, now=lambda: NOW)
    assert result['orders'] == 0 and result['status'] in ('NO_ELIGIBLE_ORDERS', 'CORE_CASH_BELOW_MINIMUM', 'OUTSIDE_CORE_WINDOW')
