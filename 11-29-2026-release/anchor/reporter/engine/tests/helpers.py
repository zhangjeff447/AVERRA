import copy,json
from datetime import datetime,timedelta,timezone
from pathlib import Path
from common import read
from etf.calendar import exchange,previous_session
ROOT=Path(__file__).resolve().parents[1]
P=read(ROOT/'protocol.json')
DAY='2026-10-20';SEAL='2026-10-20T14:05:01+00:00';NOW='2026-10-20T14:05:04+00:00'

def market(day=DAY):
    prev=previous_session(day);ds=[x.strftime('%Y-%m-%d') for x in exchange().sessions_in_range('2025-01-02',prev)][-320:]
    bars={s:[dict(date=d,open=100+i*.1,high=101+i*.1,low=99+i*.1,close=100+i*.1,dividend=0.,split=0.) for i,d in enumerate(ds)] for s in ('SMH','QQQ','TQQQ')}
    xs=[r['close'] for r in bars['QQQ']]
    return dict(completed_session=prev,bars=bars,current_signal=dict(date=prev,sma50=str(sum(xs[-50:])/50),sma200=str(sum(xs[-200:])/200)),session_actions={s:dict(dividend=0.,split=0.) for s in bars})

def b_input(day=DAY):return dict(date=day,cutoff=SEAL,platform='Open-Dev-Society/OpenStock',valuations={'SMH':{},'QQQ':{}},macro={},holdings={},semiconductor={})

def raw_quote():
    p=dict(provider='alpaca',feed='iex',currency='USD',requests={},quotes={'quotes':{}},trades={'trades':{}})
    for kind in ('quotes','trades'):
        p['requests'][kind]=dict(url='https://data.alpaca.markets/v2/stocks/'+kind+'/latest?symbols=SMH%2CQQQ%2CTQQQ&feed=iex&currency=USD',request_started_at='2026-10-20T14:05:02+00:00',received_at='2026-10-20T14:05:04+00:00')
        for s in ('SMH','QQQ','TQQQ'):
            p[kind][kind][s]=dict(t='2026-10-20T14:05:03+00:00',**(dict(bp=131.7,ap=131.9,bs=10,**{'as':10}) if kind=='quotes' else dict(p=131.8,s=10)))
    return p

def qualified():
    from quotes import validate
    return validate(raw_quote(),sealed_at=SEAL,now=NOW,protocol=P,raw_root=ROOT,require_evidence=False)

def pair(day=DAY,slot='10:05'):
    from intraday_analysis import inputs
    from etf.dual.agent_a import analyze as a_analyze
    from etf.dual.agent_b import analyze as b_analyze
    from etf.dual.decision import fuse
    m=market(day);a,b=inputs(m,b_input(day),day);av=a_analyze(a);bv=b_analyze(b)
    return dict(slot_key=day+':'+slot,sealed_at=SEAL,decision=fuse(av,bv),a=av,b=bv,current_signal=m['current_signal'])
