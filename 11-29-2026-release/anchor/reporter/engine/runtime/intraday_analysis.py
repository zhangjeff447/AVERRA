"""Completed prior-session bars only; slot-private analysts, engine after both seals."""
from pathlib import Path
from datetime import datetime
from common import digest,utcnow

def inputs(market,b,observation_day):
    from etf.calendar import previous_session
    from etf.dual.agent_a import causal_prices
    reference=previous_session(observation_day)
    if market['completed_session']!=reference:raise ValueError('a_prior_session_required')
    a=dict(date=reference,provider='yahoo',bars={})
    for s,rows in market['bars'].items():
        if any(r['date']>reference for r in rows) or rows[-1]['date']!=reference:raise ValueError('partial_or_future_daily_bar')
        values=causal_prices([r['close'] for r in rows],[r.get('dividend',0.) for r in rows])
        a['bars'][s]=[dict(date=r['date'],close=v,raw_close=r['close']) for r,v in zip(rows,values)][-260:]
    import copy
    b=copy.deepcopy(b);b['date']=reference
    return a,b

def seal_pair(a,b,state,slot_key,*,observed_cutoff,current_signal,previous=None):
    from feeds import analyze_role
    from etf.dual.store import locked
    from etf.dual.decision import fuse,POLICY_HASH
    if datetime.fromisoformat(b['cutoff'])>datetime.fromisoformat(observed_cutoff):raise ValueError('b_after_observation_cutoff')
    root=Path(state);parts=slot_key.split(':');folder=parts[0]+'-'+''.join(parts[1:]);own=root/'analysts'/folder
    av=analyze_role('A',a,own);bv=analyze_role('B',b,own)
    # Verify immutable completion receipts, not just worker stdout.
    import sqlite3,json
    completed={}
    for role,value in [('A',av),('B',bv)]:
        with sqlite3.connect(own/role/'completion-receipts.sqlite') as db:
            row=db.execute('SELECT payload,output_hash FROM results WHERE key=?',(a['date'],)).fetchone()
        c=json.loads(row[0])
        if digest(c)!=row[1] or c['output_hash']!=digest(value):raise ValueError('analyst_completion_corrupt')
        completed[role]=c
    decision=locked(root/'engine/decisions.sqlite',slot_key,dict(a=av,b=bv,previous=previous,policy_hash=POLICY_HASH),lambda:fuse(av,bv,previous=previous))
    signal=dict(current_signal)
    if signal['date']!=a['date']:raise ValueError('current_model_signal_session')
    # Current pure strategy uses adjusted previous-day SMA, separately retained
    # from A's causal index to reproduce the original signal convention.
    if '_current_signal' in b:raise ValueError('unexpected_current_signal')
    result=dict(slot_key=slot_key,observation_session=slot_key[:10],signal_reference_session=a['date'],data_cutoff=observed_cutoff,
                a=av,b=bv,decision=decision,current_signal=signal,completion_receipts=completed)
    seal=locked(root/'engine/seals.sqlite',slot_key,result,lambda:dict(sealed_at=utcnow(),a_hash=digest(av),b_hash=digest(bv),decision_hash=digest(decision)))
    if any(datetime.fromisoformat(c['verified_locked_at'])>datetime.fromisoformat(seal['sealed_at']) for c in completed.values()):raise ValueError('engine_seal_before_analysts')
    result.update(seal);return result
