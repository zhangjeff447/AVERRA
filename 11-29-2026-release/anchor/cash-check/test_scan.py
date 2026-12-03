from datetime import datetime
from decimal import Decimal
import scan
from scan import slot

def et(t):
    return datetime.fromisoformat(t+'-05:00')

def test_three_slots():
    assert [slot(et('2026-12-03T'+s)) for s in ('09:30:05','12:00:00','14:04:59')]==['OPEN','MIDDAY','1400']
    assert all(slot(et('2026-12-03T'+s)) is None for s in ('09:29:59','09:35:00','13:59:59','14:05:00'))

def test_exchange_calendar():
    assert slot(et('2026-12-05T12:00:00')) is None
    assert slot(et('2026-12-25T09:30:00')) is None
    assert slot(et('2026-11-27T12:00:00'))=='MIDDAY'
    assert slot(et('2026-11-27T14:00:00')) is None


def test_change_rereads_orders(monkeypatch):
    for previous, expected_reads in [('250.00', 1), ('249.00', 2)]:
        reads = []

        def snapshot():
            reads.append(len(reads))
            return {'funds': {'unleveraged': '250.00'}}

        monkeypatch.setattr(scan, 'previous_buying_power', lambda: Decimal(previous))
        monkeypatch.setattr(scan, 'snapshot', snapshot)
        monkeypatch.setattr(scan, 'summarize', lambda snap: {})
        row = scan.check_funds()
        assert len(reads) == expected_reads
        assert row['buying_power_changed'] == (expected_reads == 2)


def test_reported_deposit_requires_one_completed_match():
    pending = {'session': '2025-12-03', 'amount_cents': 17250}
    event = dict(id='dep-1', kind='DEPOSIT', source='broker', status='completed',
                 net_amount='172.50', received_at='2025-12-03T16:00:00Z')
    assert scan.deposit_check(pending, [dict(event, status='pending')])['status'] == 'AWAITING_BROKER_RECORD'
    assert scan.deposit_check(pending, [dict(event, kind='OPTION_PROCEEDS')])['status'] == 'AWAITING_BROKER_RECORD'
    assert scan.deposit_check(pending, [event, event.copy()])['status'] == 'MATCHED_COMPLETED_DEPOSIT'
    assert scan.deposit_check(pending, [event, dict(event, id='dep-2')])['status'] == 'AMBIGUOUS_COMPLETED_DEPOSIT'
