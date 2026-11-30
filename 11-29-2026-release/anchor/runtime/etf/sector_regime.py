"""Completed daily absolute and relative trends for semiconductor defense."""
import numpy as np
import pandas as pd


def history(closes):
    data=closes[['SMH','QQQ','VOO']]
    if (len(data)<205 or not data.index.is_monotonic_increasing or data.index.has_duplicates
            or not np.isfinite(data.to_numpy()).all() or (data<=0).any().any()):
        raise ValueError('sector_regime_history_invalid')
    slow=data.rolling(200).mean()
    fast=data[['QQQ','VOO']].rolling(50).mean()
    ratio=data['SMH']/data['VOO']
    relative=ratio/ratio.shift(63)-1
    below=data['SMH']<slow['SMH']
    enter=(below & relative.lt(0)).rolling(3).sum().eq(3)
    exit_=data['SMH'].ge(slow['SMH']).rolling(5).sum().eq(5)
    states=[]
    bear=False
    for enters,exits in zip(enter,exit_,strict=True):
        if enters:
            bear=True
        elif exits:
            bear=False
        states.append(bear)
    return pd.DataFrame(dict(
        smh_bear=states,smh_distance_pct=100*(data['SMH']/slow['SMH']-1),
        smh_relative_63_pct=100*relative,qqq_bear=fast['QQQ'].le(slow['QQQ']),
        voo_bear=fast['VOO'].le(slow['VOO'])),index=data.index)


def latest(closes):
    row=history(closes).iloc[-1]
    qqq,voo=bool(row['qqq_bear']),bool(row['voo_bear'])
    broad='BEAR_CONFIRMED' if qqq and voo else 'BULL_CONFIRMED' if not qqq and not voo else 'DIVERGENT'
    return dict(smh_bear=bool(row['smh_bear']),smh_distance_pct=round(float(row['smh_distance_pct']),4),
                smh_relative_63_pct=round(float(row['smh_relative_63_pct']),4),broad_view=broad)
