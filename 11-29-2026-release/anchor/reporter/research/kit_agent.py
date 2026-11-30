"""Agent D: KiT candlestick-model view for the ETF debate. Opinion only.

A separate after-close job runs the model and seals one file per completed
session under state/kit/<session>.json. This module only reads that seal, checks
that it belongs to the session the debate is about and was sealed before the
data cutoff, and turns it into two evidence records (SMH, VOO). Every record
carries the model's measured track record so A/B can weigh it; the record never
authorizes a trade.
"""
from datetime import datetime
from math import isfinite
from pathlib import Path

from ledger import digest, read_seal

KIND = 'model_forecast'
SCHEMA = 'KIT_AGENT_D_V1'
FUNDS = ('SMH', 'VOO')
SOURCE = 'https://github.com/Luciferbobo/KiT'


def _num(value, low, high):
    if type(value) not in (int, float) or not isfinite(value) or not low <= value <= high:
        raise ValueError('kit_value_out_of_range')
    return float(value)


def _view(row):
    return dict(median_20d=_num(row['median_20d'], -.9, 3), q05_20d=_num(row['q05_20d'], -.95, 3),
                q95_20d=_num(row['q95_20d'], -.9, 5), p_up_20d=_num(row['p_up_20d'], 0, 1),
                vol_20d=_num(row['vol_20d'], 0, 5))


LABELS = ('略偏涨', '略偏跌', '方向不明')


def _display(row):
    if row is None:
        return None
    if row['label'] not in LABELS or int(row['smoothed_n']) < 1:
        raise ValueError('kit_display_invalid')
    lo, hi = _num(row['range_lo'], -.99, 5), _num(row['range_hi'], -.99, 9)
    if lo > hi:
        raise ValueError('kit_display_invalid')
    return dict(label=row['label'], calibrated_up=_num(row['calibrated_up'], 0, 1),
                smoothed_median=_num(row['smoothed_median'], -.9, 3), smoothed_n=int(row['smoothed_n']),
                range_lo=lo, range_hi=hi)


def _scorecard(card):
    oos = card['oos_2026']
    live = card['live']
    out = dict(
        oos_2026=dict(anchors=int(oos['anchors']), smh_dir_hit=_num(oos['smh_dir_hit'], 0, 1),
                      smh_up_base_rate=_num(oos['smh_up_base_rate'], 0, 1),
                      smh_vs_voo_hit=_num(oos['smh_vs_voo_hit'], 0, 1),
                      smh_vs_voo_base_rate=_num(oos['smh_vs_voo_base_rate'], 0, 1),
                      band90_coverage=_num(oos['band90_coverage'], 0, 1),
                      vol_rank_edge=_num(oos['vol_rank_edge'], -1, 1),
                      worst_miss=str(oos['worst_miss'])[:120]),
        live=dict(matured=int(live['matured'])))
    if out['live']['matured']:
        out['live'].update(smh_dir_hit=_num(live['smh_dir_hit'], 0, 1),
                           smh_vs_voo_hit=_num(live['smh_vs_voo_hit'], 0, 1),
                           band90_coverage=_num(live['band90_coverage'], 0, 1))
    return out


RISK_HIGH, RISK_LOW = 1.25, 0.80          # KiT 20-session vol vs the fund's own 1-year median realized vol


def _risk(row, kit_vol):
    """Optional block (seals from 2026-11-16 on). Out-of-sample KiT vol was ~unbiased (pred/real 0.94)."""
    if row is None:
        return None
    base = _num(row['realized_vol_20d_median_1y'], 0.01, 5)
    ratio = kit_vol / base
    return dict(realized_vol_20d=_num(row['realized_vol_20d'], 0, 5), realized_vol_20d_median_1y=base,
                drawdown_from_1y_high=_num(row['drawdown_from_1y_high'], -1, 0), kit_vol_ratio=round(ratio, 3),
                view='ELEVATED' if ratio >= RISK_HIGH else 'LOW' if ratio <= RISK_LOW else 'NORMAL')


def _holdings(payload, fund):
    """Per-holding KiT rows for the fund (answers to A/B questions only; not in the opening evidence)."""
    weights = payload['funds'][fund].get('weights') or {}
    rows = []
    for sym, row in (payload.get('holdings') or {}).items():
        if weights and sym not in weights:
            continue
        v = _view(row)
        rows.append(dict(symbol=str(sym)[:8], weight_pct=round(float(weights[sym]), 2) if sym in weights else None,
                         median_20d=round(v['median_20d'], 4), q05_20d=round(v['q05_20d'], 4), vol_20d=round(v['vol_20d'], 4)))
    return sorted(rows, key=lambda r: -r['vol_20d'])[:10]


def evidence(root, pair):
    """-> (records, status). Missing or invalid seals yield no records, never an error."""
    session = pair['a']['date']
    path = Path(root) / 'state/kit' / f'{session}.json'
    if not path.is_file():
        return [], 'KIT_FORECAST_ABSENT'
    try:
        payload = read_seal(path)['payload']
        if payload.get('schema') != SCHEMA or payload.get('as_of') != session:
            return [], 'KIT_FORECAST_WRONG_SESSION'
        sealed = datetime.fromisoformat(payload['sealed_at'])
        if sealed.tzinfo is None or sealed > datetime.fromisoformat(pair['data_cutoff']):
            return [], 'KIT_FORECAST_AFTER_CUTOFF'
        card = _scorecard(payload['scorecard'])
        model = payload['model']
        origin = 'kit:' + str(model['ckpt_sha256'])[:16] + ':' + session
        records = []
        for fund in FUNDS:
            block = payload['funds'][fund]
            facts = dict(agent='D', model='KiT ' + str(model['ckpt']), train_end=str(model['train_end']),
                         horizon_sessions=int(payload['horizon_sessions']),
                         direct=_view(block['direct']),
                         top10_composite=dict(_view(block['composite']),
                                              coverage_pct=_num(block['coverage_pct'], 0, 100),
                                              holdings_up_share=_num(block['holdings_up_share'], 0, 1)),
                         scorecard=card, display=_display(block.get('display')),
                         use='OPINION_ONLY_NOT_PRICE_EVIDENCE_NOT_TRADING_AUTHORITY')
            risk = _risk(block.get('risk'), facts['direct']['vol_20d'])
            if risk:
                facts['risk'] = risk
            records.append(dict(id=f'model:D:kit:{fund}', role='D', kind=KIND, scope=[fund],
                                origin_id=origin, source_url=SOURCE, as_of=session,
                                available_at=sealed.isoformat(), raw_sha256=digest(payload), facts=facts,
                                detail=dict(holdings=_holdings(payload, fund))))
        return records, 'READY'
    except (OSError, ValueError, TypeError, KeyError):
        return [], 'KIT_FORECAST_INVALID'

