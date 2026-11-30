"""Only entry points: preflight, accept, scheduled Shadow, weekly report, status."""
import argparse,fcntl,json,os,resource,signal,sys,time,sqlite3
from pathlib import Path
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'frozen'))
from common import atomic,digest,encode,read,sha,utcnow,verify,STATE

class ShadowDeadline(BaseException):
    """Bypass provider-level except Exception handlers at the wall deadline."""
    pass

def boundary():
    """Deny original/account file access and all non-public HTTP operations."""
    for key in list(os.environ):
        if any(word in key.upper() for word in ('TOKEN','SECRET','PASSWORD','API_KEY')):os.environ.pop(key)
    for key in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','VECLIB_MAXIMUM_THREADS','NUMEXPR_NUM_THREADS'):os.environ[key]='1'
    os.environ['PYTHONDONTWRITEBYTECODE']='1';sys.dont_write_bytecode=True
    allowed_read=[ROOT,Path(sys.base_prefix).resolve(),Path(sys.prefix).resolve(),Path('/opt/homebrew'),Path('/System/Library'),Path('/usr/lib'),Path('/etc'),Path('/private/etc'),Path('/dev'),Path('/Library/Keychains'),Path('/System/Library/Keychains')]
    # Dependency sharing is read-only; broker modules are absent from this tree.
    dependency=ROOT.parents[1]/'production/etf-return-first/.venv/lib'
    allowed_read.append(dependency)
    import zoneinfo
    allowed_read.extend(Path(p).resolve() for p in zoneinfo.TZPATH)
    def audit(name,args):
        if name=='open':
            path,mode,flags=args
            if isinstance(path,int):return
            p=Path(path).resolve();writing=isinstance(mode,str) and any(x in mode for x in 'wax+') or isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC)
            if writing and not p.is_relative_to(ROOT):raise PermissionError('shadow_external_write_denied')
            if not writing and not any(p==q or p.is_relative_to(q) for q in allowed_read):raise PermissionError('shadow_external_read_denied')
        if name=='sqlite3.connect' and args[0]!=':memory:' and not Path(args[0]).resolve().is_relative_to(ROOT):raise PermissionError('shadow_external_database_denied')
        if name in ('os.remove','os.rmdir','os.mkdir','os.rename'):
            paths=args[:2] if name=='os.rename' else args[:1]
            if any(not Path(p).resolve().is_relative_to(ROOT) for p in paths):raise PermissionError('shadow_external_mutation_denied')
        if name in ('socket.connect','socket.bind','socket.sendto','socket.getaddrinfo'):
            import common
            if not common.NETWORK_ALLOWED:raise PermissionError('shadow_raw_network_denied')
        if name=='urllib.Request':
            from urllib.parse import urlparse
            from feeds import HOSTS
            url,_,_,method=args
            if method not in (None,'GET') or urlparse(url).scheme!='https' or urlparse(url).hostname not in set.union(*HOSTS.values()):raise PermissionError('shadow_network_write_or_host_denied')
        if name=='subprocess.Popen':
            argv=args[1]
            if not isinstance(argv,list) or len(argv)!=5 or Path(argv[0]).resolve()!=Path(sys.executable).resolve() or argv[1]!='-B' or argv[2]!=str(ROOT/'runtime/worker.py') or argv[3] not in ('A','B') or not Path(argv[4]).resolve().is_relative_to(ROOT):raise PermissionError('shadow_process_denied')
        if name in ('os.system','os.posix_spawn'):raise PermissionError('shadow_shell_denied')
    sys.addaudithook(audit)

def watch_memory():
    # macOS RSS rlimits are advisory. Stop this Shadow process if its measured
    # peak crosses the budget; no continuous system daemon or process polling.
    import threading
    def monitor():
        while True:
            if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss>384*1024**2:
                atomic(STATE/'last-error.json',dict(at=utcnow(),status='BLOCKED',reason='shadow_memory_budget_exceeded',real_orders=0))
                os._exit(75)
            time.sleep(.5)
    threading.Thread(target=monitor,daemon=True,name='shadow-memory-guard').start()

from intraday_store import connect,recorded,append,checkpoint,latest,log
P=read(ROOT/'protocol.json')

def slot_at(now):
    from etf.calendar import scheduled
    return scheduled(now)

def require_authorization(now):
    raise ValueError('v321_development_only_no_shadow_authorization')


def observe(db,state,now):
    from etf.calendar import ET,previous_session,exchange
    from feeds import MarketOnly,b_input
    from daily_market import obtain
    from intraday_analysis import inputs,seal_pair
    from intraday_accounts import prepare,simulate
    from quality import inspect
    slot=slot_at(now)
    if slot is None:return dict(status='OUTSIDE_INTRADAY_WINDOW',real_orders=0)
    day=now.astimezone(ET).date().isoformat();key=day+':'+slot
    if recorded(db,key):return dict(status='ALREADY_RECORDED',key=key,GET_attempts=0)
    if (state/'review-hold.json').exists():raise ValueError('persistent_data_review_hold')
    incomplete=db.execute('SELECT c.key FROM claims c LEFT JOIN observations o ON c.key=o.key WHERE o.key IS NULL').fetchone()
    if incomplete:raise ValueError('incomplete_claim_requires_review:'+incomplete[0])
    earlier=[day+':'+s for s in P['slots_et'] if s<slot]
    missing=[k for k in earlier if recorded(db,k) is None]
    if missing:
        atomic(state/'review-hold.json',dict(at=utcnow(),reason='MISSED_INTRADAY_WINDOW',missing=missing));raise ValueError('missed_intraday_window_no_backfill')
    prior=latest(db)
    if prior and prior['day']<day:
        previous_close=recorded(db,prior['day']+':16:20')
        if previous_close is None or previous_close['status']!='CLOSE_RECONCILED':raise ValueError('previous_close_missing_requires_review')
    # Persist claim before I/O. A process crash never causes replay with later data.
    db.execute('INSERT INTO claims VALUES(?,?)',(key,utcnow()));db.commit()
    result=dict(status='BLOCKED',key=key,at=utcnow(),real_orders=0);pair=None
    try:
        net=MarketOnly(db,day);market=obtain(state,day,net);b=b_input(state,day,net)
        cutoff=utcnow();a,bi=inputs(market,b['input'],day)
        if slot_at(datetime.now(timezone.utc))!=slot:raise ValueError('window_expired_before_analysis')
        pair=seal_pair(a,bi,state,key,observed_cutoff=cutoff,current_signal=market['current_signal'],previous=prior.get('previous_decision') if prior else None)
        quality=inspect(dict(bi,date=day),pair['b'],state/'B/raw')
        from acquisition import acquire
        deadline=min(datetime.fromisoformat(day+'T'+slot).replace(tzinfo=ET)+__import__('datetime').timedelta(seconds=P['window_seconds']),exchange().session_close(day).to_pydatetime())
        acquisition=acquire(net,state/'execution-quotes'/key.replace(':','-'),sealed_at=pair['sealed_at'],window_end=deadline.isoformat(),protocol=P)
        if acquisition['status']!='PASS':raise ValueError('all_execution_quotes_rejected:'+acquisition['reason'])
        quote=acquisition['quote'];errors=[r['validation_rejection'] for r in acquisition['requests'] if 'validation_rejection' in r]
        observed=utcnow()
        if slot_at(datetime.fromisoformat(observed))!=slot:raise ValueError('window_expired_before_account_commit')
        accounts=prepare(prior,day,pair['decision'],market['session_actions']);paper=simulate(accounts,pair,quote,observed_at=observed)
        if not prior or prior['day']!=day:
            # Keep start-of-session account basis for descriptive cashflow-neutral EOD returns.
            paper['state']['opening_accounts']=prior['accounts'] if prior else None
        result.update(status='INTRADAY_OBSERVED',analysis=pair,quality=quality,quote=quote,quote_rejections=errors,trades=paper['trades'],rejections=paper['rejections'],curves=paper['curves'],input_hashes=dict(a=digest(a),b=digest(bi)),actual_observed_at=observed)
        with db:
            checkpoint(db,key,paper['state']);append(db,key,result)
        return result
    except (Exception,ShadowDeadline) as e:
        result.update(reason=str(e)[:200],error_type=type(e).__name__,analysis=pair)
        with db:append(db,key,result)
        return result

def reconcile(db,state,now):
    from etf.calendar import ET,exchange,is_session
    from feeds import MarketOnly
    from daily_market import obtain
    from intraday_accounts import mark
    day=now.astimezone(ET).date().isoformat();key=day+':16:20'
    if not is_session(day):return dict(status='MARKET_CLOSED')
    if now<exchange().session_close(day).to_pydatetime()+__import__('datetime').timedelta(minutes=15):return dict(status='BEFORE_FINAL_CLOSE')
    if recorded(db,key):return dict(status='CLOSE_ALREADY_RECORDED',GET_attempts=0)
    state_accounts=latest(db)
    if not state_accounts or state_accounts['day']!=day:
        atomic(state/'review-hold.json',dict(at=utcnow(),reason='NO_VALID_CURRENT_DAY_ACCOUNT'))
        return dict(status='BLOCKED_NO_CURRENT_DAY_ACCOUNT',day=day)
    required=[day+':'+s for s in P['slots_et'] if datetime.fromisoformat(day+'T'+s).replace(tzinfo=ET)<exchange().session_close(day).to_pydatetime()]
    missing=[k for k in required if recorded(db,k) is None]
    if missing:
        atomic(state/'review-hold.json',dict(at=utcnow(),reason='MISSING_INTRADAY_OBSERVATIONS',missing=missing));raise ValueError('missing_intraday_observations_no_backfill')
    market=obtain(state,day,MarketOnly(db,day),closing=True)
    if market['session_actions']!=state_accounts['session_actions']:
        atomic(state/'review-hold.json',dict(at=utcnow(),reason='CORPORATE_ACTION_CHANGED_AFTER_DECISION'));raise ValueError('corporate_action_changed_after_decision')
    close={s:rows[-1]['close'] for s,rows in market['bars'].items()};rows={};old_close=state_accounts.get('last_close')
    observations=[recorded(db,k) for k in required];funded=sum(x['amount'] for x in state_accounts['funding'] if x['day']==day)
    for model,p in state_accounts['accounts'].items():
        row=mark(p,close);trades=[t for o in observations for t in o.get('trades',[]) if t['model']==model]
        opening={s:r[-1]['open'] for s,r in market['bars'].items()}
        from paper import nav
        opening_nav=nav(state_accounts['opening_accounts'][model],opening) if state_accounts.get('opening_accounts') else P['starting_capital']
        prevnav=old_close[model]['nav'] if old_close else P['starting_capital']
        # First row reports real modeled first-day costs; report does not silently discard it.
        ret=opening_nav/prevnav*row['nav']/(opening_nav+funded)-1 if old_close else row['nav']/P['starting_capital']-1
        row.update(date=day,flow=funded,cost=sum(t['fee']+t['slippage_cost'] for t in trades),tax=sum(t['tax_estimate'] for t in trades)+state_accounts['dividend_taxes'][model],turnover=sum(t['amount'] for t in trades),daily_return=ret)
        rows[model]=row
    state_accounts['last_close']=rows
    result=dict(status='CLOSE_RECONCILED',day=day,at=utcnow(),curves=rows,observation_statuses={o['key']:o['status'] for o in observations},produced_new_decision=False,simulated_trades=0,real_orders=0)
    with db:checkpoint(db,key,state_accounts);append(db,key,result)
    return result

def validate_data(db,state,now):
    from etf.calendar import ET
    from feeds import MarketOnly,b_input
    from daily_market import obtain
    from intraday_analysis import inputs,seal_pair
    from quality import inspect
    day=now.astimezone(ET).date().isoformat();net=MarketOnly(db,day);market=obtain(state,day,net);b=b_input(state,day,net);cutoff=utcnow();a,bi=inputs(market,b['input'],day)
    pair=seal_pair(a,bi,state/'validation-only',day+':readiness-'+utcnow().replace(':','-'),observed_cutoff=cutoff,current_signal=market['current_signal'])
    result=dict(at=utcnow(),mode='VALIDATION_ONLY_NOT_FORWARD_DECISION',observation_session=day,release_hash=sha(ROOT/'release-manifest.json') if (ROOT/'release-manifest.json').exists() else None,signal_reference_session=a['date'],quality=inspect(dict(bi,date=day),pair['b'],state/'B/raw'),source_health=b['health'],independent_seals=dict(sealed_at=pair['sealed_at'],completion_receipts=pair['completion_receipts']),forward_observations=0,simulated_trades=0,real_orders=0)
    atomic(ROOT/'outputs/data-validation.json',result);return result

def quote_probe(db,state,now):
    from etf.calendar import is_session,exchange,ET
    from quotes import keys
    from feeds import MarketOnly
    day=now.astimezone(ET).date().isoformat();reasons=[]
    opened=is_session(day) and exchange().session_open(day).to_pydatetime()<=now<exchange().session_close(day).to_pydatetime()
    if not opened:reasons.append('REGULAR_MARKET_CLOSED_NO_INTRADAY_ACCEPTANCE')
    try:keys()
    except ValueError as e:reasons.append(str(e))
    result=dict(at=utcnow(),status='FAIL',critical_failures=reasons,market_open=bool(opened),feed=P['quote_feed'],qualified_symbols=[],real_orders=0)
    if not reasons:
        try:
            from acquisition import acquire
            seal=utcnow();observed=acquire(MarketOnly(db,day),state/'quote-acceptance'/seal.replace(':','-'),sealed_at=seal,window_end=exchange().session_close(day).to_pydatetime().isoformat(),protocol=P)
            result['acquisition']=observed
            if observed['status']=='PASS':result.update(at=utcnow(),status='PASS',critical_failures=[],qualified_symbols=sorted(observed['quote']['symbols']),quote=observed['quote'],source_package=observed['source_package'])
            else:result['critical_failures']=['BOUNDED_ACQUISITION_FAILED:'+observed['reason']]
        except Exception as e:
            result.update(at=utcnow(),critical_failures=['LIVE_QUOTE_READ_OR_VALIDATION_FAILED:'+type(e).__name__])
    result['release_hash']=sha(ROOT/'release-manifest.json') if (ROOT/'release-manifest.json').exists() else None
    atomic(ROOT/'outputs/quotes-live-acceptance.json',result);return result

def phase1():
    from acceptance import assess
    result=assess();atomic(ROOT/'outputs/phase1-acceptance.json',result);return result

def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['verify','validate-data','probe-quotes','accept','scheduled','intraday','close','report','status']);args=parser.parse_args()
    os.umask(0o077);STATE.mkdir(parents=True,exist_ok=True,mode=0o700)
    with (STATE/'run.lock').open('w') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print(json.dumps(dict(status='BUSY_SKIP')));return
        start=time.monotonic();cpu=time.process_time();resource.setrlimit(resource.RLIMIT_CPU,(40,45));signal.signal(signal.SIGALRM,lambda *_:(_ for _ in ()).throw(ShadowDeadline('wall_budget_exceeded')));signal.alarm(P['budget']['wall_seconds'])
        db=connect(STATE);boundary();watch_memory();now=datetime.now(timezone.utc);exit_code=0
        try:
            frozen=verify()
            if args.command=='verify':
                from acceptance import safety
                result=safety()
            elif args.command=='validate-data':result=validate_data(db,STATE,now)
            elif args.command=='probe-quotes':result=quote_probe(db,STATE,now)
            elif args.command=='accept':result=phase1();exit_code=0 if result['status']=='PASS' else 1
            elif args.command in ('scheduled','intraday','close'):
                require_authorization(now)
                from etf.calendar import ET
                local=now.astimezone(ET);close_slot=local.replace(hour=16,minute=20,second=0,microsecond=0)
                if args.command=='close' or args.command=='scheduled' and 0<=(local-close_slot).total_seconds()<P['window_seconds']:result=reconcile(db,STATE,now)
                else:result=observe(db,STATE,now)
            elif args.command=='report':
                from report import build
                result=build(db,STATE)
            else:result=dict(status='CANDIDATE_NOT_AUTHORIZED' if not (ROOT/'config/shadow-authorization.json').exists() else 'AUTHORIZED',freeze_hash=frozen)
            log(db,args.command,result);print(json.dumps(result,ensure_ascii=False))
        except (Exception,ShadowDeadline) as e:
            result=dict(status='BLOCKED',at=utcnow(),reason=str(e)[:200],error_type=type(e).__name__,real_orders=0);log(db,'BLOCKED',result);print(json.dumps(result));exit_code=1
        finally:
            signal.alarm(0);memory=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss;child=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
            child_cpu=resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime+resource.getrusage(resource.RUSAGE_CHILDREN).ru_stime
            own_cpu=time.process_time()-cpu
            record=dict(at=utcnow(),command=args.command,wall_seconds=round(time.monotonic()-start,3),cpu_seconds=round(own_cpu,3),child_cpu_seconds=round(child_cpu,3),peak_rss_bytes=memory,child_peak_rss_bytes=child,budget_pass=memory+child<P['budget']['rss_bytes'] and own_cpu+child_cpu<P['budget']['cpu_seconds'],llm_calls=0,real_orders=0)
            if not record['budget_pass']:atomic(STATE/'review-hold.json',dict(at=utcnow(),reason='resource_budget_exceeded'))
            atomic(STATE/'resources.json',record);log(db,'resources',record);db.close()
        raise SystemExit(exit_code)

if __name__=='__main__':main()
