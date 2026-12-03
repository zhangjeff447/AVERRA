from datetime import datetime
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
