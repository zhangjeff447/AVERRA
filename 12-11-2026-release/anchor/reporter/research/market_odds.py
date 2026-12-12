"""After-close market odds (R66) for the daily report. Read-only, no model and no network here.

The separate job in ~/averra-market-odds (installed 2026-12-06, when KiT was retired) waits until the
day's VIX and VXN closes exist, computes the R66 drop odds for SPY and QQQ, and seals
state/odds/<session>.json. The day's final report is held until that seal exists (service.release_held)
and then goes out with these lines as one message. This module only checks the seal and returns its
lines; a missing or invalid seal yields None, never an error.
"""
from pathlib import Path
from math import isfinite
from datetime import datetime

from ledger import read_seal

SCHEMA = 'MARKET_ODDS_V2'
TABLE_TITLE = '市场概率'
PREFIXES = ('市场概率', 'VIX 对照｜', '涨跌方向｜', '概率依据｜')


def lines(root, day):
    """-> (summary lines, detail lines) for the session `day`, or None."""
    path = Path(root) / 'state/odds' / f'{day}.json'
    if not path.is_file():
        return None
    try:
        payload = read_seal(path)['payload']
        if payload.get('schema') != SCHEMA or payload.get('as_of') != day:
            return None
        top, extra = list(payload['summary_lines']), list(payload['detail_lines'])
        if not top or not all(type(l) is str and 0 < len(l) <= 240 and '\n' not in l and l.startswith(PREFIXES)
                              for l in top + extra):
            return None
        return top, extra
    except (OSError, ValueError, TypeError, KeyError):
        return None


def payload(root, day, *, cutoff=None):
    try:
        data = read_seal(Path(root) / 'state/odds' / f'{day}.json')['payload']
        if cutoff is not None and datetime.fromisoformat(data['sealed_at']) > cutoff:
            return None
        return data if data.get('schema') == SCHEMA and data.get('as_of') == day else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def probability(value):
    return value if type(value) in (int, float) and isfinite(value) and 0 <= value <= 1 else None


def horizon(row, key, threshold):
    parts = []
    p = probability(row.get('base', {}).get(key, {}).get('up'))
    if p is not None:
        up = round(100*p)
        parts.append(f'常年 涨{up}%／跌{100-up}%')
    for event, title in (('up_big', '涨'), ('drop', '跌')):
        value = probability(row.get(event, {}).get(key))
        if value is not None:
            parts.append(f'{title}≥{threshold}% {value:.1%}')
    return '；'.join(parts) or '待更新'


def table(data, *, morning=False):
    if not data or not isinstance(data.get('symbols'), dict):
        return None
    head = '标的｜今天｜未来5个交易日' if morning else '标的｜下一交易日｜未来5个交易日'
    rows = [f"{symbol}｜{horizon(row, '1', 2)}｜{horizon(row, '5', 4)}"
            for symbol in ('SPY', 'QQQ') if isinstance(row := data['symbols'].get(symbol), dict)]
    return ([TABLE_TITLE, head, *rows], []) if rows else None
