"""Agent C: independent, sealed Polymarket analysis for the ETF debate."""

from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
import sqlite3

from etf.calendar import ET
from report_calendar import scheduled
from ledger import read_seal, seal
from research.polymarket_budget import reserve
from research.polymarket import recent_taker_trades
from research.polymarket_evidence import collect as collect_announcements
from research.polymarket_themes import collect as collect_themes


def trade_support(trades,condition,cutoff):
    """Three-hour sample of taker shares supporting either contract outcome."""
    yes = total = 0.0
    count = 0
    until = int(cutoff.timestamp())
    for fill in trades:
        if fill.get('condition_id')!=condition:
            continue
        stamp,side,outcome = fill.get('timestamp'),fill.get('side'),fill.get('outcome')
        if not (type(stamp) is int and until-10_800<stamp<=until and side in ('BUY','SELL')
                and outcome in ('Yes','No')):
            continue
        size = fill.get('size')
        if type(size) not in (int,float) or not isfinite(size) or size<=0:
            continue
        if (side=='BUY') == (outcome=='Yes'):
            yes += size
        total += size
        count += 1
    return dict(fills=count,shares=round(total,2),
                yes_share=round(yes/total,4) if count>=5 and total>=100 else None)


def joint_view(price,support):
    if support is None:
        return '成交待核实'
    if price>=.55 and support>=.60:
        return '同向偏是'
    if price<=.45 and support<=.40:
        return '同向偏否'
    if (price>=.55 and support<=.40) or (price<=.45 and support>=.60):
        return '价格与成交分歧'
    return '方向未确认'


def execute(root,day,slot,*,deadline,clock=lambda:datetime.now(timezone.utc)):
    now=clock()
    if now.astimezone(ET).date().isoformat()!=day or scheduled(now)!=slot:
        return []
    path=Path(root)/'state/polymarket/agent-c'/day/(slot.replace(':','-')+'.json')
    if path.exists():
        return read_seal(path)['payload']['evidence']
    evidence=[]
    failures=[]
    # Timing evidence: how much of the window each step had left (seconds).
    timing=dict(started_at=now.isoformat(),remaining_at_start=round(deadline-now.timestamp(),1))
    # Scheduled releases (FOMC, Nvidia) are the most decision-relevant and cheap
    # (a few order books), so they run with a lower floor than open-ended themes.
    for name,minimum,collector in (
        ('scheduled_announcements',75,collect_announcements),('three_themes',145,collect_themes)
    ):
        timing[name+'_remaining']=round(deadline-clock().timestamp(),1)
        if deadline-clock().timestamp()<minimum:
            failures.append(name+':WINDOW_BUDGET')
            continue
        try:
            evidence.extend(collector(root,day,slot))
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            failures.append(name+':SOURCE_UNAVAILABLE')
    selected=[r for r in evidence if r.get('condition_id') and
              ('yes_price' in r['facts'] or r['facts']['status']=='QUALITY_UNVERIFIED')]
    if selected:
        trades=[]
        checked=False
        try:
            if deadline-clock().timestamp()>=60 and reserve(root,day,slot):
                conditions=sorted({r['condition_id'] for r in selected})
                trades=recent_taker_trades(conditions)['data']
                checked=isinstance(trades,list)
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
            failures.append('taker_trades:SOURCE_UNAVAILABLE')
        if not isinstance(trades,list):
            trades=[]
        available=clock().isoformat()
        for row in selected:
            facts=row['facts']
            cutoff=datetime.fromisoformat(facts.get('observed_at') or facts['checked_at'])
            support=trade_support(trades,row['condition_id'],cutoff)
            facts['trade_support']=support
            facts['trade_sample_checked']=checked
            if 'yes_price' in facts:
                facts['joint_view']=joint_view(facts['yes_price'],support['yes_share'])
            row['available_at']=available
    evidence=[dict(row,role='C',id=row['id'].replace(':B:',':C:',1)) for row in evidence]
    timing['remaining_at_seal']=round(deadline-clock().timestamp(),1)
    seal(path,dict(role='C',day=day,slot=slot,sealed_at=clock().isoformat(),failures=failures,timing=timing,evidence=evidence))
    return evidence
