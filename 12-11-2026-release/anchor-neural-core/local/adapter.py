"""Local observations only. Never import the trading runtime or load credentials."""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from zoneinfo import ZoneInfo

WORKSPACE = Path(__file__).resolve().parents[2]
DEFAULT_ROOT = WORKSPACE / 'production/etf-return-first'
LABEL = 'com.qqqsmh.agent.return-first'
READONLY_CHECK = WORKSPACE / 'work/price-freshness-repair-20261031/postdeploy-smoke.json'


def numeric(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(Decimal(str(value)))
        return number if math.isfinite(number) else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def timestamp(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return dt.astimezone(timezone.utc).isoformat() if dt.tzinfo else None
    except ValueError:
        return None


@contextmanager
def readonly(path):
    # No Journal constructor: it performs migrations and writes on open.
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    try:
        db.execute('BEGIN')
        yield db
    finally:
        db.close()


def source_time(key, payload):
    result = timestamp(payload.get('run_at'))
    if result:
        return result, 'run_at'
    try:
        raw = key.removeprefix('rf_window_completed:')
        dt = datetime.strptime(raw, '%Y-%m-%d:%H:%M').replace(tzinfo=ZoneInfo('America/New_York'))
        return dt.astimezone(timezone.utc).isoformat(), 'scheduled_window_key'
    except ValueError:
        return None, 'unknown'


def research_observation(root):
    """Read saved research and delivery state without invoking either service."""
    try:
        with readonly(root/'state/reporting.sqlite') as db:
            row=db.execute("SELECT key,status,delivery FROM windows WHERE key GLOB '20??-??-??:??:??' ORDER BY key DESC LIMIT 1").fetchone()
        if not row:
            return {'status':'NO_RECORD'}
        match=re.fullmatch(r'(\d{4}-\d{2}-\d{2}):(\d{2}):(\d{2})',row['key'])
        if not match:
            return {'status':'RECORD_UNVERIFIED'}
        day,hour,minute=match.groups()
        result={'status':row['status'],'window':row['key'],'delivery':row['delivery'],'scope':'HISTORICAL_REPORT_ONLY'}
        path=root/'state/debate'/day/f'{hour}-{minute}'/'result.json'
        if path.is_file():
            envelope=json.loads(path.read_bytes())
            data=envelope['payload']
            fingerprint=hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
            if fingerprint!=envelope['sha256']:
                return dict(result,status='RECORD_UNVERIFIED')
            result.update(status=data['status'],research_signal=data.get('research_signal'),
                          evidence_count=data.get('news_evidence_count'))
        elif row['status']=='ANALYZED':
            result['status']='DEBATE_RECEIPT_MISSING'
        return result
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        return {'status':'NOT_CONNECTED'}


def service_state(root):
    target = f'gui/{os.getuid()}/{LABEL}'
    try:
        result = subprocess.run(['launchctl', 'print', target], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return {'label': LABEL, 'loaded': None, 'state': 'UNAVAILABLE', 'verified': False}
    def field(name):
        match = re.search(r'^\s*' + re.escape(name) + r' = (.+)$', result.stdout, re.M)
        return match.group(1).strip() if match else None
    cwd = field('working directory')
    program = field('program')
    verified = bool(result.returncode == 0 and cwd == str(root.resolve()) and program == str(root / '.venv/bin/python3'))
    return {'label': LABEL, 'loaded': result.returncode == 0, 'verified': verified,
            'state': field('state') if result.returncode == 0 else 'NOT_LOADED',
            'last_exit_code': field('last exit code'), 'runs': numeric(field('runs')),
            'interval_seconds': numeric((field('run interval') or '').split(' ')[0])}


def installed_observation(root, check_path, now):
    """Verify installed bytes before associating a saved check with this Agent.

    This never imports the Agent, opens credentials, calls a broker or recalculates
    a trading signal. Completed daily bars and saved broker trades stay separate.
    """
    result = {'status': 'UNAVAILABLE', 'implementation_verified': False,
              'verified_at': None, 'quotes': [], 'history': None,
              'natural_window': 'NOT_VERIFIED', 'source': 'saved postdeploy read-only check'}
    try:
        config = json.loads((root / 'config/runtime.json').read_text())
        digest = hashlib.sha256()
        agent = root / 'agent'
        for file in sorted(agent.rglob('*.py')):
            if any(part in ('tests_return_first', '__pycache__') for part in file.relative_to(agent).parts):
                continue
            digest.update(str(file.relative_to(agent)).encode())
            digest.update(file.read_bytes())
        actual = digest.hexdigest()
        if config.get('implementation_hash') != actual:
            result['status'] = 'IMPLEMENTATION_MISMATCH'
            return result
        result.update(status='INSTALLED_VERIFIED', implementation_verified=True)
    except (OSError, ValueError, TypeError, AttributeError):
        return result
    try:
        meta = json.loads((root / 'data/manifest.json').read_text())['QQQ']
        raw = (root / 'data/QQQ.csv').read_bytes()
        rows = list(csv.DictReader(raw.decode().splitlines()))
        last = rows[-1]
        dates = [row['Date'] for row in rows]
        close, adjusted = numeric(last['Close']), numeric(last['Adj Close'])
        if (hashlib.sha256(raw).hexdigest() != meta['sha256'] or len(rows) != meta['rows']
                or dates != sorted(set(dates)) or dates[-1] != meta['last']
                or datetime.strptime(dates[-1], '%Y-%m-%d').date() >= now.astimezone(ZoneInfo('America/New_York')).date()
                or close is None or adjusted is None or close <= 0 or adjusted <= 0):
            raise ValueError('history_not_verified')
        result['history'] = {'date': dates[-1], 'close': close, 'adjusted_close': adjusted,
                             'retrieved_at': timestamp(meta.get('retrieved_at')), 'hash_verified': True,
                             'source': 'Agent data/QQQ.csv · manifest SHA-256 verified'}
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        pass
    try:
        check = json.loads(Path(check_path).read_text())
        verified_at = timestamp(check.get('verified_at'))
        if (check.get('status') != 'PASS' or check.get('installed_implementation_hash') != actual
                or check.get('broker_write_calls') != 0 or check.get('telegram_sends') != 0
                or check.get('natural_trading_window') is not False or not verified_at
                or datetime.fromisoformat(verified_at) > now
                or set(check.get('quotes', {})) != {'QQQ', 'SMH', 'TQQQ'}):
            result['status'] = 'SAVED_CHECK_NOT_MATCHED'
            return result
        quotes = []
        for symbol in ('QQQ', 'SMH', 'TQQQ'):
            quote = check['quotes'][symbol]
            price, when = numeric(quote.get('last')), timestamp(quote.get('timestamp'))
            if (quote.get('symbol') != symbol or price is None or price <= 0 or not when
                    or quote.get('source') != 'robinhood_mcp'
                    or quote.get('price_session') not in ('regular', 'non_regular')
                    or datetime.fromisoformat(when) > datetime.fromisoformat(verified_at)):
                raise ValueError('saved_quote_invalid')
            quotes.append({'symbol': symbol, 'last': price, 'timestamp': when,
                           'price_session': quote['price_session'], 'realtime': False,
                           'source': 'robinhood_mcp · saved read-only check'})
        result.update(status='VERIFIED_SAVED_CHECK', verified_at=verified_at, quotes=quotes)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        result['status'] = 'SAVED_CHECK_UNAVAILABLE'
    return result


class Reader:
    def __init__(self, root=DEFAULT_ROOT, probe=service_state, check_path=READONLY_CHECK):
        self.root = Path(root).resolve()
        self.probe = probe
        self._service = None
        self._probed_at = 0
        self.check_path = check_path
        self._installed = None

    def snapshot(self):
        now = datetime.now(timezone.utc)
        if now.timestamp() - self._probed_at >= 15:
            self._service = self.probe(self.root)
            self._installed = installed_observation(self.root, self.check_path, now)
            self._probed_at = now.timestamp()
        result = {'protocol': 'LOCAL_OBSERVER_V1', 'mode': 'LOCAL_READ_ONLY',
                  'observed_at': now.isoformat(), 'transport': 'LOOPBACK_SAME_ORIGIN',
                  'service': self._service, 'cycle': None, 'orders': [], 'notifications': [],
                  'installed_agent': self._installed,
                  'agent_b': research_observation(self.root.parent/'etf-duo-reporter'),
                  'risk': {'status': 'NOT_RECORDED', 'reason': 'No separate validated risk result in this observation.'},
                  'sources': [], 'errors': []}
        policy = {}
        try:
            raw = (self.root / 'agent/etf/policy.json').read_bytes()
            policy = json.loads(raw)
            result['policy'] = {'version': policy.get('version'), 'sha256': hashlib.sha256(raw).hexdigest(),
                                'slow_ma_period': policy.get('slow_ma_period'),
                                'intraday_enabled': policy.get('intraday_enabled'),
                                'tqqq_stop_loss_enabled': policy.get('tqqq_stop_loss_enabled')}
        except (OSError, ValueError):
            result['errors'].append('POLICY_UNAVAILABLE')
        try:
            with readonly(self.root / 'state/v1_state.sqlite') as db:
                row = db.execute("SELECT key,value FROM etf_meta WHERE key LIKE 'rf_window_completed:%' ORDER BY key DESC LIMIT 1").fetchone()
                if row:
                    payload = json.loads(row['value'])
                    at, basis = source_time(row['key'], payload)
                    selected = payload.get('selected')
                    plan = None
                    if isinstance(selected, dict):
                        plan = {k: selected.get(k) for k in ('symbol', 'side', 'reason')}
                        plan.update({k: numeric(selected.get(k)) for k in ('amount', 'quantity', 'price')})
                    values = {k: numeric(payload.get(k)) for k in ('close', 'sma50', 'sma200', 'slow_ma', 'safe_cash', 'net_assets')}
                    age = (now - datetime.fromisoformat(at)).total_seconds() if at else None
                    version_ok = bool(policy and payload.get('version') == policy.get('version'))
                    result['cycle'] = {'key': row['key'], 'as_of': at, 'time_basis': basis,
                                       'fingerprint': hashlib.sha256(row['value'].encode()).hexdigest(),
                                       'age_seconds': age, 'freshness': 'RECENT_RECORD' if age is not None and 0 <= age <= 120 else 'HISTORICAL',
                                       'version': payload.get('version'), 'policy_matches_current': version_ok,
                                       'phase': payload.get('phase'), 'reason': payload.get('reason'),
                                       'signal_date': payload.get('signal_date'), 'slow_ma_period': payload.get('slow_ma_period'),
                                       'cash_basis': payload.get('cash_basis'), 'metrics': values, 'selected': plan,
                                       'execution_count': len(payload.get('executions') or []),
                                       'signal': selected.get('side') if isinstance(selected, dict) else ('WAIT' if str(payload.get('reason', '')).startswith(('WAIT', 'BLOCKED')) else 'N/A'),
                                       'source': 'state/v1_state.sqlite · etf_meta · ' + row['key']}
                rows = db.execute("SELECT i.symbol,i.side,i.amount,i.quantity,i.status,i.created_at, (SELECT MAX(executed_at) FROM etf_fills f WHERE f.intent_id=i.id) AS fill_at, (SELECT SUM(CAST(quantity AS REAL)) FROM etf_fills f WHERE f.intent_id=i.id) AS filled_quantity FROM etf_intents i ORDER BY i.created_at DESC LIMIT 8").fetchall()
                for row in rows:
                    result['orders'].append({'symbol': row['symbol'], 'side': row['side'], 'status': row['status'],
                                             'amount': numeric(row['amount']), 'quantity': numeric(row['quantity']),
                                             'filled_quantity': numeric(row['filled_quantity']),
                                             'created_at': timestamp(row['created_at']), 'fill_at': timestamp(row['fill_at']),
                                             'source': 'state/v1_state.sqlite · etf_intents / etf_fills'})
            result['sources'].append({'path': 'state/v1_state.sqlite', 'access': 'mode=ro; query_only=ON', 'status': 'READ_OK'})
        except (OSError, sqlite3.Error, ValueError, TypeError, AttributeError):
            # A failed transaction never presents a half-read cycle as current.
            result['cycle'] = None
            result['orders'] = []
            result['errors'].append('JOURNAL_UNAVAILABLE_OR_INVALID')
        try:
            with readonly(self.root / 'state/operations.sqlite') as db:
                rows = db.execute('SELECT kind,state,created_at,updated_at,attempts FROM outbox ORDER BY updated_at DESC LIMIT 5').fetchall()
                result['notifications'] = [{'kind': r['kind'], 'status': r['state'], 'as_of': timestamp(r['updated_at']),
                                             'attempts': r['attempts'], 'source': 'state/operations.sqlite · outbox',
                                             'read_status': 'UNKNOWN'} for r in rows]
            result['sources'].append({'path': 'state/operations.sqlite', 'access': 'mode=ro; query_only=ON', 'status': 'READ_OK'})
        except (OSError, sqlite3.Error):
            result['errors'].append('NOTIFICATION_JOURNAL_UNAVAILABLE')
        try:
            halt = json.loads((self.root / 'state/live_execution_state.json').read_text())
            result['controller'] = {'trading_halted': halt.get('trading_halted') if type(halt.get('trading_halted')) is bool else None,
                                    'source': 'state/live_execution_state.json'}
        except (OSError, ValueError):
            result['controller'] = {'trading_halted': None}
        # Only this known, non-private diagnostic is exported. File mtime is not
        # represented as the event's timestamp or proof of a current blocked run.
        result['runtime_event'] = None
        log = self.root / 'logs/scheduler.stdout.log'
        try:
            with log.open('rb') as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 16384))
                lines = f.read().decode('utf-8', errors='replace').splitlines()
            last = json.loads(lines[-1]) if lines else {}
            if last.get('status') == 'BLOCKED' and last.get('reason') == 'ValueError:pending_external_credit_wait':
                result['runtime_event'] = {'status': 'BLOCKED', 'reason': 'pending_external_credit_wait',
                                           'log_updated_at': datetime.fromtimestamp(log.stat().st_mtime, timezone.utc).isoformat(),
                                           'before_verified_repair': bool(self._installed and self._installed['status'] == 'VERIFIED_SAVED_CHECK'
                                               and log.stat().st_mtime < datetime.fromisoformat(self._installed['verified_at']).timestamp()),
                                           'source': 'logs/scheduler.stdout.log · last known diagnostic'}
        except (OSError, ValueError, AttributeError):
            pass
        result['connection'] = 'DEGRADED' if result['errors'] else 'CONNECTED'
        return result
