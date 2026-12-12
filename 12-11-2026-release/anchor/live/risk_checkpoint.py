"""Durable completed-session risk evidence, with restart-safe publication."""
from contextlib import closing
from datetime import datetime
import json
import sqlite3

import exchange_calendars

from paper_forward import ET, cents, timestamp
from quant_plan import close_risk


def record_close(path, day, *, valuation, previous, now, transition=None):
    cal = exchange_calendars.get_calendar('XNYS')
    if now.utcoffset() is None or not cal.is_session(day) or now < cal.session_close(day):
        raise ValueError('only_completed_session_may_be_recorded')
    if valuation.get('price_session') != day:
        raise ValueError('risk_valuation_uses_wrong_close')
    at = now.astimezone(ET)
    if day > at.date().isoformat():
        raise ValueError('future_risk_valuation')
    facts = {key:cents(valuation[key]) for key in ('nav_cents','deposit_cents','transfer_out_cents')}
    cash_cutoff = valuation.get('cash_cutoff')
    if cash_cutoff and not cal.session_close(day) <= timestamp(cash_cutoff) <= now:
        raise ValueError('risk_cash_flow_cutoff_unverified')
    payload = json.dumps(dict(facts, transition=transition), sort_keys=True) if transition else json.dumps(facts,sort_keys=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS risk_checkpoints (
            session TEXT PRIMARY KEY, valuation TEXT NOT NULL, state TEXT NOT NULL
        )''')
        with db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT valuation,state FROM risk_checkpoints WHERE session=?',(day,)).fetchone()
            if existing:
                if existing[0] != payload:
                    raise ValueError('conflicting_completed_risk_valuation')
                return json.loads(existing[1])
            latest = db.execute('SELECT session,state FROM risk_checkpoints ORDER BY session DESC LIMIT 1').fetchone()
            if latest and (latest[0] != previous.get('valued_through') or json.loads(latest[1]) != previous):
                raise ValueError('previous_risk_checkpoint_changed')
            base = dict(previous)
            if transition:
                allowed = {'stage','paused','resume_day','cycle_peak','target_month','targets'}
                if set(transition)-allowed or transition.get('target_month') != day[:7]:
                    raise ValueError('close_risk_transition_invalid')
                base.update(transition)
            state = close_risk(base, day, cal=cal, **facts)
            if cash_cutoff:
                state['cash_cutoff'] = cash_cutoff
            state['nav_cents'] = facts['nav_cents']
            db.execute('INSERT INTO risk_checkpoints VALUES (?,?,?)',(day,payload,json.dumps(state,sort_keys=True)))
    return state
