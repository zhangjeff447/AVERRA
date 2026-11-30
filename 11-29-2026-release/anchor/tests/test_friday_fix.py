import sys,sqlite3
from pathlib import Path
from datetime import datetime,date
from unittest.mock import patch
W=Path(__file__).resolve().parent;P=W.parents[1]
sys.path[:0]=[str(W/'candidate'),str(P/'work/quant-anchor-live-20261124'),str(P/'production/etf-return-first/agent')]
import core_schedule as c

def test_friday_without_monday_and_restart():
 db=sqlite3.connect(':memory:')
 books={'cash_cents':{'CORE':10025},'core_dividend_cents':0}
 now=datetime.fromisoformat('2026-11-27T11:00:00-05:00')
 with patch.object(c,'settled_order_cap',return_value=10000),patch.object(c,'allocate',side_effect=lambda amount,*a,**kw:{'VOO':amount*8//10,'SMH':amount-amount*8//10}):
  one=c.core_batches(db,books,{},now,{'VOO':'0.8','SMH':'0.2'})
  assert one=={'WEEKLY':{'VOO':4000,'SMH':1000}}
  assert c.core_batches(db,books,{},now,{'VOO':'0.8','SMH':'0.2'})==one
  assert db.execute('select count(*) from anchor_core_weeks').fetchone()[0]==1
  assert db.execute('select count(*) from anchor_core_batches').fetchone()[0]==1

def test_monday_friday_and_holidays():
 assert c.weekly_sessions(date(2026,12,25))==(date(2026,12,21),date(2026,12,24))
 assert c.core_window_open(datetime.fromisoformat('2026-11-27T11:00:00-05:00'))
 assert not c.core_window_open(datetime.fromisoformat('2026-11-27T11:01:00-05:00'))
