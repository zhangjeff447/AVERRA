"""Historical TQQQ holding-period risk, separate from prospective strategy proof."""
from datetime import datetime
from math import isfinite
from statistics import median
from pathlib import Path

from valuation_refresh import atomic_json

from etf.calendar import ET

HORIZONS=(1,5,10,20)
PROSPECTIVE_START='2026-11-09'
MIN_PROSPECTIVE_SESSIONS=252


def profile(yahoo, through, sessions):
    chart=yahoo['chart']['result'][0]
    if chart['meta']['symbol']!='TQQQ':
        raise ValueError('tqqq_identity')
    adjusted=chart['indicators']['adjclose'][0]['adjclose']
    dated=[(datetime.fromtimestamp(t,ET).date().isoformat(),float(adjusted[i]))
           for i,t in enumerate(chart['timestamp']) if datetime.fromtimestamp(t,ET).date().isoformat()<=through]
    dated=dated[-sessions:]
    if not dated or dated[-1][0]!=through or len(dated)!=sessions or any(
            not isfinite(price) or price<=0 for _,price in dated):
        raise ValueError('tqqq_history_incomplete')
    prices=[p for _,p in dated]
    statistics={}
    for days in HORIZONS:
        returns=[];drawdowns=[]
        for start in range(len(prices)-days):
            path=prices[start:start+days+1]
            returns.append(path[-1]/path[0]-1)
            peak=path[0]
            drawdown=0
            for price in path:
                peak=max(peak,price)
                drawdown=min(drawdown,price/peak-1)
            drawdowns.append(drawdown)
        if not returns:
            continue
        ordered=sorted(returns)
        statistics[str(days)]=dict(overlapping_windows=len(returns),median_return_pct=round(100*median(returns),3),
            fifth_percentile_return_pct=round(100*ordered[int(.05*(len(ordered)-1))],3),
            worst_path_drawdown_pct=round(100*min(drawdowns),3))
    return dict(status='HISTORICAL_DESCRIPTIVE_ONLY',first_session=dated[0][0],last_session=through,
        horizons=statistics,prospective_protocol=dict(start=PROSPECTIVE_START,min_sessions=MIN_PROSPECTIVE_SESSIONS,
            execution='Future strategy comparison must use actual next-session open, costs, tax lots and risk-matched benchmark.',
            prospective_gate_verified=False))


def record_close(root, through, received_at, yahoo_hash, moomoo_hash, close_usd):
    """One immutable, dual-source observed close per prospective exchange session."""
    if through<PROSPECTIVE_START or received_at.astimezone(ET).date().isoformat()<=through:
        return 0
    folder=Path(root)/'state/moomoo/tqqq-prospective'
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=folder/(through+'.json')
    if not path.exists():
        atomic_json(path,dict(session=through,available_at=received_at.isoformat(),close_usd=close_usd,
            yahoo_raw_sha256=yahoo_hash,moomoo_raw_sha256=moomoo_hash))
    return sum(1 for p in folder.glob('????-??-??.json') if PROSPECTIVE_START<=p.stem<=through)
