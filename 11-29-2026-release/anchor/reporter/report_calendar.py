"""Report-only time gate. Frozen investment and historical slot rules stay unchanged."""
from datetime import datetime
import json
from pathlib import Path
from etf.calendar import ET, exchange, scheduled as legacy_scheduled

ROOT = Path(__file__).resolve().parent

def scheduled(now):
    if now.tzinfo is None:
        raise ValueError('aware_clock_required')
    local = now.astimezone(ET)
    if not exchange().is_session(local.date().isoformat()):
        return None
    config = json.loads((ROOT/'config/service.json').read_text())
    for slot in config['slots']:
        hour, minute = map(int,slot.split(':'))
        start = local.replace(hour=hour,minute=minute,second=0,microsecond=0)
        if 0 <= (local-start).total_seconds() < config['window_seconds']:
            return slot
    # Legacy evidence replay/tests remain readable. service.gate filters every
    # live invocation against the configured single daily slot before any IO.
    return legacy_scheduled(now)
