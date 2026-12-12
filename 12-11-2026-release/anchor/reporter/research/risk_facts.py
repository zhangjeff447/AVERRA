"""Realized-volatility facts for the fixed drawdown-risk rule (SMH, VOO). Plain price facts: no model, no opinion.

A separate after-close job (~/averra-market-odds, installed 2026-12-06 when KiT was retired) computes
them from completed daily closes and seals one file per session under state/risk/<session>.json:
realized 20-session volatility, its median over the past year, and the distance from the 1-year high.
This module only reads that seal, checks that it belongs to the session the report is about and was
sealed before the data cutoff, and validates the numbers. Missing or invalid seals yield no facts,
never an error.
"""
from datetime import datetime
from math import isfinite
from pathlib import Path

from ledger import read_seal

SCHEMA = 'REALIZED_RISK_V1'
FUNDS = ('SMH', 'VOO')


def _num(value, low, high):
    if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
        raise ValueError('risk_value_out_of_range')
    return float(value)


def facts(root, pair):
    """-> ({fund: facts}, status)."""
    session = pair['a']['date']
    path = Path(root) / 'state/risk' / f'{session}.json'
    if not path.is_file():
        return {}, 'RISK_FACTS_ABSENT'
    try:
        payload = read_seal(path)['payload']
        if payload.get('schema') != SCHEMA or payload.get('as_of') != session:
            return {}, 'RISK_FACTS_WRONG_SESSION'
        sealed = datetime.fromisoformat(payload['sealed_at'])
        if sealed.tzinfo is None or sealed > datetime.fromisoformat(pair['data_cutoff']):
            return {}, 'RISK_FACTS_AFTER_CUTOFF'
        out = {}
        for fund in FUNDS:
            row = payload['funds'][fund]
            out[fund] = dict(realized_vol_20d=_num(row['realized_vol_20d'], 0, 5),
                             realized_vol_20d_median_1y=_num(row['realized_vol_20d_median_1y'], 0.01, 5),
                             drawdown_from_1y_high=_num(row['drawdown_from_1y_high'], -1, 0),
                             sessions=int(row['sessions']), as_of=session)
        return out, 'READY'
    except (OSError, ValueError, TypeError, KeyError):
        return {}, 'RISK_FACTS_INVALID'
