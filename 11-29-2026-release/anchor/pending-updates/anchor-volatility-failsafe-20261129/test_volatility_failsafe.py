"""恐慌指数取不到 → 按恐慌处理：不新买量化，但卖出/风控照常，不让整套系统停下。"""
import inspect

import pytest

import daily_inputs as di
from quant_plan import quant_plan
from test_native_order import NOW
from test_quant_plan import scenario  # noqa: F401


def fake(values):
    def read(name, prior):
        v = values[name]
        if isinstance(v, Exception):
            raise v
        return v, {'cboe': 'h'}
    return read


@pytest.mark.parametrize('vix,vxn,stress,missing', [
    (20.0, 25.0, False, []),
    (30.0, 25.0, True, []),
    (20.0, 35.0, True, []),
    (20.0, ValueError('prior_volatility_unavailable:VXN'), True, ['VXN']),
    (ValueError('prior_volatility_unavailable:VIX'), ValueError('prior_volatility_unavailable:VXN'), True, ['VIX', 'VXN']),
])
def test_volatility_state(monkeypatch, vix, vxn, stress, missing):
    monkeypatch.setattr(di, 'read_volatility', fake({'VIX': vix, 'VXN': vxn}))
    volatility, hashes, got_stress, unavailable = di.volatility_state('2026-11-25')
    assert got_stress is stress and unavailable == missing
    for name in missing:
        assert volatility[name] is None and hashes[name] == {'unavailable': True}


def test_fetch_inputs_no_longer_stops_on_volatility_outage():
    src = inspect.getsource(di.fetch_inputs)
    assert 'volatility_state(prior)' in src and 'read_volatility(' not in src


def test_stress_still_sells_below_ma200_but_never_buys(scenario):
    frame, books, snapshot = scenario
    frame['stress'] = True
    assert quant_plan(frame, books, snapshot, NOW)['decisions'] == []          # 未持有：不买
    frame['market']['CRWD'].update(previous_close='190', official_open='191', ma200='200')
    books['positions']['QUANT'] = {'CRWD': '0.2'}
    books['quant_basis'] = {'CRWD': '240'}
    snapshot['positions']['CRWD'] = dict(quantity='0.2', sellable='0.2')
    decisions = quant_plan(frame, books, snapshot, NOW)['decisions']
    assert [(d['order']['side'], d['order']['symbol']) for d in decisions] == [('SELL', 'CRWD')]
    assert decisions[0]['volatility_allows_quant_buy'] is False
