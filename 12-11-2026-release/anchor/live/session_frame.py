"""Combine verified previous closes, completed opening minutes and portfolio state."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError

import exchange_calendars

from paper_forward import ET, FROZEN_SHA, shares, timestamp
from quant_plan import target_shares


def opening_marks(native, symbols, opened, now):
    expected = set(symbols)
    rows = {}
    if now < opened + timedelta(minutes=1):
        return rows
    for item in native['data'].get('results') or ():
        symbol = item['symbol']
        if symbol not in expected or symbol in rows or item['bounds'] != 'regular' or item['interval'] != 'minute':
            raise ValueError('opening_bar_response_mismatch')
        good = {}
        for bar in item['bars'] or ():
            if not isinstance(bar, dict):
                continue
            at = timestamp(bar['begins_at'])
            if at not in (opened, opened + timedelta(minutes=1)) or at in good:
                raise ValueError('unexpected_opening_minute')
            if (at + timedelta(minutes=1) > now or bar.get('interpolated', False) is not False
                    or bar.get('session') != 'reg' or not shares(bar['volume'])):
                continue
            px = shares(bar['open_price'])
            if px:
                good[at] = str(px)
        rows[symbol] = good
    return {s: dict(open_proxy=good[opened], delay_confirmed=opened + timedelta(minutes=1) in good,
                    open_session=opened.astimezone(ET).date().isoformat())
            for s, good in rows.items() if opened in good}


def fetch_opening(broker, symbols, opened, now):
    if not symbols or now < opened + timedelta(minutes=1):
        return {}
    end = min(now, opened + timedelta(minutes=2))
    native = broker.call('get_equity_historicals', dict(symbols=sorted(symbols), interval='minute',
                         bounds='regular', adjustment_type='none', start_time=opened.isoformat(),
                         end_time=end.isoformat()))
    return opening_marks(native, symbols, opened, now)


def verify_opening(marks, session_bars, day):
    """Confirm the proxy against the daily SIP bar before sizing an opening buy."""
    verified = {}
    for symbol, mark in marks.items():
        same_session = [b for b in session_bars.get(symbol, ())
                        if timestamp(b['t']).astimezone(ET).date().isoformat() == day]
        if len(same_session) != 1:
            continue
        primary, proxy = shares(same_session[0]['o']), shares(mark['open_proxy'])
        if not primary or not proxy or abs(proxy/primary-1) > shares('.005'):
            continue
        verified[symbol] = dict(mark, official_open=str(primary))
    return verified


def moomoo_first_opens(moomoo, opened, now):
    """Moomoo labels one-minute bars with their end time in milliseconds."""
    first_end = opened + timedelta(minutes=1)
    if now < first_end:
        return {}
    opens = {}
    for symbol in moomoo:
        payload = moomoo.get(symbol) or {}
        if payload.get('ret_code') != 0:
            continue
        candles = (payload.get('data') or {}).get('kline_list') or ()
        first = [b for b in candles if datetime.fromtimestamp(b['time_key']/1000, ET) == first_end and shares(b['volume'])]
        if len(first) != 1:
            continue
        if px := shares(first[0]['open']):
            opens[symbol] = px
    return opens


def verify_moomoo_opening(marks, moomoo, opened, now):
    cross = {}
    for symbol, px in moomoo_first_opens(moomoo, opened, now).items():
        mark = marks.get(symbol)
        if mark and abs(px/shares(mark['open_proxy'])-1) <= shares('.005'):
            cross[symbol] = dict(mark, official_open=str(px), confirmation='MOOMOO_AND_ROBINHOOD_FIRST_MINUTE')
    return cross


def moomoo_client():
    client = Path(__file__).resolve().parents[1] / 'moomoo-agent-b-20261107'
    sys.path.insert(0, str(client))
    try:
        import quote_client
        return quote_client
    finally:
        sys.path.remove(str(client))


def prepare_opening_authorization(now):
    client = moomoo_client()
    client.access_token(client.GRANT,now)


def fetch_moomoo_confirmed_opening(broker, symbols, opened, now, *, refresh_quote_token=True,
                                  sip_fallback=False, evidence=None):
    marks = fetch_opening(broker, symbols, opened, now)
    if not marks:
        if evidence is not None:
            evidence.update({symbol:'ROBINHOOD_BAR_MISSING' for symbol in symbols})
        return {}
    client = moomoo_client()
    local = opened.astimezone(ET).date()
    auth = {}
    if not refresh_quote_token:
        import json
        grant = json.loads(client.GRANT.read_text())
        if grant['scope'] != 'quote:read' or grant['expires_at'] <= now.timestamp()+60:
            raise ValueError('existing_moomoo_quote_grant_not_fresh')
        auth['token_reader'] = lambda *_: grant['access_token']
    candles = {}
    failures = {}
    for symbol in marks:
        try:
            candles[symbol] = client.history_kline(
                symbol, start=local.isoformat(), end=(local+timedelta(days=1)).isoformat(),
                ktype=1, autype=0, num=370, **auth)
        except (HTTPError, URLError, TimeoutError) as exc:
            if not sip_fallback:
                raise
            failures[symbol] = f'MOOMOO_HTTP_{exc.code}' if isinstance(exc, HTTPError) else 'MOOMOO_UNREACHABLE'
            if isinstance(exc, HTTPError) and exc.code in (400, 401, 403):
                failures.update({s: failures[symbol] for s in marks if s not in candles})
                break
    verified = verify_moomoo_opening(marks, candles, opened, now)
    moomoo = moomoo_first_opens(candles, opened, now)
    if evidence is not None:
        evidence.update({s: ('CONFIRMED' if s in verified else 'ROBINHOOD_BAR_MISSING' if s not in marks
                             else failures.get(s, 'MOOMOO_BAR_MISSING') if s not in moomoo else 'OPENING_PRICES_DISAGREE')
                         for s in symbols})
    needs_pair = set(marks) - verified.keys()
    if sip_fallback and needs_pair:
        try:
            from daily_inputs import alpaca_pages
            rows, _ = alpaca_pages(needs_pair, opened, opened+timedelta(minutes=1), adjustment='raw', timeframe='1Min')
        except HTTPError as exc:
            # The existing subscription may allow SIP only after the recent-data delay.
            if exc.code not in (401, 403, 429):
                raise
            if evidence is not None:
                evidence['sip'] = f'HTTP_{exc.code}'
        else:
            third = verify_sip_opening(marks, moomoo, rows, opened, now)
            verified.update(third)
            if evidence is not None:
                for symbol in third:
                    evidence[symbol] = third[symbol]['confirmation']
    return verified


def verify_sip_opening(marks, moomoo, bars, opened, now):
    """Require one independently matching complete first-minute bar and keep all observed marks."""
    verified = {}
    if now < opened+timedelta(minutes=1):
        return verified
    for symbol, mark in marks.items():
        rows = [row for row in bars.get(symbol, ()) if timestamp(row['t']) == opened and shares(row['v'])]
        if len(rows) != 1 or not (price := shares(rows[0]['o'])):
            continue
        sources = {'ROBINHOOD':shares(mark['open_proxy'])}
        if symbol in moomoo:
            sources['MOOMOO'] = moomoo[symbol]
        matches = [name for name,p in sources.items() if abs(p/price-1) <= shares('.005')]
        if matches:
            verified[symbol] = dict(mark, official_open=str(price), opening_price_checks=[str(p) for p in sources.values()],
                                    confirmation='SIP_AND_'+'_'.join(matches)+'_FIRST_MINUTE')
    return verified


def compile_frame(daily, risk, books, marks, now, *, cost_bps):
    """Use a verified monthly target or compute its initial value at a real opening."""
    cal = exchange_calendars.get_calendar('XNYS')
    day = now.astimezone(ET).date().isoformat()
    if daily['session'] != day or daily['strategy_sha256'] != FROZEN_SHA:
        raise ValueError('daily_facts_wrong_session')
    prior = cal.previous_session(day).date().isoformat()
    if daily['known_through'] != prior or risk['valued_through'] != prior:
        raise ValueError('risk_or_market_facts_not_at_previous_close')
    frame = dict(daily, paused=risk['paused'])
    # An existing basket keeps its frozen target between monthly or staged refreshes.
    target = risk.get('targets')
    if risk['paused']:
        frame['targets'] = {}
    elif target is None or risk.get('refresh_targets'):
        symbols = [row['symbol'] for row in daily['basket']]
        if not all(s in marks for s in symbols):
            if daily['stress'] and not books['positions']['QUANT']:
                frame['targets'] = {}
                return frame
            raise ValueError('complete_opening_marks_required')
        frame['targets'] = target_shares(daily['basket'], daily['daily_close'],
                                        {s: marks[s]['official_open'] for s in symbols},
                                        calendar=cal, prior=prior, nav_cents=risk['nav_cents'],
                                        stage=risk['stage'], cost_bps=cost_bps)
    else:
        frame['targets'] = target
    frame['market'] = {s: dict(facts, **marks.get(s, {})) for s, facts in daily['market'].items()}
    return frame
