"""Bounded public market observations and Claude's sealed local risk view."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import signal
import subprocess
import time

import stock_debate_polymarket as api
from stock_debate_data import kit_evidence


def book_quality(book, now):
    if not book or book['spread'] is None:
        return 'MISSING_TWO_SIDED_QUOTE'
    observed = datetime.fromisoformat(book['observed_at'])
    fetched = datetime.fromisoformat(book['fetched_at'])
    if not observed <= fetched <= now or now-observed > timedelta(seconds=60):
        return 'STALE_OR_INVALID_TIME'
    if not 0 <= book['spread'] <= .05:
        return 'SPREAD_TOO_WIDE'
    if not all(book[k] >= 100 for k in ('bid_size_shares','ask_size_shares')):
        return 'INSUFFICIENT_DEPTH'
    return None


def collect_c(names, deadline, clock=time.time):
    """Use directly named company events only, with the reporter's quote gates."""
    output = {ticker:dict(status='NO_MATCHING_CONTRACT', evidence=[], reasons=[]) for ticker in names}
    calls = 0

    def request(function, *args):
        nonlocal calls
        if calls >= 14 or clock()+6 >= deadline:
            raise TimeoutError('C_PUBLIC_REQUEST_BUDGET')
        calls += 1
        return function(*args)

    try:
        events = []
        for tag in ('stocks','earnings'):
            try:
                events.extend(request(api.list_events, tag))
            except (OSError,ValueError,KeyError,TypeError,TimeoutError) as exc:
                for item in output.values():
                    item['reasons'].append(type(exc).__name__+':'+str(exc)[:90])
        seen = set()
        for event in events:
            slug = event.get('slug')
            if not slug or slug in seen:
                continue
            seen.add(slug)
            title = event.get('title','')
            tickers = [t for t, name in names.items() if re.search(r'\b'+re.escape(t)+r'\b', title, re.I)
                       or (len(name) >= 5 and name.casefold() in title.casefold())]
            if not tickers or not re.search(r'earnings|\beps\b|revenue|guidance|regulat|export|approval',title,re.I):
                continue
            for market in request(api.event_markets, slug)[:2]:
                relevant = [t for t in tickers if re.search(r'\b'+re.escape(t)+r'\b',market['question'],re.I)
                            or (len(names[t])>=5 and names[t].casefold() in market['question'].casefold())]
                if not relevant:
                    continue
                if market['closed'] or 'Yes' not in market['outcomes']:
                    continue
                now = datetime.now(timezone.utc)
                book = request(api.order_book, market['outcomes']['Yes'], market['condition_id'])
                reason = book_quality(book, datetime.now(timezone.utc))
                if reason:
                    for t in relevant:
                        output[t]['reasons'].append(reason)
                    continue
                trades = request(api.recent_taker_trades, [market['condition_id']])['data']
                trades = [r for r in trades if r.get('condition_id') == market['condition_id']
                    and type(r.get('timestamp')) is int and now.timestamp()-10800 < r['timestamp'] <= now.timestamp()
                    and type(r.get('size')) in (int,float) and 0 < r['size'] < float('inf')]
                if len(trades) < 5 or sum(r['size'] for r in trades) < 100:
                    for t in relevant:
                        output[t]['reasons'].append('INSUFFICIENT_RECENT_TRADES')
                    continue
                for t in relevant:
                    output[t]['status'] = 'AVAILABLE'
                    output[t]['evidence'].append(dict(id='C:'+market['condition_id'], role='C',
                        as_of=book['observed_at'], facts=dict(question=market['question'], rules=market['rules'][:1500],
                        yes_price=book['midpoint'], spread=book['spread'], recent_fills=len(trades),
                        recent_shares=sum(r['size'] for r in trades), source_url=market['source_url'],
                        limitation='contract outcome price, not probability of stock return')))
    except (OSError,ValueError,KeyError,TypeError,TimeoutError) as exc:
        for item in output.values():
            item['reasons'].append(type(exc).__name__+':'+str(exc)[:90])
    for item in output.values():
        if item['status'] != 'AVAILABLE' and item['reasons']:
            item['status'] = 'QUALITY_UNVERIFIED'
    return output


def collect_d(project, day, tickers, deadline):
    base = Path(project)/'work/etf-strategy-b-v2.1-20261113/research-claude'
    path = base/'stock-kit-live'/f'{day}.json'
    error = None
    if not path.exists():
        timeout = min(180, deadline-time.time()-5)
        if timeout <= 0:
            return {}, 'KIT_WINDOW_BUDGET'
        env = {k:v for k,v in os.environ.items() if k in ('HOME','PATH','TMPDIR','LANG')}
        env.update(PYTHONDONTWRITEBYTECODE='1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
        try:
            process = subprocess.Popen([str(base/'kit-eval/.venv/bin/python'), '-B',
                str(base/'stock-kit-eval/kit_stock_risk.py'), '--asof',day,'--tickers',','.join(tickers)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        except OSError as exc:
            return {}, 'KIT_PROCESS_UNAVAILABLE:'+type(exc).__name__
        try:
            process.communicate(timeout=timeout)
            if process.returncode:
                error = 'KIT_PROCESS_EXIT:'+str(process.returncode)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL)
            process.communicate()
            error = 'KIT_TIMEOUT'
    rows, reason = kit_evidence(path,day,tickers,datetime.now(timezone.utc))
    return rows, error or reason
