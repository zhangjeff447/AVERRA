from copy import deepcopy
from datetime import datetime
import pytest
from paper_forward import authorize_equity_side, run, FROZEN_SHA, TRACKS

NOW=datetime.fromisoformat('2026-11-23T09:31:30-05:00')

@pytest.fixture
def packet():
    order=dict(id='q1',book='QUANT',symbol='AAPL',side='BUY',budget_cents=6000)
    fill=dict(kind='PAPER',fill_id='p1',order_id='q1',quantity='.1',gross_cents=2500,fee_cents=0,at='2026-11-23T09:31:15-05:00')
    return dict(
        frozen_strategy_sha256=FROZEN_SHA,
        opening_snapshot=dict(asof='2026-11-23T09:30:45-05:00',settled_own_cash_cents=8663,
            books={'CORE':{'cash_cents':25,'positions':{'VOO':'1'}},'QUANT':{'cash_cents':8638,'positions':{}}},
            broker_positions={'VOO':'1'},unresolved_intents=[],
            matched_deposits=[{'broker_transfer_id':'mock-d','book':'QUANT','amount_cents':8638}],
            applied_internal_transfer_ids=[],first_regular_monthly_installment=False,monthly_state='STRONG_BULL'),
        deposit=dict(broker_transfer_id='mock-d',status='SETTLED',allocation='QUANT',amount_cents=8638,
                     settled_at='2026-11-23T08:55:00-05:00'),
        universe=dict(asof_session='2026-11-20',symbols=['AAPL']),
        quotes={'AAPL':{'at':'2026-11-23T09:31:05-05:00','bid':'249','ask':'250'}},
        tracks={name:deepcopy(dict(orders=[order],fills=[fill,fill])) for name in TRACKS})


def test_common_input_partial_and_duplicate_fill(packet):
    result=run(packet,NOW)
    assert not result['eligible_for_live_activation'] and result['broker_writes']==0
    assert len(result['tracks'])==2
    for track in result['tracks'].values():
        assert track['books']['QUANT']==dict(available_cents=2638,reserved_cents=3500,
                                            unsettled_cents=0,positions={'AAPL':'0.1'})
        assert track['books']['CORE']['positions']=={'VOO':'1'}
        assert track['unique_paper_fills']==1


@pytest.mark.parametrize('field,value,reason', [
    ('settled_own_cash_cents',8664,'opening_cash_mismatch'),
    ('unresolved_intents',['x'],'unresolved_opening_order'),
    ('matched_deposits',[],'deposit_not_booked_exactly_once'),
    ('matched_deposits',[{'broker_transfer_id':'mock-d','book':'CORE','amount_cents':8638}],'deposit_not_booked_exactly_once'),
    ('broker_positions',{},'opening_positions_mismatch'),
    ('asof','2026-11-23T09:29:59-05:00','stale_or_future_evidence'),
])
def test_opening_reconciliation(packet,field,value,reason):
    packet['opening_snapshot'][field]=value
    with pytest.raises(ValueError,match=reason):
        run(packet,NOW)


def test_no_cross_book_cash(packet):
    packet['tracks'][TRACKS[0]]['orders'][0]['budget_cents']=8639
    with pytest.raises(ValueError,match='buy_exceeds'):
        run(packet,NOW)


def test_core_sell_never_passes(packet):
    packet['tracks'][TRACKS[0]]['orders'][0].update(book='CORE',symbol='VOO',side='SELL')
    with pytest.raises(ValueError,match='core_order_policy'):
        run(packet,NOW)


def test_stale_universe(packet):
    packet['universe']['asof_session']='2026-11-23'
    with pytest.raises(ValueError,match='stock_universe'):
        run(packet,NOW)


def test_does_not_invent_a_fill(packet):
    packet['tracks'][TRACKS[0]]['fills']=[]
    r=run(packet,NOW)
    assert r['tracks'][TRACKS[0]]['unique_paper_fills']==0


def test_confirmed_pending_deposit_is_not_settled(packet):
    packet['deposit']['status']='PENDING'
    with pytest.raises(ValueError,match='unverified_deposit_exception'):
        run(packet,NOW)


def test_no_funding_credit_after_a_sell(packet):
    for track in packet['tracks'].values():
        track['orders']=[dict(id='q1',book='QUANT',symbol='AAPL',side='SELL',quantity='1')]
        track['fills']=[dict(kind='PAPER',fill_id='s1',order_id='q1',quantity='.5',gross_cents=12500,fee_cents=10,
                             at='2026-11-23T09:31:20-05:00')]
    packet['opening_snapshot']['broker_positions']['AAPL']='1'
    packet['opening_snapshot']['books']['QUANT']['positions']['AAPL']='1'
    r=run(packet,NOW)['tracks'][TRACKS[0]]['books']['QUANT']
    assert r['available_cents']==8638 and r['unsettled_cents']==12490


def test_paired_transfer_waits_until_next_session(packet):
    snapshot=packet['opening_snapshot']
    snapshot['books']['QUANT']['cash_cents']=50000
    snapshot['settled_own_cash_cents']=50025
    snapshot['first_regular_monthly_installment']=True
    for track in packet['tracks'].values():
        track.update(orders=[],fills=[],internal_transfer={
            'transfer_id':'mock-sweep','from':'QUANT','to':'CORE','amount_cents':5000})
    r=run(packet,NOW)
    row=r['tracks'][TRACKS[0]]
    assert row['books']['CORE']['available_cents']==25
    assert row['books']['QUANT']['available_cents']==45000
    assert row['internal_transfer_in_transit_cents']==5000
    snapshot['applied_internal_transfer_ids']=['mock-sweep']
    with pytest.raises(ValueError,match='duplicate_internal_transfer'):
        run(packet,NOW)


def test_t0_requires_frozen_execution_parity(packet):
    packet['tracks'][TRACKS[0]]['t0_credit_cents']=125
    with pytest.raises(ValueError,match='t0_requires_verified_execution_ledger'):
        run(packet,NOW)


def test_unscheduled_core_buy_blocked(packet):
    packet['tracks'][TRACKS[0]]['orders'][0].update(book='CORE',symbol='VOO')
    with pytest.raises(ValueError,match='core_order_policy'):
        run(packet,NOW)


def test_conflicting_partial_receipt_blocked(packet):
    packet['tracks'][TRACKS[0]]['fills'][1]=dict(packet['tracks'][TRACKS[0]]['fills'][0],gross_cents=2501)
    with pytest.raises(ValueError,match='conflicting_duplicate_fill'):
        run(packet,NOW)


@pytest.mark.parametrize('symbol', ['CRWD', 'QQQ', 'TQQQ', 'SPY', 'BRK.B'])
@pytest.mark.parametrize('side', ['BUY', 'SELL'])
def test_no_account_permission_symbol_allowlist_outside_core(symbol, side):
    authorize_equity_side(symbol, side)


@pytest.mark.parametrize('symbol', ['SMH', 'VOO', ' smh ', 'voo'])
def test_core_sell_block_is_independent_of_order_sleeve(symbol):
    with pytest.raises(ValueError, match='core_order_policy'):
        authorize_equity_side(symbol, 'SELL')


def test_broader_permission_does_not_bypass_frozen_entry_signal(packet):
    packet['tracks'][TRACKS[0]]['orders'][0]['symbol'] = 'QQQ'
    with pytest.raises(ValueError, match='quant_symbol_not_eligible'):
        run(packet, NOW)
