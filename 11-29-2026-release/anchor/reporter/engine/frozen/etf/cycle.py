"""Return-first SMA50/200 policy; live execution is a separate guarded layer."""
from decimal import Decimal,ROUND_DOWN
from pathlib import Path
import json
SYMBOLS=('SMH','QQQ','TQQQ');CORE=('SMH','QQQ')
POLICY=json.loads(Path(__file__).with_name('policy.json').read_text())
def money(value):
 if value is None or isinstance(value,bool):raise ValueError('money_missing')
 d=Decimal(str(value))
 if not d.is_finite() or d<0:raise ValueError('money_invalid')
 return d
def down(value):return value.quantize(Decimal('.01'),rounding=ROUND_DOWN)
def authorize_order(symbol,side):
 if not (symbol in CORE and side=='BUY' or symbol=='TQQQ' and side in ('BUY','SELL')):raise ValueError('order_policy_violation')
def action_key(day,order):return ':'.join((day,order['symbol'],order['side'],order['reason']))
def plan(snapshot,signal,journal,*,now,exclude_intent=None):
 from .reference_planner import preview
 from .calendar import funding_session
 day=now.astimezone(__import__('zoneinfo').ZoneInfo('America/New_York')).date().isoformat()
 rotation=min(money(snapshot['safe_cash']),journal.rotation_available(day))
 example=dict(date=day,quantities=snapshot['quantities'],prices={s:snapshot['quotes'][s]['last'] for s in SYMBOLS},
  net_assets=snapshot['net_assets'],settled_cash=snapshot['cash_for_weight'],safe_cash=snapshot['safe_cash'],settled_rotation=str(rotation),
  unsettled_sales='0',dividend_receivable='0',unresolved_orders=False,own_settled_cash_verified=True)
 result=preview(example,signal,weekly_funding_session=funding_session(day),bps=0)
 selected=None
 for candidate in result['orders']:
  candidate=dict(candidate,policy_version=POLICY['version']);candidate['price']=snapshot['quotes'][candidate['symbol']]['bid' if candidate['side']=='SELL' else 'ask'];key=action_key(day,candidate)
  if journal.action_used(key,exclude_intent=exclude_intent):continue
  candidate['decision_id']=key
  if candidate['side']=='SELL':
   q=money(candidate['quantity']).quantize(Decimal('.000001'),rounding=ROUND_DOWN)
   if q<=0:continue
   candidate['quantity']=str(q)
   candidate['amount']=str(down(q*money(snapshot['quotes']['TQQQ']['bid'])))
   if money(candidate['amount'])<money(POLICY['broker_minimum']):continue
  else:
   candidate['amount']=str(down(money(candidate['amount'])))
   candidate['rotation_amount']=candidate['amount'] if candidate['reason']=='FULL_TQQQ_PROCEEDS_TO_CORE' else '0'
  selected=candidate;break
 return dict(version=POLICY['version'],phase='ATTACK' if result['signal']=='BUY_OR_HOLD' else 'DEFENSIVE',selected=selected,
  reason=selected['reason'] if selected else 'WAIT_POLICY_OR_SESSION_USED',safe_cash=snapshot['safe_cash'],net_assets=snapshot['net_assets'],
  signal_date=signal['date'],sma50=signal['sma50'],sma200=signal['sma200'])
