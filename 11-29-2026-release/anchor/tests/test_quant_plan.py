from copy import deepcopy
import sqlite3

import exchange_calendars
import pytest

from native_order import check_order
from quant_plan import advance_risk, close_risk, core_plan, quant_plan, selective_t0_limit, target_shares
from test_native_order import BrokerFixture, NativeFixture, NOW
from test_paper_forward import FROZEN_SHA


@pytest.fixture
def scenario():
    broker = BrokerFixture()
    frame = dict(strategy_sha256=FROZEN_SHA, known_through='2026-11-20', paused=False, stress=False,
                 targets={'CRWD': '1'}, market={'CRWD': dict(open_session='2026-11-23', previous_close='250',
                                                            official_open='249', ma200='200', delay_confirmed=False)})
    books = dict(as_of=NOW.isoformat(), account_hash=broker.expected_account_hash, cash_cents={'CORE': 25, 'QUANT': 8638},
                 positions={'CORE': {}, 'QUANT': {}}, quant_basis={})
    return frame, books, broker.snapshot


def test_frozen_entry_produces_valid_native_plan_without_overspending(scenario):
    frame, books, snapshot = scenario
    result = quant_plan(frame, books, snapshot, NOW)
    decision, = result['decisions']
    assert decision['order']['budget_cents'] == 8638
    assert check_order(decision, snapshot, books['account_hash'], NOW) == '2026-11-23'


@pytest.mark.parametrize('price,ready,buy', [('232.50', True, False), ('240', False, False), ('240', True, True)])
def test_frozen_gap_skip_or_delay(scenario, price, ready, buy):
    frame, books, snapshot = scenario
    frame['market']['CRWD'].update(official_open=price, delay_confirmed=ready)
    assert bool(quant_plan(frame, books, snapshot, NOW)['decisions']) is buy


def test_confirmation_disagreement_at_gap_band_is_skipped(scenario):
    frame, books, snapshot = scenario
    frame['market']['CRWD'].update(official_open='242.55',open_proxy='242.45',delay_confirmed=True)
    assert quant_plan(frame, books, snapshot, NOW)['decisions']==[]


def test_third_source_does_not_override_a_trading_band_conflict(scenario):
    frame, books, snapshot = scenario
    frame['market']['CRWD'].update(official_open='242.55', opening_price_checks=['242.60','242.45'],
                                  delay_confirmed=True)
    assert not quant_plan(frame,books,snapshot,NOW)['decisions']


def test_stress_still_allows_quant_exit_and_restricts_new_entry(scenario):
    frame, books, snapshot = scenario
    frame.update(stress=True)
    assert quant_plan(frame, books, snapshot, NOW)['decisions'] == []
    books['positions']['QUANT']['CRWD'] = '.2'
    books['quant_basis']['CRWD'] = '200'
    snapshot['positions']['CRWD'] = {'quantity': '.2', 'sellable': '.2'}
    frame['market']['CRWD']['ma200'] = '260'
    decision, = quant_plan(frame, books, snapshot, NOW)['decisions']
    assert decision['order']['side'] == 'SELL' and decision['order']['quantity'] == '0.2'
    assert check_order(decision, snapshot, books['account_hash'], NOW) == '2026-11-23'


def test_risk_recovery_uses_sessions_and_streak():
    cal = exchange_calendars.get_calendar('XNYS')
    days = list(cal.sessions_in_range('2026-09-15', '2026-11-23').strftime('%Y-%m-%d'))
    paused = dict(paused=True, stage='1', pause_day=days[0], unit='0.89', cycle_peak='1')
    assert advance_risk(paused, days[19], 5, flat=True, proceeds_clear=True, cal=cal)['paused']
    assert advance_risk(paused, days[20], 4, flat=True, proceeds_clear=True, cal=cal)['paused']
    assert advance_risk(paused, days[20], 5, flat=True, proceeds_clear=False, cal=cal)['paused']
    half = advance_risk(paused, days[20], 5, flat=True, proceeds_clear=True, cal=cal)
    assert half['stage'] == '0.5' and not half['paused']
    three_quarters = advance_risk(half, days[25], 5, flat=False, proceeds_clear=True, cal=cal)
    assert three_quarters['stage'] == '0.75'
    assert advance_risk(three_quarters, days[30], 5, flat=False, proceeds_clear=True, cal=cal)['stage'] == '1'


def test_actual_deposits_do_not_mask_drawdown_and_internal_transfer_does_not_cause_pause():
    cal = exchange_calendars.get_calendar('XNYS')
    old = dict(prior_nav_cents=20000, unit='1', cycle_peak='1', paused=False, valued_through='2026-11-20')
    preserved = close_risk(old,'2026-11-23',cal=cal, nav_cents=10000, deposit_cents=0, transfer_out_cents=10000)
    assert not preserved['paused'] and preserved['unit'] == '1'
    down = close_risk(old,'2026-11-23',cal=cal, nav_cents=27000, deposit_cents=10000, transfer_out_cents=0)
    assert down['paused'] and down['pause_day'] == '2026-11-23'
    with pytest.raises(ValueError, match='duplicate_daily_quant_valuation'):
        close_risk(down,'2026-11-23',cal=cal, nav_cents=27000, deposit_cents=10000, transfer_out_cents=0)


def test_planner_produces_order_consumed_by_native_boundary(tmp_path, scenario):
    from native_order import execute

    frame, books, snapshot = scenario
    frame['targets']['CRWD'] = '.24'
    broker = BrokerFixture()
    broker.snapshot = snapshot
    writer = NativeFixture()
    initial, = quant_plan(frame, books, snapshot, NOW)['decisions']
    assert execute(tmp_path/'native.sqlite', broker, writer, initial,
                   lambda latest: quant_plan(frame, books, latest, NOW)['decisions'][0],
                   now=lambda: NOW) == 'SUBMITTED'
    assert [tool for tool, _ in writer.calls] == ['review_equity_order', 'place_equity_order']


def test_selective_t0_caps_actual_fills_and_broker_capacity():
    day = '2026-11-23'
    sold = dict(book='QUANT', session=day, status='FILLED_UNSETTLED', fill_id='quant', net_cents=20000)
    sales = [sold, dict(sold, status='PENDING', fill_id='open'), dict(sold, book='CORE', fill_id='core')]
    args = dict(day=day, state='STRONG_BULL', needed_cents=15000, settled_cents=4000,
                spent_cents=1000, broker_extra_cents=3500)
    assert selective_t0_limit(sales, **args) == 3500
    assert selective_t0_limit(sales, **dict(args, state='RISK_ON')) == 0
    assert selective_t0_limit(sales, **dict(args, broker_extra_cents=12000)) == 4000
    with pytest.raises(ValueError, match='duplicate_sale_credit'):
        selective_t0_limit([sold, deepcopy(sold)], **args)


def test_target_recomputes_original_risk_budget_and_ignores_future_close():
    cal = exchange_calendars.get_calendar('XNYS')
    prior = '2026-11-20'
    sessions = cal.sessions_window(prior, -64).strftime('%Y-%m-%d')
    assert len(sessions) == 64
    closes = {'CRWD': {d: '100' for d in sessions}}
    closes['CRWD']['2026-11-23'] = '100000'
    targets = target_shares([{'symbol':'CRWD','weight':'0.2'}], closes, {'CRWD':'100'},
                            calendar=cal, prior=prior, nav_cents=100000, stage='0.5', cost_bps=10)
    assert targets == {'CRWD': '0.999'}


def test_core_plan_only_buys_at_new_window_and_does_not_spend_quant_cash(scenario):
    from strategy_b.policy import load_policy

    frame, books, snapshot = scenario
    policy = load_policy()
    frame['regime'] = 'DEFENSIVE'
    db = sqlite3.connect(':memory:')
    at = NOW.replace(hour=10, minute=5, second=0)
    books['as_of'] = snapshot['as_of'] = at.isoformat()
    assert core_plan(frame, books, snapshot, at, policy, db)['reason'] == 'OUTSIDE_CORE_WINDOW'
    books['cash_cents']['CORE'] = 10025
    snapshot['funds']['safe_settled_cash'] = '186.38'
    at = NOW.replace(hour=11, minute=0, second=0)
    books['as_of'] = snapshot['as_of'] = at.isoformat()
    for symbol in ('VOO', 'SMH'):
        snapshot['quotes'][symbol] = dict(snapshot['quotes']['CRWD'], timestamp=at.isoformat())
    result = core_plan(frame, books, snapshot, at, policy, db)
    orders = {d['order']['symbol']: d['order']['budget_cents'] for d in result['decisions']}
    assert orders == {'VOO': 4000, 'SMH': 1000}
    assert all(d['order']['side'] == 'BUY' for d in result['decisions'])


def test_cycle_runs_plan_from_ledger_then_calls_native_entry_once(tmp_path, scenario):
    from anchor_cycle import cycle
    from strategy_b.policy import load_policy

    frame, books, snapshot = scenario
    frame['targets']['CRWD'] = '.24'
    snapshot['funds']['cash'] = '86.63'
    opening = dict(account_hash=books['account_hash'], opening_snapshot=dict(asof=NOW.isoformat(), books={
        'CORE': {'cash_cents': 25, 'positions': {}}, 'QUANT': {'cash_cents': 8638, 'positions': {}},
    }))
    broker = BrokerFixture()
    broker.snapshot = snapshot
    path = tmp_path/'cycle.sqlite'
    writer = NativeFixture()
    policy = load_policy()
    assert cycle(path, broker, opening, frame, policy, now=lambda: NOW) == {'status': 'READ_ONLY_ORDER_CANDIDATES','orders': 1}
    assert cycle(path, broker, opening, frame, policy, writer=writer, now=lambda: NOW) == {'status': 'SUBMITTED'}
    result = cycle(path, broker, opening, frame, policy, writer=writer, now=lambda: NOW)
    assert result['reconciled_existing_order'] is True
    assert len(writer.calls) == 2


def test_cycle_unknown_cash_movement_cannot_be_used(tmp_path, scenario):
    from anchor_cycle import cycle
    from strategy_b.policy import load_policy

    frame, books, snapshot = scenario
    snapshot['funds']['cash'] = '87.63'
    opening = dict(account_hash=books['account_hash'], opening_snapshot=dict(asof=NOW.isoformat(), books={
        'CORE': {'cash_cents': 25, 'positions': {}}, 'QUANT': {'cash_cents': 8638, 'positions': {}},
    }))
    broker = BrokerFixture()
    broker.snapshot = snapshot
    writer = NativeFixture()
    with pytest.raises(ValueError, match='cash_flow_requires_reconciliation'):
        cycle(tmp_path/'cycle.sqlite', broker, opening, frame, load_policy(), writer=writer, now=lambda: NOW)
    assert writer.calls == []


def test_positive_unexplained_cash_is_isolated_but_shortfall_still_blocks(tmp_path, scenario):
    from anchor_cycle import reconciled_books
    from sale_credit import settled_order_cap
    import sqlite3

    _, books, snapshot = scenario
    opening = dict(account_hash=books['account_hash'], opening_snapshot=dict(asof=NOW.isoformat(), books={
        'CORE': {'cash_cents': 25, 'positions': {}}, 'QUANT': {'cash_cents': 8638, 'positions': {}},
    }))
    snapshot['funds'].update(cash='186.63', safe_settled_cash='186.38')
    with sqlite3.connect(tmp_path/'test.db') as db:
        isolated = reconciled_books(db, opening, snapshot, NOW, isolate_unattributed_increase=True)
        assert isolated['unallocated_cash_cents'] == 10000
        assert isolated['cash_cents'] == {'CORE': 25, 'QUANT': 8638}
        assert settled_order_cap(isolated, snapshot) == 8638
        snapshot['funds']['cash'] = '85.63'
        with pytest.raises(ValueError, match='cash_flow_requires_reconciliation'):
            reconciled_books(db, opening, snapshot, NOW, isolate_unattributed_increase=True)


def test_quant_planner_t0_is_rechecked_at_native_order_boundary(scenario):
    frame, books, snapshot = scenario
    frame['regime'] = 'STRONG_BULL'
    books['cash_cents']['QUANT'] = 1000
    books['same_day_quant_sales'] = [dict(fill_id='sale1',book='QUANT',session='2026-11-23',status='FILLED_UNSETTLED',
                                          net_cents=8000,remaining_cents=8000,spent_cents=0)]
    snapshot['funds'].update(cash='90.25', unleveraged='90.25', unsettled='80', safe_settled_cash='10')
    decision, = quant_plan(frame, books, snapshot, NOW)['decisions']
    assert decision['order']['budget_cents'] == 3000
    assert check_order(decision, snapshot, books['account_hash'], NOW) == '2026-11-23'
    snapshot['funds']['unleveraged'] = '15.25'
    with pytest.raises(ValueError, match='insufficient_settled_sleeve_cash'):
        check_order(decision, snapshot, books['account_hash'], NOW)


@pytest.mark.parametrize('clock,allowed', [('09:59:59',False),('10:00:00',True),
                                             ('15:29:59',True),('15:30:00',False)])
def test_quant_window_agrees_between_plan_and_order_boundary(scenario, clock, allowed):
    from datetime import datetime

    frame, books, snapshot = scenario
    decision, = quant_plan(frame, books, snapshot, NOW)['decisions']
    at = datetime.fromisoformat(f'2026-11-23T{clock}-05:00')
    books['as_of'] = snapshot['as_of'] = snapshot['quotes']['CRWD']['timestamp'] = at.isoformat()
    planned = quant_plan(frame, books, snapshot, at)
    if allowed:
        assert planned['decisions']
        assert check_order(decision,snapshot,books['account_hash'],at)=='2026-11-23'
    else:
        assert planned['reason']=='OUTSIDE_QUANT_WINDOW' and not planned['decisions']
        assert planned['quant_observation']=={'signal':'ENTRIES','candidates':[{'symbol':'CRWD','side':'BUY'}]}
        with pytest.raises(ValueError,match='outside_quant_window'):
            check_order(decision,snapshot,books['account_hash'],at)


def test_quant_window_follows_calendar_and_core_has_no_1530_window(scenario):
    from datetime import datetime
    from strategy_b.policy import load_policy
    from trade_window import quant_window_open

    cal = exchange_calendars.get_calendar('XNYS')
    assert quant_window_open(datetime.fromisoformat('2026-11-27T12:59:59-05:00'),cal)
    assert not quant_window_open(datetime.fromisoformat('2026-11-27T13:00:00-05:00'),cal)
    assert not quant_window_open(datetime.fromisoformat('2026-11-26T11:00:00-05:00'),cal)
    frame, books, snapshot = scenario
    at = NOW.replace(hour=15,minute=30,second=0)
    books['as_of'] = snapshot['as_of'] = at.isoformat()
    books['cash_cents']['CORE'] = 10025
    snapshot['funds']['safe_settled_cash'] = '186.38'
    frame['regime'] = 'DEFENSIVE'
    for s in ('VOO','SMH'):
        snapshot['quotes'][s] = dict(snapshot['quotes']['CRWD'],timestamp=at.isoformat())
    core = core_plan(frame,books,snapshot,at,load_policy(),sqlite3.connect(':memory:'))
    assert not core['decisions']


def test_signal_scans_before_window_and_at_1000_only_new_quote_can_submit(tmp_path,scenario):
    from anchor_cycle import cycle
    from strategy_b.policy import load_policy

    frame,books,snapshot = scenario
    frame['targets']['CRWD'] = '.24'
    snapshot['funds']['cash'] = '86.63'
    opening = dict(account_hash=books['account_hash'],opening_snapshot=dict(asof=NOW.isoformat(),books={
        'CORE':{'cash_cents':25,'positions':{}},'QUANT':{'cash_cents':8638,'positions':{}},
    }))
    broker = BrokerFixture()
    broker.snapshot = snapshot
    writer = NativeFixture()
    path = tmp_path/'observe.sqlite'
    config = load_policy()
    for hour, minute in ((9,30),(9,59),(15,59)):
        at = NOW.replace(hour=hour,minute=minute,second=0)
        opening['opening_snapshot']['asof'] = broker.snapshot['as_of'] = at.isoformat()
        broker.snapshot['quotes']['CRWD']['timestamp'] = at.isoformat()
        scan = cycle(path,broker,opening,frame,config,writer=writer,now=lambda:at)
        assert scan['status']=='OUTSIDE_QUANT_WINDOW'
        assert scan['quant_observation']['candidates']==[{'symbol':'CRWD','side':'BUY'}]
    assert writer.calls==[]
    at = NOW.replace(hour=10,minute=0,second=0)
    opening['opening_snapshot']['asof'] = broker.snapshot['as_of'] = at.isoformat()
    broker.snapshot['quotes']['CRWD']['timestamp'] = at.isoformat()
    frame['stress'] = True
    assert cycle(path,broker,opening,frame,config,writer=writer,now=lambda:at)['status']=='VOLATILITY_OR_DRAWDOWN_WAIT'
    assert writer.calls==[]
    frame['stress'] = False
    assert cycle(path,broker,opening,frame,config,writer=writer,now=lambda:at)['status']=='SUBMITTED'
    assert [call[0] for call in writer.calls]==['review_equity_order','place_equity_order']


def test_session_runner_scans_full_session_on_minute_boundaries(monkeypatch,tmp_path):
    from datetime import timedelta
    import anchor_cycle

    instant = NOW.replace(hour=9,minute=29,second=59)
    seen = []
    frames = []

    def sleep_for(seconds):
        nonlocal instant
        instant += timedelta(seconds=seconds)

    def input_at(at):
        frames.append(at)
        return None if at.hour==9 and at.minute==30 else {'queried':at}

    def simulated_cycle(path,broker,opening,frame,policy,**kwargs):
        return {'status':'SCAN', 'frame_time':frame['queried']}

    monkeypatch.setattr(anchor_cycle,'cycle',simulated_cycle)
    anchor_cycle.run_session(tmp_path/'scheduled.sqlite',None,None,input_at,None,
                             lambda time,result:seen.append((time,result)),
                             now=lambda:instant,wait=sleep_for)
    assert len(seen)==390
    assert seen[0][0].strftime('%H:%M')=='09:30'
    assert seen[0][1]['status']=='WAIT_MARKET_INPUTS'
    assert seen[30][0].strftime('%H:%M:%S')=='10:00:00'
    assert seen[30][1]['frame_time']==seen[30][0]
    assert seen[-1][0].strftime('%H:%M')=='15:59'
    assert frames==[tick for tick,_ in seen]


def test_candidate_service_runs_guarded_cycle_without_sending_before_1000(tmp_path,scenario):
    from datetime import timedelta
    from session_runner import serve_verified_session
    from strategy_b.policy import load_policy

    frame,books,snapshot = scenario
    instant = NOW.replace(hour=9,minute=59,second=59)
    opening = dict(account_hash=books['account_hash'],opening_snapshot=dict(asof=instant.isoformat(),books={
        'CORE':{'cash_cents':25,'positions':{}},'QUANT':{'cash_cents':8638,'positions':{}},
    }))
    frame['targets']['CRWD'] = '.24'
    snapshot['funds']['cash'] = '86.63'

    class ClockedBroker(BrokerFixture):
        def read(self,symbols):
            self.snapshot['as_of'] = instant.isoformat()
            self.snapshot['quotes']['CRWD']['timestamp'] = instant.isoformat()
            return super().read(symbols)

    broker = ClockedBroker()
    broker.snapshot = snapshot
    writer = NativeFixture()
    observed = []

    def record(tick,result):
        observed.append((tick.strftime('%H:%M'),result['status']))
        if tick.hour == 10:
            raise StopIteration

    def wait(seconds):
        nonlocal instant
        instant += timedelta(seconds=seconds)

    with pytest.raises(StopIteration):
        serve_verified_session(tmp_path/'formal.sqlite',broker,opening,frame,load_policy(),record,
                               writer=writer,now=lambda:instant,wait=wait)
    assert observed == [('09:59','OUTSIDE_QUANT_WINDOW'),('10:00','SUBMITTED')]
    assert [name for name,_ in writer.calls] == ['review_equity_order','place_equity_order']
