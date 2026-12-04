from datetime import datetime
from decimal import Decimal

import pytest

from cash_flow import allocate_cash_events, core_funding_limit
from paper_forward import ET


def test_public_core_limit_can_be_set_per_regime(monkeypatch):
    monkeypatch.setenv('ANCHOR_CORE_LIMIT_DEFENSIVE', '180.50')
    monkeypatch.setenv('ANCHOR_CORE_LIMIT_STRONG_BULL', '221.25')
    at = datetime(2026, 12, 3, 11, tzinfo=ET)
    events = [dict(id='test-deposit', received_at=at.isoformat(), source='broker', status='completed',
                   kind='DEPOSIT', net_amount='250')]
    for regime, limit in [('DEFENSIVE', '180.50'), ('STRONG_BULL', '221.25')]:
        [(timestamp, core, quant)] = allocate_cash_events(
            events, since=at.replace(hour=10), now=at, regimes={'2026-12-02': regime}, quant_symbols=set())
        assert timestamp == at
        assert core == Decimal(limit)
        assert quant == Decimal('250') - core


@pytest.mark.parametrize('value', [None, '', '-1', '1.001', 'NaN'])
def test_invalid_or_missing_public_limit_is_rejected(monkeypatch, value):
    key = 'ANCHOR_CORE_LIMIT_RISK_ON'
    if value is None:
        monkeypatch.delenv(key, raising=False)
    else:
        monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        core_funding_limit('RISK_ON')
