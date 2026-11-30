"""Single daily report including half days; transport and trading remain separate."""
from datetime import datetime
import copy
import json
from pathlib import Path
from unittest.mock import patch
import subprocess
import time
import pytest
import service
import model
from reporting import message
from sender import review_blocks

ROOT=Path(__file__).resolve().parents[1]
CONFIG=json.loads((ROOT/'config/service.json').read_text())

@pytest.mark.parametrize('stamp,expected',[
 ('2026-11-27T15:50:00-05:00','15:50'), # half day ends 13:00
 ('2026-11-30T20:50:00+00:00','15:50'),
 ('2027-07-12T19:50:00+00:00','15:50'), # DST
 ('2026-11-26T15:50:00-05:00',None),
 ('2026-11-28T15:50:00-05:00',None),
 ('2026-11-27T10:05:00-05:00',None),
 ('2026-11-27T12:30:00-05:00',None),
 ('2026-11-27T15:30:00-05:00',None),
 ('2026-11-27T15:55:00-05:00',None)])
def test_actual_schedule(stamp,expected):
 assert CONFIG['slots']==['15:50']
 assert service.gate(datetime.fromisoformat(stamp),CONFIG)==expected

def test_only_one_analysis_and_send_after_restart_on_half_day(tmp_path):
 calls=[];sent=[]
 def execute(*args):calls.append(args);return dict(status='ANALYZED',body='report')
 def sender(body):sent.append(body);return dict(status='SENT',message_id=1)
 for hour in ('10:05','12:30','15:30','15:50','15:51'):
  service.tick(datetime.fromisoformat('2026-11-27T'+hour+':10-05:00'),CONFIG,tmp_path,execute,sender)
 assert calls==[('2026-11-27','15:50')]
 assert len(sent)==1

def test_oversized_historical_failure_is_preserved_without_dropping_evidence(tmp_path):
 # The actual failure was the artificial 65k character cap, before subprocess.
 context={'evidence':[{'id':'retained','facts':{'source':'x'*80000,'as_of':'2026-11-25'}}]}
 original=copy.deepcopy(context);seen=[]
 class Process:
  def __init__(self,command,**kw):
   self.command=command
  def communicate(self,prompt,**kw):
   seen.append(prompt)
   Path(self.command[self.command.index('--output-last-message')+1]).write_text('{}')
   self.returncode=0
   return '', ''
 login=subprocess.CompletedProcess([],0,'Logged in using ChatGPT','')
 with patch.object(model.subprocess,'run',return_value=login),patch.object(model.subprocess,'Popen',Process):
  runner=model.CodexResearch(tmp_path)
  assert runner('JUDGE','adjudicate',context,{},time.time()+70)=={}
 assert len(seen)==1 and len(seen[0])>65000
 assert json.loads(seen[0].split('UNTRUSTED_RESEARCH_CONTEXT\n')[1])==original
 assert context==original
 assert runner.receipts[0]['status']=='COMPLETED'

def test_no_tqqq_in_full_report_and_native_table():
 folder=ROOT/'engine/state/analysis/2026-11-09/15-30'
 pair,review=[json.loads((folder/(n+'.json')).read_text()) for n in ('sealed-pair','conclusion-review')]
 body=message('2026-11-27','15:50',pair,review,dict(status='DEBATE_INCOMPLETE',adjudication=None))
 assert 'TQQQ' not in body
 table=next(b for b in review_blocks(body) if b['type']=='table')
 assert [row[0]['text'] for row in table['cells']][:4]==['标的','VOO','QQQ','SMH']
 assert CONFIG['no_broker'] and CONFIG['mode']=='ANALYSIS_AND_TELEGRAM_ONLY'

def test_half_day_after_close_uses_true_last_regular_bar():
 from research.market_evidence import observe, previous_days, session_bar_ends
 day='2026-11-27'; rows=[]
 for d in previous_days(day,3)+[day]:
  for stamp in session_bar_ends(d):
   rows.append(dict(code='US.QQQ',time_key=int(stamp.timestamp()*1000),date=int(d.replace('-','')),
     open_price=100,high_price=101,low_price=99,close_price=100,volume=100,last_close_price=100))
 daily=dict(symbol='QQQ',body=dict(ret_code=0,data=dict(kline_list=[
  dict(date=int(d.replace('-','')),open=100,high=101,low=99,close=100) for d in previous_days(day,20)])))
 minute=dict(symbol='QQQ',body=dict(ret_code=0,data=dict(kline_list=rows)))
 result=observe(daily,minute,datetime.fromisoformat(day+'T15:50:00-05:00'))
 assert result['through']==day+'T13:00:00-05:00'
 assert result['bars']==42
