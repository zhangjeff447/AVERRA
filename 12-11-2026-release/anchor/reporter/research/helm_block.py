"""Helm's overall conclusion for the after-close daily report (Claude, 2026-12-10).

User 2026-12-10: "剁手和守护者都写成英文 然后这个和telegram日报放在一起 然后合并成一条发".
Helm (~/averra-helm, report-only, fixed rules) seals a few lines to state/helm/<day>.json right after the market
odds seal, in the same sealed-envelope format as the odds (research/ledger.py). The held final report waits for it
(config hold_for_helm) and puts the lines at the top of the same single Telegram message. Read-only here.
"""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from research.ledger import read_seal

SCHEMA = 'HELM_REPORT_V1'
HELM_MISSING = ('Helm｜总结论还没写出（以上各部分照常）',)
ROOT = Path(__file__).resolve().parents[1]
HELM_ARCHIVE = Path.home() / 'averra-helm/state'
ET = ZoneInfo('America/New_York')


def formatted(body):
    top, detail = body['top'], body['detail']
    for rows, maximum in ((top, 4), (detail, 6)):
        if not isinstance(rows, list) or not 0 < len(rows) <= maximum:
            return None
        if any(not isinstance(row, str) or not row.startswith('Helm') or len(row) > 1000
               or any(mark in row for mark in ('\r', '\n')) for row in rows):
            return None
    return list(top), list(detail)


def archived_lines(path, day, cutoff):
    """Render the same sealed conclusion if the report projection did not arrive."""
    envelope = json.loads(path.read_text())
    payload = envelope['payload']
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    made_at = datetime.fromisoformat(payload['made_at'])
    if (envelope['sha256'] != sha256(encoded).hexdigest() or payload['schema'] != 'HELM_V1'
            or payload['day'] != day or made_at.utcoffset() is None
            or made_at.astimezone(ET).date().isoformat() != day or made_at > cutoff):
        return None
    conclusion = payload['conclusion']
    basis = ' · '.join(f'{k} {v}' for k, v in conclusion['parts'].items())
    top = [f'Helm｜{conclusion["headline"]}（总结论 · 只出报告）',
           'Helm 明天｜' + '；'.join(conclusion['actions'])]
    if conclusion['watch']:
        top.append('Helm 要盯｜' + '；'.join(conclusion['watch']))
    return formatted(dict(top=top, detail=[
        'Helm 依据｜' + basis[:900],
        'Helm 一致/冲突｜一致：' + ('、'.join(conclusion['agree']) or '—')
        + '；冲突：' + ('、'.join(conclusion['against']) or '无'),
        'Helm 说明｜依据当日封存结论',
    ]))


def lines(root, day, *, archive=None, cutoff=None):
    """Use the report projection first, then the same session's original Helm conclusion."""
    root = Path(root)
    cutoff = cutoff or datetime.now(ET)
    try:
        data = read_seal(root / 'state/helm' / f'{day}.json')['payload']
        sealed_at = datetime.fromisoformat(data['sealed_at'])
        if data.get('schema') == SCHEMA and data.get('day') == day and sealed_at <= cutoff:
            result = formatted(data)
            if result:
                return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    if archive is None:
        if root.resolve() != ROOT:
            return None
        archive = HELM_ARCHIVE
    try:
        return archived_lines(Path(archive) / f'{day}.json', day, cutoff)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
