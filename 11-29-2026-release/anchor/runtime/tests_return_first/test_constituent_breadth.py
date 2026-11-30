from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from etf.calendar import ET
from etf.constituent_breadth import RULE, load_day, reduce_buys


def record(tmp_path, *, stamp='2026-11-09T08:40:00-05:00', reference='2026-11-06'):
    row = dict(report='2026-06-30',accepted='2026-08-28T16:00:00-04:00',coverage=10,
               weight=60,daily_down=31,weekly_down=32)
    payload = dict(rule=RULE,decision_day='2026-11-09',reference=reference,prepared_at=stamp,
                   funds=dict(SMH=row,QQQ=dict(row,weekly_down=30)))
    digest = sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    p = tmp_path/'2026-11-09.json'
    p.write_text(json.dumps(dict(payload=payload,sha256=digest)))
    return p


def test_verified_signal_and_strict_majority(tmp_path):
    record(tmp_path)
    now = datetime(2026,11,9,10,5,tzinfo=ET)
    breadth = load_day(tmp_path,now,'2026-11-06')
    assert breadth['status']=='READY'
    assert breadth['funds']['SMH']['halve'] and not breadth['funds']['QQQ']['halve']


def test_stale_late_and_corrupt_fail_back(tmp_path):
    now = datetime(2026,11,9,10,5,tzinfo=ET)
    assert load_day(tmp_path,now,'2026-11-06')['status']=='UNAVAILABLE'
    record(tmp_path,reference='2026-11-05')
    assert load_day(tmp_path,now,'2026-11-06')['status']=='UNAVAILABLE'
    record(tmp_path,stamp='2026-11-09T10:04:59-05:00')
    assert load_day(tmp_path,now,'2026-11-06')['status']=='UNAVAILABLE'
    path = record(tmp_path)
    path.write_text(path.read_text().replace('31','50',1))
    assert load_day(tmp_path,now,'2026-11-06')['status']=='UNAVAILABLE'


def test_only_selected_fund_ordinary_buys_are_scaled_and_rounded():
    def order(fund,side,reason):
        return dict(symbol=fund,side=side,reason=reason,amount='21.01',price='5')
    orders = [order('SMH','BUY','ATTACK_CORE'),order('QQQ','BUY','ATTACK_CORE'),
              order('SMH','BUY','FULL_TQQQ_PROCEEDS_TO_CORE'),order('TQQQ','BUY','ATTACK_TARGET30'),
              order('TQQQ','SELL','TREND_EXIT')]
    reduce_buys(orders,dict(funds=dict(SMH=dict(halve=True)),evidence_sha256='proof'))
    assert [o['amount'] for o in orders]==['10.50']+['21.01']*4
    assert Decimal(orders[0]['quantity'])==Decimal('2.10')
    assert orders[0]['constituent_breadth_adjustment']['original_amount']=='21.01'
