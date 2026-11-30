"""Chronological funded-account replay of frozen dynamic-universe signals."""
from collections import defaultdict
import json
import math
from pathlib import Path
import numpy as np
import pandas as pd
import exchange_calendars

from datetime import date
import argparse
import gzip
import statistics
from overlays import load_overlays
from returns import performance
from funding import funding_schedule, TIMINGS
from allocation import allocation, MODES
from manager import demand_allowance, transfer_amount
from intraday import trade

HERE=Path(__file__).resolve().parent

def settlement(day,cal):
    n=2 if day<'2024-05-28' else 1;session=day
    while n:
        session=str(cal.next_session(session).date());d=date.fromisoformat(session)
        columbus=d.month==10 and d.weekday()==0 and 8<=d.day<=14
        veterans=d.month==11 and (d.day==11 or (d.day==12 and d.weekday()==0))
        if not columbus and not veterans:n-=1
    return session


class RunArchive:
    def __init__(self, directory):
        directory.mkdir(parents=True)
        self.directory = directory
        self.fills = (directory/'fills-and-reviews.jsonl').open('x', encoding='utf-8')

    def append(self, fill, review):
        self.fills.write(json.dumps(dict(fill=fill, review=review),ensure_ascii=False)+'\n')

    def close(self):
        self.fills.close()


def main():
    parser=argparse.ArgumentParser(description='Offline historical replay')
    parser.add_argument('mode',choices=['size_only','combined'])
    parser.add_argument('--output',type=Path,required=True,help='New output directory')
    parser.add_argument('--monthly',type=int,choices=[100,400],required=True)
    parser.add_argument('--sweep',type=float,choices=[0.,.3],default=0.)
    parser.add_argument('--no-intraday', action='store_true')
    parser.add_argument('--extended',action='store_true')
    parser.add_argument('--staging-input',type=Path)
    parser.add_argument('--quant-slot',type=int,choices=(1,4),required=True)
    parser.add_argument('--t0',action='store_true')
    parser.add_argument('--selective',action='store_true')
    parser.add_argument('--hybrid',choices=('delay','skip','delay-skip'))
    parser.add_argument('--missing-skip',action='store_true')
    parser.add_argument("--funding-mode",choices=MODES,default="fixed25")
    parser.add_argument("--timing",choices=TIMINGS,default="standard")
    parser.add_argument("--exec-window",choices=("open","1000"),default="open",help="R04: open=冻结口径；1000=实盘 10:00 起发单")
    parser.add_argument("--exec-prices",type=Path,help="R04: {day:{figi:{o0930,o1000}}}，同一来源比值")
    parser.add_argument("--noise-bp",type=float,default=0.,help="R04 敏感性：每笔成交价乘以 N(0,σ bp) 的确定性扰动")
    parser.add_argument("--seed",type=int,default=0)
    parser.add_argument("--pause-threshold",type=float,default=.10,help="R11：回撤暂停线，冻结值 0.10")
    parser.add_argument("--day-noise-bp",type=float,default=0.,help="R11：同一交易日所有成交价乘同一个 N(0,σ) 因子")
    parser.add_argument("--stress-lines",default="30,35",help="R11 补充：VIX,VXN 买入暂停线，冻结值 30,35；none=不使用过滤")
    parser.add_argument("--pause-confirm",choices=("single","two_close","avg3"),default="single",help="R11 第二轮：single=冻结规则；two_close=连续两个收盘越线；avg3=最近三个收盘回撤均值越线")
    args=parser.parse_args()
    assert not args.sweep
    assert not args.selective or (not args.t0 and args.no_intraday)
    if args.selective:
        from strategy_b.policy import load_policy
        from strategy_b.signals import signals as regime_signals
        close=pd.read_csv(HERE/'data/QQQ.csv',index_col='Date')['Close']
        states=regime_signals(close,load_policy(HERE/'strategy_b/policy.json')['market'])

    mode,overlay=args.mode,'wait'
    staged=True
    refresh=mode=='combined'
    history=HERE/'data/HISTORY-EXTENDED.json.gz' if args.extended else HERE/'data/history.json.gz'
    if args.staging_input:
        if not args.extended:
            parser.error('staging input requires --extended')
        history=args.staging_input
    with gzip.open(history,'rt',encoding='utf-8') as stream:
        data=json.load(stream)
    frozen,prices,aliases,actions,terminal=(data[k] for k in ('frozen','prices','aliases','actions','terminal'))
    actions=defaultdict(dict,actions)
    signals={'records':data['signals']}
    monthly={x['first']:x for x in signals['records']}
    cal=exchange_calendars.get_calendar('XNYS')
    days=list(cal.sessions_in_range('2018-01-02' if args.extended else '2021-01-04','2026-10-30').strftime('%Y-%m-%d'))
    installment=funding_schedule(days,args.timing)
    quant_funding, month_state = allocation(days, installment, cal, states, args.funding_mode,args.timing)
    calendar=list(cal.sessions_in_range('2016-01-01' if args.extended else '2019-01-01',days[-1]).strftime('%Y-%m-%d'))
    index_by_day={d:i for i,d in enumerate(calendar)}
    _lines=(1e9,1e9) if args.stress_lines=='none' else tuple(float(x) for x in args.stress_lines.split(','))
    stress=load_overlays(HERE,days,cal,*_lines)
    recovery={day:dict(streak=value) for day,value in data['recovery'].items()}
    minute_dir=HERE/'data'
    minute_market={}
    for path in ([] if args.no_intraday else sorted(minute_dir.glob('20??-??-??-*.json'))):
        day=path.stem[:10]
        symbol=path.stem[11:]
        minute_market.setdefault(day,{})[symbol]=json.loads(path.read_text())
    membership={x['year']:{m['figi']:m['symbol'] for m in x['selected']} for x in frozen['schedule']}

    divrows=defaultdict(list)
    for row in data['dividends']:
        divrows[(row.get('ticker'),row.get('ex_dividend_date'))].append(row)
    # Map historical aliases only when share-class identity is unambiguous.
    alias_ids=defaultdict(set)
    for figi,names in aliases.items():
        for name in names:alias_ids[name].add(figi)
    divbook=defaultdict(lambda:defaultdict(list));ambiguities=[]
    for (name,day),rows in divrows.items():
        if name not in alias_ids:continue
        if len(alias_ids[name])!=1:
            ambiguities.append(dict(symbol=name,day=day,reason='SYMBOL_IDENTITY_AMBIGUOUS'));continue
        figi=next(iter(alias_ids[name]));seen=set()
        for x in rows:
            key=(x.get('id'),x.get('cash_amount'),x.get('pay_date'))
            if key in seen:continue
            seen.add(key);divbook[day][figi].append(x)
    # Compare corporate-action source for missing records on dates where holdings exist.
    ca=defaultdict(list)
    for x in actions['cash_dividends'].values():ca[(x.get('symbol'),x.get('ex_date'))].append(x)
    events_by_day=defaultdict(list)
    for kind in ('stock_mergers','stock_and_cash_mergers','cash_mergers','spin_offs','stock_dividends','unit_splits','reorganizations','worthless_removals'):
        for event in actions[kind].values():
            symbol=event.get('acquiree_symbol',event.get('source_symbol',event.get('symbol')))
            day=event.get('effective_date',event.get('ex_date',event.get('process_date')))
            events_by_day[day].append((kind,event['id'],symbol))
    terms={x['acquiree_symbol']:x for x in terminal if x.get('currency')=='USD'}
    monthly_last={x['month']:x for x in signals['records']}
    primary='ANNUAL100_MOM5';records=signals['records']
    exec_data=json.loads(args.exec_prices.read_text()) if args.exec_prices else {}
    if args.exec_window=='1000' and not exec_data:
        parser.error('1000 window requires --exec-prices')
    exec_missing=[]
    import hashlib, random as _random
    def day_noise(day):
        if not args.day_noise_bp: return 1.
        h=int(hashlib.sha256(f'day|{args.seed}|{day}'.encode()).hexdigest()[:16],16)
        return 1.+_random.Random(h).gauss(0.,args.day_noise_bp/1e4)
    def noise(day,figi):
        if not args.noise_bp: return day_noise(day)
        h=int(hashlib.sha256(f'{args.seed}|{day}|{figi}'.encode()).hexdigest()[:16],16)
        return (1.+_random.Random(h).gauss(0.,args.noise_bp/1e4))*day_noise(day)
    def xr(day,figi):
        """执行价相对开盘的比值；缺数据时记录并退回开盘（禁止静默）。"""
        if args.exec_window=='open':
            return noise(day,figi)
        row=exec_data.get(day,{}).get(figi)
        target=row.get('o_exec',row.get('o1000')) if row else None
        if not row or not row.get('o0930') or not target:
            exec_missing.append((day,figi)); return noise(day,figi)
        return target/row['o0930']*noise(day,figi)
    a=RunArchive(args.output)
    cases={};closed=0
    try:
      for bps in (10,50):
        cash=0.;positions={};marks={};pending=[];receivables=[];curve=[];fills=[];risk=[];targets={};paused=False;pause_i=None;cycle_peak=1.;unit=1.;previous_nav=0.;month=None;income=0.;stage=1.;resume_i=None;basket=[];status='COMPLETE';issue=None
        paid_out=realized=0.
        intraday_fills=[]
        missing_sessions=[]
        contributions=0.; execution_counts=defaultdict(int); added_by_month=defaultdict(float)
        exec_missing.clear()
        ratios=[]
        for i,day in enumerate(days):
            deposit=quant_funding.get(day,0.)
            sweep=0.
            demand_added=0.
            if deposit and args.sweep:
                cumulative_profit=max(0.,min(realized,previous_nav+paid_out-contributions))
                sweep=math.floor(min(cash,max(0.,args.sweep*cumulative_profit-paid_out))*100)/100
                cash-=sweep
                paid_out+=sweep
            contributions+=deposit
            cash+=deposit
            offset=index_by_day[day]
            prior=calendar[offset-1]
            settled_sales=paid_dividends=dividends_earned=merger_cash=t0_open_credit=0.
            for pool in (pending,receivables):
                for x in list(pool):
                    if x['release'] and x['release']<=day:
                        cash+=x['amount']
                        if pool is pending: settled_sales+=x['amount']
                        else: paid_dividends+=x['amount']
                        pool.remove(x)
            for figi,p in list(positions.items()):
                names=aliases[figi];matching=[]
                matching.extend(divbook[day].get(figi,[]))
                for s in names:
                    if (s,day) in ca:
                        if len(alias_ids[s])!=1:issue=dict(day=day,figi=figi,reason='DIVIDEND_IDENTITY_AMBIGUOUS',symbol=s);break
                if issue:break
                seen=set()
                for d in matching:
                    if d.get('id') in seen:continue
                    seen.add(d.get('id'))
                    if d.get('currency')!='USD' or d.get('split_adjusted_cash_amount') is None or not d.get('pay_date'):
                        issue=dict(day=day,figi=figi,reason='DIVIDEND_PAYMENT_UNVERIFIED');break
                    amount=p['qty']*d['split_adjusted_cash_amount'];income+=amount;dividends_earned+=amount
                    receivables.append(dict(amount=amount,release=d['pay_date']))
                if issue:break
                if any((s,day) in ca for s in names) and not matching:
                    issue=dict(day=day,figi=figi,reason='DIVIDEND_RECORD_MISSING');break
                merger = terms.get('CERN') if figi=='BBG001S5PNR8' else None
                if merger and day==merger['effective_date']:
                    old=prices[figi]
                    rate=merger['rate']*old['split'][prior]['c']/old['raw'][prior]['c']
                    amount=p['qty']*rate;merger_cash+=amount
                    release=settlement(day,cal)
                    receivables.append(dict(amount=amount,release=release))
                    risk.append(dict(day=day,event='CASH_MERGER',figi=figi,quantity=p['qty'],amount=amount,release=release,release_assumption='T+2 proxy',source='https://www.sec.gov/Archives/edgar/data/804753/000119312522169841/d223229d8k.htm'))
                    del positions[figi];targets.pop(figi,None)
                    continue
                for kind, event_id, symbol in events_by_day.get(day, ()):
                    if symbol in names:
                        issue=dict(day=day,figi=figi,reason='CORPORATE_ACTION_REQUIRES_POSITION_CONVERSION',kind=kind,action_id=event_id)
                        break
                if issue:break
                if day not in prices[figi]['split']:
                    issue=dict(day=day,figi=figi,reason='HELD_SECURITY_PRICE_OR_CORPORATE_ACTION_MISSING',symbols=sorted(names));break
                marks[figi]=prices[figi]['split'][day]['o']
            if issue:status='BLOCKED_DATA';break
            def nav():return cash+sum(x['amount'] for x in pending+receivables)+sum(p['qty']*marks[s] for s,p in positions.items())
            resumed=False
            stage_changed=False
            if paused and i-pause_i>=20 and not positions and not pending and not receivables and recovery[day]['streak']>=5:
                paused=False;cycle_peak=unit;resumed=True;stage=.5;resume_i=i;risk.append(dict(day=day,event='RESUME',nav=nav()))
            if not paused and not resumed and stage<1 and recovery[day]['streak']>=5:
                next_stage = .75 if stage==.5 and i-resume_i>=5 else 1. if stage==.75 and i-resume_i>=10 else stage
                if next_stage>stage:
                    stage=next_stage;stage_changed=True
                    risk.append(dict(day=day,event='STAGE_UP',fraction=stage,nav=nav()))
            if paused:targets={}
            elif day in monthly or resumed or (stage_changed and (staged or refresh)) or month!=day[:7]:
                row=monthly.get(day)
                if stage_changed and not refresh and month==day[:7] and row is None:
                    selections=[x for x in basket if x['figi'] in targets]
                elif row is None:
                    # Compute a fresh signal on recovery day from prior completed session.
                    from signals import features,choose
                    previous=calendar[:offset]
                    cohort=next(x for x in frozen['schedule'] if x['year']==day[:4])
                    vectors=[]
                    for member in cohort['selected']:
                        f,_=features(prices[member['figi']],previous,prior)
                        vectors.append(dict(member,features=f or {}))
                    selections=choose(vectors,'MOM5')
                else:selections=row['selections'][primary]
                basket=selections
                selected=[x['figi'] for x in selections]
                history=calendar[max(0,offset-64):offset]
                if selected:
                    if any(any(d not in prices[s]['split'] for d in history) for s in selected):issue=dict(day=day,reason='RISK_HISTORY_INCOMPLETE');status='BLOCKED_DATA';break
                    series=pd.DataFrame({s:[prices[s]['split'][d]['c'] for d in history] for s in selected}).pct_change().dropna()
                    weights=np.array([x['weight'] for x in selections]);vol=math.sqrt(max(0,float(weights@((series.cov()*252).to_numpy())@weights)))
                    scale=min(1.,.25/vol) if vol else 1.
                else:scale=0.
                equity=nav();targets={}
                for x in selections:
                    s=x['figi']
                    if day not in prices[s]['split']:issue=dict(day=day,figi=s,reason='ENTRY_QUOTE_MISSING');status='BLOCKED_DATA';break
                    targets[s]=math.floor(equity*x['weight']*scale*(stage if staged else 1.)/(prices[s]['split'][day]['o']*(1+bps/10000))*1e6)/1e6
                month=day[:7]
            if issue:break
            # Missing November signal is an explicit end point, not an invented decision.
            if day.startswith('2026-11') and month!='2026-11' and not paused:
                issue=dict(day=day,reason='NOVEMBER_SIGNAL_NOT_ARCHIVED');status='BLOCKED_DATA';break
            for s in list(positions):
                history=prices[s]['split'];expected=calendar[max(0,offset-200):offset]
                if len(expected)==200 and all(x in history for x in expected) and history[prior]['c']<sum(history[x]['c'] for x in expected)/200:targets.pop(s,None)
            todays_sales=[]
            for s in sorted(list(positions)):
                p=positions[s];q=max(0,p['qty']-targets.get(s,0.))
                if q<1e-8:continue
                price=prices[s]['split'][day]['o']*xr(day,s)*(1-bps/10000);amount=q*price
                if amount<1 and q<p['qty']-1e-8:continue
                basis=p['cost']*q/p['qty'];p['qty']-=q;p['cost']-=basis
                if p['qty']<1e-8:del positions[s]
                realized+=amount-basis
                event=dict(case=f'{bps}bps',side='SELL',day=day,figi=s,quantity=q,price=price,notional=amount,pnl=amount-basis,reason='PAUSE' if paused else 'REBALANCE_OR_TREND')
                a.append(event,dict(result='PROFIT' if event['pnl']>0 else 'LOSS',reflection='历史模拟卖出，记录成本与收益；不自动更改策略。',automatic_rule_changes=False));closed+=1;fills.append(event)
                if args.t0:
                    cash+=amount
                    t0_open_credit+=amount
                else:
                    sale=dict(amount=amount,release=settlement(day,cal))
                    pending.append(sale)
                    todays_sales.append(sale)
            intraday_credit=intraday_debit=0.
            authorized=[]
            provisional=0.
            if not paused and not (day in stress and overlay=='wait'):
                needed={s:max(0,q-positions.get(s,{}).get('qty',0)) for s,q in targets.items()}
                total=sum(q*prices[s]['split'][day]['o']*(xr(day,s) if q>0 else 1.)*(1+bps/10000) for s,q in needed.items()) 
                if args.selective and total>cash and states[prior].state=='STRONG_BULL':
                    provisional=min((total-cash), .25*sum(s['amount'] for s in todays_sales))
                    cash+=provisional
                fraction=min(1,cash/total) if total else 0
                if day in stress and overlay=='half':fraction*=.5
                for s,q in sorted(needed.items()):
                    opened=prices[s]['split'][day]['o']
                    price=opened*(xr(day,s) if q>0 else 1.)*(1+bps/10000)
                    q=math.floor(q*fraction*1e6)/1e6
                    budget=q*price
                    if args.exec_window=='1000' and budget>=1:
                        # 实盘：缺口 ≤−7% 不买；其余在 10:00 后按当时价买入，不再有 09:32 延后。
                        prior_close=prices[s]['split'].get(prior,{}).get('c')
                        if not prior_close:raise ValueError('unverified_gap')
                        if opened/prior_close-1<=-.07:
                            execution_counts['skip']+=1
                            continue
                    if args.hybrid and budget>=1 and args.exec_window=='open':
                        prior_close=prices[s]['split'].get(prior,{}).get('c')
                        if not prior_close:raise ValueError('unverified_gap')
                        gap=opened/prior_close-1
                        if gap<=-.07 and args.hybrid in ('skip','delay-skip'):
                            execution_counts['skip']+=1
                            continue
                        if -.07<gap<=-.03 and args.hybrid in ('delay','delay-skip'):
                            from hybrid import delayed_ratio
                            symbol=membership[day[:4]].get(s)
                            ratio=delayed_ratio(HERE.parent/'eight-year-minute-backfill-20261121',day,symbol,opened,prices[s]['raw'].get(day,{}).get('o'))
                            if ratio is not None:
                                price*=ratio
                                q=math.floor(budget/price*1e6)/1e6
                                execution_counts['delay']+=1
                            else:
                                execution_counts['missing_minutes_open_fallback']+=1
                                if args.missing_skip:
                                    continue
                    amount=q*price
                    if amount<1:continue
                    p=positions.setdefault(s,dict(qty=0.,cost=0.));p['qty']+=q;p['cost']+=amount;cash-=amount;marks[s]=prices[s]['split'][day]['o']
                    event=dict(case=f'{bps}bps',side='BUY',day=day,figi=s,quantity=q,price=price,notional=amount,signal_through=prior)
                    a.append(event,dict(result='OPEN_OR_ADD',reflection='根据信号与已结算现金模拟建仓，损益待后续核算。',automatic_rule_changes=False));fills.append(event)
                    authorized.append(s)
            if provisional:
                # Credit only what buy fills actually consumed. The rest settles normally.
                used=max(0.,provisional-cash)
                assert used<=provisional
                cash-=provisional-used
                t0_open_credit=used
                if used:
                    total_proceeds=sum(s['amount'] for s in todays_sales)
                    for sale in todays_sales:
                        sale['amount']-=used*sale['amount']/total_proceeds
            # On tranche two or three, keep the first $100 with core. Consider only
            # the unmet part of eligible normal opening orders. No borrowing or sweep reversal.
            month_key=day[:7]
            allowance=demand_allowance(args.funding_mode,month_state[month_key],installment.get(day),added_by_month[month_key])
            if allowance and not paused and not (day in stress and overlay=='wait'):
                remaining={}
                has_delayed_order=False
                for symbol,target in sorted(targets.items()):
                    history=prices[symbol]['split']
                    if prior not in history or day not in history:
                        continue
                    opened=history[day]['o']
                    gap=opened/history[prior]['c']-1
                    unfunded=max(0.,target-positions.get(symbol,{}).get('qty',0.))
                    price=opened*(xr(day,symbol) if unfunded>0 else 1.)*(1+bps/10000)
                    if -.07<gap<=-.03 and (unfunded*price>=1 or symbol in authorized):
                        has_delayed_order=True
                    if gap>-.03 and unfunded*price>=1:
                        remaining[symbol]=(unfunded,price)
                demand=sum(q*price for q,price in remaining.values())
                shortage=min(allowance,max(0.,demand-cash))
                offered=math.floor(shortage*100)/100
                if offered>=1 and not has_delayed_order:
                    fraction=min(1.,(cash+offered)/demand)
                    orders=[]
                    for symbol,(qty,price) in remaining.items():
                        quantity=math.floor(qty*fraction*1e6)/1e6
                        amount=quantity*price
                        if amount>=1:
                            orders.append((symbol,quantity,price,amount))
                    spent=sum(x[3] for x in orders)
                    demand_added=math.ceil(max(0.,spent-cash)*100-1e-8)/100
                    assert 0<=demand_added<=offered+1e-8
                    if demand_added:
                        added_by_month[month_key]+=demand_added
                        deposit+=demand_added
                        contributions+=demand_added
                        cash+=demand_added
                        for symbol,quantity,price,amount in orders:
                            position=positions.setdefault(symbol,dict(qty=0.,cost=0.))
                            position['qty']+=quantity
                            position['cost']+=amount
                            cash-=amount
                            event=dict(case=f'{bps}bps',side='BUY',day=day,figi=symbol,quantity=quantity,
                                       price=price,notional=amount,signal_through=prior,reason='DEMAND_TOP_UP')
                            a.append(event,dict(result='OPEN_OR_ADD',reflection='已合格开盘买单的资金缺口，使用本日实际入金。',automatic_rule_changes=False))
                            fills.append(event)
            for s in positions:marks[s]=prices[s]['split'][day]['c']
            if authorized and not args.no_intraday:
                selected=[membership[day[:4]][s] for s in authorized]
                minute=minute_market.get(day,{})
                if not all(minute.get(s,{}).get('valid') for s in selected):
                    missing_sessions.append(day)
                else:
                    limit=cash*.20/len(selected)
                    for symbol in selected:
                        match=trade(minute[symbol]['bars'],limit,bps/10000,True)
                        if match is None or match['buy']*match['quantity']<1:
                            continue
                        debit=match['buy']*match['quantity']
                        assert debit<=cash
                        cash-=debit
                        intraday_debit+=debit
                        if args.t0:
                            intraday_credit+=debit+match['pnl']
                        else:
                            pending.append(dict(amount=debit+match['pnl'],release=settlement(day,cal)))
                        intraday_fills.append(dict(day=day,symbol=symbol,budget=limit,**match))
            cash+=intraday_credit
            assert cash>=-1e-8
            if installment.get(day)==1:
                sweep=transfer_amount(args.funding_mode,month_state[day[:7]],cash,t0_open_credit)
                cash-=sweep
                assert cash>=-1e-8
            equity=nav()
            unit*=(equity+sweep)/(previous_nav+deposit) if previous_nav+deposit else 1.
            previous_nav=equity
            cycle_peak=max(cycle_peak,unit)
            if not paused:
                ratios.append(unit/cycle_peak)
                line=1-args.pause_threshold
                if args.pause_confirm=='single': hit=ratios[-1]<=line
                elif args.pause_confirm=='two_close': hit=len(ratios)>=2 and ratios[-1]<=line and ratios[-2]<=line
                else: hit=len(ratios)>=3 and sum(ratios[-3:])/3<=line
                if hit:paused=True;pause_i=i;ratios=[];risk.append(dict(day=day,event='PAUSE',nav=equity))
            curve.append(dict(day=day,deposit=deposit,demand_added=demand_added,sweep=sweep,settled_sales=settled_sales,t0_open_credit=t0_open_credit,intraday_credit=intraday_credit,intraday_debit=intraday_debit,paid_receivables=paid_dividends,dividends_earned=dividends_earned,merger_cash=merger_cash,nav=equity,cash=cash,pending_sales=sum(x['amount'] for x in pending),dividend_receivable=sum(x['amount'] for x in receivables),positions=len(positions),paused=paused,unit=unit,cycle_peak=cycle_peak))
        cases[str(bps)]=dict(status=status,issue=issue,through=curve[-1]['day'] if curve else None,curve=curve,fills=fills,risk_events=risk,dividend_income=income,final_positions=positions,
                            metrics=None,execution_counts=dict(execution_counts),intraday_fills=intraday_fills,missing_minute_buy_sessions=missing_sessions,
                            exec_window=args.exec_window,exec_missing=sorted(set(map(tuple,exec_missing))))
        print(json.dumps(dict(bps=bps,status=status,issue=issue,through=cases[str(bps)]['through'])),flush=True)
      result=dict(overlay=overlay,mode=mode,stress_days=stress,status='COMPLETE' if all(v['status']=='COMPLETE' for v in cases.values()) else 'INCOMPLETE_DATA',cases=cases,
                  assumptions=['daily close 10% pause, next open exit','0.25 estimated volatility budget','settled cash','25% is estimated risk not guarantee','no tax or interest'],
                  broker_calls=0,orders=0,production_changes=0,automation_changes=0)
      (a.directory/'RESULT.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
      if result['status']!='COMPLETE':
          raise SystemExit(1)
    finally:a.close()


if __name__=='__main__':main()
