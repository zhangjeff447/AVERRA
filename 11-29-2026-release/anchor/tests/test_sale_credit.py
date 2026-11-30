from decimal import Decimal as D
from datetime import datetime
import json
import sqlite3

import pytest

from ledger_rollforward import debit_sale_credit, rollforward
from sale_credit import sale_credit_proof


def test_sale_credit_consumes_actual_partial_fills_without_double_counting():
    sale = dict(fill_id='sold', session='2026-11-23', book='QUANT', net=D('100'), remaining=D('100'))
    proof = dict(regime='STRONG_BULL', session='2026-11-23', sale_ids=['sold'], broker_credit='25')
    used = {}
    debit_sale_credit([sale], D('10'), '2026-11-23', used, proof)
    debit_sale_credit([sale], D('15'), '2026-11-23', used, proof)
    assert sale['remaining'] == D('75') and used['sold'] == D('25')
    with pytest.raises(ValueError, match='exceeds_verified_limit'):
        debit_sale_credit([sale], D('.01'), '2026-11-23', used, proof)
    with pytest.raises(ValueError, match='unverified_sale_credit_sources'):
        debit_sale_credit([sale], D('1'), '2026-11-23', {}, dict(proof, sale_ids=['unknown']))


def test_broker_cash_and_sale_cap_both_apply():
    day = '2026-11-23'
    sales = [dict(fill_id='s1', book='QUANT', session=day, status='FILLED_UNSETTLED',
                  net_cents=10000, remaining_cents=8000, spent_cents=2000)]
    books = dict(same_day_quant_sales=sales)
    broker = dict(funds={'cash':'125.25', 'unleveraged':'49.25', 'safe_settled_cash':'45', 'unsettled':'80'})
    assert sale_credit_proof(books, broker, 'STRONG_BULL', day)['broker_credit'] == '4'
    broker['funds']['unleveraged'] = '125.25'
    assert sale_credit_proof(books, broker, 'STRONG_BULL', day)['broker_credit'] == '5'
    assert sale_credit_proof(books, broker, 'RISK_ON', day) is None


def test_t0_cash_is_consumed_once_and_only_the_remainder_settles():
    opening = dict(account_hash='fixture',opening_snapshot=dict(asof='2026-11-23T09:30:00-05:00',books={
        'CORE':{'cash_cents':25,'positions':{}},'QUANT':{'cash_cents':10000,'positions':{}},
    }))
    proof = dict(regime='STRONG_BULL', session='2026-11-23', sale_ids=['sell-fill'], broker_credit='30')
    with sqlite3.connect(':memory:') as db:
        db.executescript('''CREATE TABLE native_intents(ref TEXT);
            CREATE TABLE etf_intents(id TEXT,symbol TEXT,side TEXT,plan TEXT);
            CREATE TABLE etf_fills(id TEXT,intent_id TEXT,quantity TEXT,gross TEXT,fees TEXT,executed_at TEXT);''')
        for step, side, symbol, amount, plan in (
            ('initial','BUY','CRWD','100',{}), ('sell','SELL','CRWD','120',{}),
            ('next','BUY','MRK','30',{'t0_authorization':proof}),
        ):
            db.execute('INSERT INTO native_intents VALUES(?)',(step,))
            db.execute('INSERT INTO etf_intents VALUES(?,?,?,?)',(step,symbol,side,json.dumps(dict(book='QUANT',**plan))))
            minute = {'initial':'31','sell':'32','next':'33'}[step]
            db.execute('INSERT INTO etf_fills VALUES(?,?,?,?,?,?)',
                       (step+'-fill',step,'1',amount,'0',f'2026-11-23T09:{minute}:00-05:00'))
        today = rollforward(db,opening,datetime.fromisoformat('2026-11-23T10:05:00-05:00'))
        tomorrow = rollforward(db,opening,datetime.fromisoformat('2026-11-24T10:05:00-05:00'))
    assert today['cash_cents'] == {'CORE':25,'QUANT':0}
    assert today['same_day_quant_sales'][0]['spent_cents'] == 3000
    assert today['unsettled_sale_cash_cents'] == 9000
    assert tomorrow['cash_cents'] == {'CORE':25,'QUANT':9000}
    assert tomorrow['unsettled_sale_cash_cents'] == 0
