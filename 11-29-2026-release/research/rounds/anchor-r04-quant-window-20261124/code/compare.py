"""Recompute both sleeves under matched external deposits and funding rules."""
import csv
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import sys

import exchange_calendars
import pandas as pd

from allocation import MODES, allocation
from funding import funding_schedule, funded_amount, TIMINGS
from returns import performance

ROOT=Path(__file__).resolve().parent
WORK=ROOT.parent
PROD=WORK.parent/'production/etf-return-first/agent'
sys.path.insert(0,str(PROD))
from strategy_b.signals import signals
from strategy_b.planner import Frame, Snapshot, core_envelope, down
from strategy_b.policy import load_policy

core_source=WORK/'etf-strategy-b-v2-20261112/data'
effective=json.loads((PROD/'etf/policy.json').read_text())
policy_file=PROD/'strategy_b/policy.json'
assert sha256(policy_file.read_bytes()).hexdigest()==effective['strategy_b_policy_sha256']
policy=load_policy(policy_file)
close=pd.read_csv(core_source/'QQQ.csv',index_col='Date')['Close']
trend=signals(close,policy['market'])
cal=exchange_calendars.get_calendar('XNYS')
assets={}
for symbol in ('VOO','SMH'):
    df=pd.read_csv(core_source/f'{symbol}.csv',index_col='Date')
    assets[symbol]=pd.DataFrame({'open':df.Open*df['Adj Close']/df.Close,
                                  'close':df['Adj Close']}).to_dict('index')
ref=json.loads((WORK/'quant-t0-selective/COMPARISON.json').read_text())['results']['选择性T+0']
current=json.loads((WORK/'quant-anchor-hybrid-20261121/delay-skip-missing-skip/RESULT.json').read_text())['cases']
curves={}
results=[]
buffer=D(policy['execution']['cash_buffer'])
minimum=D(effective['broker_minimum'])


def build(case,mode,cost,timing):
    days=[r['day'] for r in case['curve']]
    installments=funding_schedule(days,timing)
    funding,month_state=allocation(days,installments,cal,trend,mode,timing)
    assert len(month_state)==106 and len(installments)==424
    quotes={d:{s:D(str(a[d]['open'])) for s,a in assets.items()} for d in days}
    quantities=dict.fromkeys(assets,0.)
    cash=D(0)
    rows=[]
    quant_deposits=0.
    in_transit=0.
    for r in case['curve']:
        day=r['day']
        deposit=funded_amount(day,installments.get(day),timing)
        assert abs(r['deposit']-funding.get(day,0.)-r['demand_added'])<1e-8 and r['sweep']>=0
        assert 0<=r['deposit']<=deposit
        quant_deposits+=r['deposit']
        cash+=D(str(deposit-r['deposit']))+D(str(in_transit))
        previous=cal.previous_session(day).date().isoformat()
        state=trend[previous].state
        marks=quotes[day]
        if cash>=buffer+minimum:
            now=cal.session_open(day)
            frame=Frame(0,day,previous,now,now,marks)
            holdings={s:D(str(q)) for s,q in quantities.items()}
            equity=cash+sum(holdings[s]*marks[s] for s in assets)
            snapshot=Snapshot(frame,equity,cash,down(cash-buffer),D(0),holdings,D(0),D(0))
            budgets=core_envelope(snapshot,policy['states'][state]['new_core_cash'],policy['core_floor'],policy)
            for s,amount in budgets.items():
                if amount>=minimum:
                    fill_price=marks[s]*(1+D(cost)/10000)
                    quantities[s]+=float(amount/fill_price)
                    cash-=amount
        assert cash>=0 and r['cash']>=-1e-8
        etf=float(cash)+sum(quantities[s]*assets[s][day]['close'] for s in assets)
        in_transit=r['sweep']
        rows.append(dict(day=day,deposit=deposit,nav=etf+r['nav']+in_transit,
                         cash=float(cash)+r['cash']+in_transit,transfer=in_transit,
                         etf=etf,quant=r['nav'],quant_deposit=r['deposit'],state=state,
                         allocation_state=month_state[day[:7]],demand_added=r['demand_added']))
    return rows,quant_deposits,month_state


def period_twr(rows,start,end):
    unit=1.
    prev=0.
    for row in rows:
        if start<=row['day']<=end:
            unit*=row['nav']/(prev+row['deposit'])
        prev=row['nav']
    return unit-1


for timing in TIMINGS:
    for mode in ('fixed25','bull_transfer100','bull50_transfer100'):
        source=ROOT/timing/mode/'RESULT.json'
        replay=json.loads(source.read_text())
        assert replay['status']=='COMPLETE'
        for cost,case in replay['cases'].items():
            rows,quant_deposits,month_state=build(case,mode,cost,timing)
            if mode=='fixed25' and timing=='standard':
                assert all(a['day']==b['day'] and abs(a['nav']-b['nav'])<1e-8
                           for a,b in zip(case['curve'],current[cost]['curve'],strict=True))
                assert all(a['day']==b['day'] and abs(a['etf']-b['etf'])<1e-8
                           for a,b in zip(rows,ref[cost]['curve'],strict=True))
            m=performance(rows)
            assert m['invested']==42400
            result=dict(timing=timing,mode=mode,cost_bps=int(cost),quant_in=quant_deposits,
                        core_in=m['invested']-quant_deposits,**m,
                        transferred=sum(r['transfer'] for r in rows),
                        transfer_count=sum(r['transfer']>0 for r in rows),
                        bear_2022=period_twr(rows,'2022-01-01','2022-12-31'),
                        from_2021=period_twr(rows,'2021-01-01','2026-10-30'),
                        from_2024=period_twr(rows,'2024-01-01','2026-10-30'))
            results.append(result)
            curves[f'{timing}-{mode}-{cost}']=rows

base={(r['timing'],r['cost_bps']):r for r in results if r['mode']=='fixed25'}
for row in results:
    control=base[(row['timing'],row['cost_bps'])]
    for field in ('final','max_drawdown','bear_2022','from_2021','from_2024'):
        row['delta_'+field]=row[field]-control[field]
    row['passes']=row['delta_final']>0 and row['delta_max_drawdown']<.03

with (ROOT/'comparison.csv').open('w',newline='') as stream:
    writer=csv.DictWriter(stream,fieldnames=list(results[0]))
    writer.writeheader()
    writer.writerows(results)
(ROOT/'curves.json').write_text(json.dumps(curves,separators=(',',':'))+'\n')
print(pd.DataFrame(results)[['timing','mode','cost_bps','final','delta_final','max_drawdown',
                             'delta_max_drawdown','delta_bear_2022','delta_from_2024','passes']].round(5).to_string(index=False))
