"""Read the Anchor account, including non-core equities, through native Robinhood MCP."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from time import sleep
from urllib.error import HTTPError
from uuid import UUID

import exchange_calendars

from etf.broker import Broker, NativeAdapter
from etf.funds import PortfolioValuationMismatch
from etf.recovery import retry_read
from qqq_mcp_adapter import MCPAdapter

from anchor_oauth import refresh_rejected
from paper_forward import CORE, CORE_SELL_PERMITS, authorize_equity_side, fresh, identity, shares, timestamp
from trade_window import OutsideQuantWindow, quant_window_open


READ_TOOLS = frozenset({
    'get_accounts', 'get_equity_positions', 'get_equity_orders', 'get_equity_quotes',
    'get_portfolio', 'get_option_orders', 'get_trade_approval_setting', 'get_trade_approvals', 'get_equity_historicals',
})


class AnchorReadTransport:
    def __init__(self, transport, recover_auth=None):
        self.transport = transport
        self.calls = []
        self.recover_auth = recover_auth
        self.auth_failed = False

    def call_tool(self, name, params):
        if name not in READ_TOOLS:
            raise PermissionError('anchor_read_only:' + name)
        self.calls.append(name)
        return self._read('call_tool', name, params)

    def list_tools(self):
        return self._read('list_tools')

    def _read(self, method, *args):
        if self.auth_failed:
            raise RuntimeError('robinhood_local_authorization_unavailable')
        try:
            return getattr(self.transport, method)(*args)
        except HTTPError as exc:
            if exc.code != 401 or self.recover_auth is None:
                raise
        try:
            self.transport = self.recover_auth()
            return getattr(self.transport, method)(*args)
        except Exception as exc:
            self.auth_failed = True
            status = exc.code if isinstance(exc, HTTPError) else type(exc).__name__
            raise RuntimeError(f'robinhood_local_authorization_recovery_failed:{status}') from None


class AnchorNativeAdapter(NativeAdapter):
    ALLOWED_MCP_TOOLS = READ_TOOLS

    def _call_tool(self, name, params, retries=0, timeout_seconds=55):
        if name not in READ_TOOLS:
            raise PermissionError('anchor_read_only:' + name)
        return MCPAdapter._call_tool(self, name, params, retries=0, timeout_seconds=timeout_seconds)

    def __init__(self, workspace, credential_config):
        self._oauth_token = None
        self._rejected_token = None
        super().__init__(workspace, credential_config, live=False)
        self._read_oauth_token = self._oauth_token
        self.transport = AnchorReadTransport(self.transport.transport, self._recover_read_auth)

    def _codex_mcp_oauth_token(self, url):
        if self._rejected_token is None:
            self._oauth_token = super()._codex_mcp_oauth_token(url)
        else:
            self._oauth_token = refresh_rejected(self.credential_config, self.server_name, url, self._rejected_token)
        return self._oauth_token

    def _recover_read_auth(self):
        if self._read_oauth_token is None:
            raise RuntimeError('robinhood_local_authorization_not_managed')
        self._rejected_token = self._read_oauth_token
        self._oauth_token = None
        try:
            transport = self._build_direct_transport()
            if self._oauth_token is None:
                raise RuntimeError('robinhood_local_authorization_not_managed')
            self._read_oauth_token = self._oauth_token
        finally:
            self._rejected_token = None
        self.runtime_tools = None
        self._mcp_session_generation += 1
        return transport

    def reconnect_read(self):
        previous = self.transport
        self._oauth_token = None
        self.transport = AnchorReadTransport(self._build_direct_transport(), self._recover_read_auth)
        self._read_oauth_token = self._oauth_token
        self.transport.calls = previous.calls
        self.runtime_tools = None
        self._mcp_session_generation += 1

    def bind_order_writer(self, expected_account_hash):
        """Called by the appointed execution runner after a separate live acceptance."""
        return NativeOrderWriter(self._build_direct_transport(), expected_account_hash, self._unwrap_mcp_result)


class NativeOrderWriter:
    def __init__(self, transport, expected_account_hash, unpack, *, now=lambda: datetime.now(timezone.utc)):
        self.transport = transport
        self.expected_account_hash = expected_account_hash
        self.unpack = unpack
        self.now = now

    def __call__(self, tool, params):
        if tool not in ('review_equity_order', 'place_equity_order'):
            raise PermissionError('unsupported_order_tool')
        if sha256(identity(params.get('account_number')).encode()).hexdigest() != self.expected_account_hash:
            raise PermissionError('wrong_order_account')
        side = params['side'].upper()
        symbol = params['symbol']
        authorize_equity_side(symbol, side, core_sell_ok=(symbol, params.get('quantity')) in CORE_SELL_PERMITS)
        if symbol != symbol.strip().upper() or (params['type'], params['market_hours'], params['time_in_force']) != (
                'market', 'regular_hours', 'gfd'):
            raise ValueError('unsupported_order_shape')
        sizing = 'dollar_amount' if side == 'BUY' else 'quantity'
        expected = {'account_number', 'symbol', 'side', 'type', 'market_hours', 'time_in_force', sizing}
        if tool == 'place_equity_order':
            expected.add('ref_id')
        if set(params) != expected or params['side'] != side.lower():
            raise ValueError('unsupported_order_fields')
        if side == 'BUY' and shares(params[sizing]) < 1 or shares(params[sizing]) <= 0:
            raise ValueError('invalid_order_sizing')
        if tool == 'place_equity_order' and str(UUID(params['ref_id'])) != params['ref_id']:
            raise ValueError('invalid_order_reference')
        if symbol not in CORE and not quant_window_open(self.now(), exchange_calendars.get_calendar('XNYS')):
            raise OutsideQuantWindow()
        # No application-level retry. A timeout is reconciled using ref_id.
        return self.unpack(self.transport.call_tool(tool, params))


# 订单只读最近 120 天（Robinhood 的 GTC 订单 90 天后自动失效，更早的订单不可能再成交或改变状态）。
RECENT_ORDER_DAYS = 120


class AnchorBroker(Broker):
    """Reuse native pagination and envelope parsing with Anchor's broader symbol scope."""

    def recent_collection(self, name, field, *, days=RECENT_ORDER_DAYS, now=None):
        """Read newest-first order pages and stop once a page reaches orders older than the window.
        If the broker ever returns rows that are not newest-first, keep reading everything (old behaviour)."""
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
        rows, cursor, seen, ordered, last = [], None, set(), True, None
        for _ in range(100):
            page = self.call(name, dict(account_number=self.account, **({'cursor': cursor} if cursor else {})))['data']
            if not isinstance(page.get(field), list):
                raise ValueError('collection_incomplete:' + field)
            batch = page[field]
            try:
                stamps = [timestamp(r['created_at']) for r in batch]
            except (KeyError, TypeError, ValueError):
                stamps, ordered = [], False
            if any(a < b for a, b in zip(stamps, stamps[1:])) or (stamps and last is not None and stamps[0] > last):
                ordered = False
            if stamps:
                last = stamps[-1]
            rows += batch
            cursor = page.get('next')
            if not cursor:
                return rows
            if ordered and stamps and stamps[-1] < cutoff:
                return rows
            if cursor in seen:
                raise ValueError('pagination_loop')
            seen.add(cursor)
        raise ValueError('pagination_incomplete')

    def read(self, symbols=()):
        for delay in (1, 2, None):
            try:
                return retry_read(lambda: self._read_anchor(symbols), reconnect=self.adapter.reconnect_read)
            except PortfolioValuationMismatch:
                if delay is None:
                    raise
                sleep(delay)

    def read_close(self):
        """Use settled funds and broker fills; completed SIP bars supply closing marks separately."""
        return retry_read(lambda: self._read_anchor((), closing=True), reconnect=self.adapter.reconnect_read)

    def _read_anchor(self, symbols, *, closing=False):
        started = datetime.now(timezone.utc)
        accounts = self.call('get_accounts', {})['data']['accounts']
        eligible = [a for a in accounts if a.get('state') == 'active' and a.get('agentic_allowed') is True
                    and sha256(str(a.get('account_number')).encode()).hexdigest() == self.expected_account_hash]
        if len(eligible) != 1:
            raise ValueError('authorized_agentic_account_not_unique')
        account = eligible[0]
        self.account = account['account_number']
        positions = position_map(self.collection('get_equity_positions', 'positions'))
        orders = self.recent_collection('get_equity_orders', 'orders')
        try:
            option_orders = self.recent_collection('get_option_orders', 'orders')
        except Exception:
            # Only needed to explain the user's own option trades; without it such a gap still blocks.
            option_orders = None
        approvals = self.collection('get_trade_approvals', 'approvals')
        setting = self.call('get_trade_approval_setting', {'account_number': self.account})['data']['setting']
        if type(setting.get('human_must_approve_trades')) is not bool:
            raise ValueError('approval_setting_unverified')
        portfolio = self.call('get_portfolio', {'account_number': self.account})['data']
        if closing:
            if option_orders is None:
                raise ValueError('close_option_order_history_unavailable')
            funds = cash_components(account, portfolio)
            confirm = self.call('get_portfolio', {'account_number': self.account})['data']
            if (funds != cash_components(account, confirm)
                    or portfolio.get('external_cash_events') != confirm.get('external_cash_events')):
                raise ValueError('close_account_cash_changed_during_read')
            fresh(started, datetime.now(timezone.utc))
            active = [a for a in approvals if a.get('status', a.get('state')) not in (
                'approved', 'rejected', 'expired', 'cancelled', 'canceled')]
            return dict(as_of=started.isoformat(), account_hash=self.expected_account_hash,
                        positions=positions, orders=orders, option_orders=option_orders,
                        complete_orders=True, pending_approvals=active,
                        funds={key: str(value) for key, value in funds.items()},
                        external_cash_events=portfolio.get('external_cash_events'))
        wanted = sorted(set(symbols) | positions.keys() | CORE)
        quotes = {}
        for i in range(0, len(wanted), 25):
            batch = wanted[i:i + 25]
            data = self.call('get_equity_quotes', {'symbols': batch})
            candidates = self.adapter._extract_quote_candidates(data)
            for symbol in batch:
                payload = candidates.get(symbol) or self.adapter._extract_symbol_payload(data, symbol)
                quotes[symbol] = self.adapter._normalize_quote(symbol, payload)
        now = datetime.now(timezone.utc)
        fresh(started, now)
        for symbol in wanted:
            verify_quote(quotes[symbol], now)
        equity = sum((shares(pos['quantity']) * shares(quotes[symbol]['last'])
                      for symbol, pos in positions.items()), Decimal(0))
        portfolio, funds = adjacent_portfolio(
            account, portfolio, equity,
            lambda: self.call('get_portfolio', {'account_number':self.account})['data'])
        fresh(started, datetime.now(timezone.utc))
        for symbol in wanted:
            verify_quote(quotes[symbol], datetime.now(timezone.utc))
        active = [a for a in approvals if a.get('status', a.get('state')) not in (
            'approved', 'rejected', 'expired', 'cancelled', 'canceled')]
        return dict(as_of=started.isoformat(), account_hash=self.expected_account_hash,
                    positions=positions, orders=orders, option_orders=option_orders,
                    complete_orders=True, pending_approvals=active,
                    approval_enabled=setting['human_must_approve_trades'], quotes=quotes,
                    funds={key: str(value) for key, value in funds.items()},
                    external_cash_events=portfolio.get('external_cash_events'))


def adjacent_portfolio(account, before, equity, reread):
    """Pair the same quote batch with an adjacent portfolio mark if funds are identical."""
    funds = cash_components(account, before)
    difference = abs(equity + funds['cash'] + funds['outside_value'] - shares(before['total_value']))
    if difference <= Decimal('.25'):
        return before, funds
    after = reread()
    confirmed_funds = cash_components(account, after)
    if confirmed_funds != funds or after.get('external_cash_events') != before.get('external_cash_events'):
        raise PortfolioValuationMismatch(difference)
    difference = abs(equity + confirmed_funds['cash'] + confirmed_funds['outside_value'] - shares(after['total_value']))
    if difference > Decimal('.25'):
        raise PortfolioValuationMismatch(difference)
    return after, confirmed_funds


def position_map(rows):
    positions = {}
    for row in rows:
        symbol = identity(row.get('symbol'))
        quantity = shares(row['quantity'])
        if not quantity:
            continue
        if symbol in positions or symbol != symbol.strip().upper():
            raise ValueError('position_symbol_invalid_or_duplicate')
        sellable = shares(row['shares_available_for_sells'])
        if sellable > quantity:
            raise ValueError('position_sellable_exceeds_quantity')
        positions[symbol] = dict(quantity=str(quantity), sellable=str(sellable))
    return positions


def verify_quote(row, now):
    if (row.get('source') not in ('broker_mcp', 'robinhood_mcp') or row.get('is_realtime') is not True
            or row.get('is_stale') is not False):
        raise ValueError('quote_not_realtime')
    fresh(timestamp(row['timestamp']), now)
    bid, ask, last = (shares(row[key]) for key in ('bid', 'ask', 'last'))
    if not 0 < bid <= ask or not last or (ask - bid) / last > Decimal('0.02'):
        raise ValueError('quote_spread_invalid')


def cash_components(account, portfolio):
    if portfolio.get('currency') != 'USD' or any(shares(portfolio[k]) for k in (
            'futures_value', 'event_contracts_value', 'crypto_value',
            'mutual_funds_value', 'fixed_income_value')):
        raise ValueError('account_has_unsupported_assets')
    # The user's own long options are tolerated as an OUTSIDE holding; short options are not.
    options = Decimal(str(portfolio.get('options_value') or '0'))
    if not options.is_finite() or options < 0:
        raise ValueError('account_has_short_options')
    if account.get('type') != 'limited_margin' or account.get('agentic_allowed') is not True:
        raise ValueError('no_borrowing_capability_unverified')
    if portfolio.get('margin_used') is not None and shares(portfolio['margin_used']):
        raise ValueError('margin_in_use')
    if shares(portfolio['pending_deposits']):
        raise ValueError('pending_external_credit_wait')
    cash = shares(portfolio['cash'])
    unsettled = shares(account['unsettled_funds'])
    buying_power = shares(portfolio['buying_power']['unleveraged_buying_power'])
    settled = max(Decimal(0), cash - unsettled)
    available = max(Decimal(0), min(settled, buying_power) - Decimal('0.25'))
    return dict(cash=cash, unsettled=unsettled, unleveraged=buying_power, safe_settled_cash=available,
                outside_value=options)
