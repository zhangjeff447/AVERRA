"""One explicit read-only probe. No analyst/account/decision execution."""
import argparse,os,sys,json,resource,signal,time,types
from pathlib import Path
from datetime import datetime,timezone,timedelta
os.umask(0o077);sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'runtime'),str(ROOT/'frozen')]
from common import verify,read,sha,utcnow
from etf.calendar import ET,exchange,is_session
from acquisition import acquire
import quotes
from feeds import MarketOnly

class ProbeDeadline(BaseException):pass

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--day',required=True);parser.add_argument('--slot',required=True,choices=['10:05','12:30','15:30']);args=parser.parse_args()
    state=ROOT/'state/read-only-acceptance';state.mkdir(parents=True,exist_ok=True,mode=0o700)
    folder=state/(args.day+'-'+args.slot.replace(':','-'))
    try:folder.mkdir(mode=0o700)
    except FileExistsError:
        print(json.dumps(dict(status='ALREADY_CLAIMED_NO_REPLAY',GET_attempts=0,real_orders=0)));return
    start=time.monotonic();cpu=time.process_time();headers={};db=None
    result=dict(status='FAIL',day=args.day,slot_et=args.slot,started_at=utcnow(),mode='READ_ONLY_VALIDATION_ONLY',real_orders=0,broker_paper_orders=0,trading_endpoint_calls=0,formal_simulated_trades=0,forward_account_writes=0)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0));resource.setrlimit(resource.RLIMIT_CPU,(40,45))
    def alarm(*_):raise ProbeDeadline()
    signal.signal(signal.SIGALRM,alarm);signal.alarm(90)
    try:
        now=datetime.now(timezone.utc);slot=datetime.fromisoformat(args.day+'T'+args.slot).replace(tzinfo=ET)
        if now.astimezone(ET).date().isoformat()!=args.day or not 0<=(now-slot).total_seconds()<300:
            result.update(status='MISSED',reason='outside_original_probe_window');return
        if not is_session(args.day) or not exchange().session_open(args.day).to_pydatetime()<=now<exchange().session_close(args.day).to_pydatetime():
            result['reason']='market_closed';return
        verify();result['release_hash']=sha(ROOT/'release-manifest.json')
        ready=read(ROOT/'outputs/development-readiness.json')
        if ready.get('status')!='PASS' or ready['release_hash']!=result['release_hash'] or any(not (ROOT/'outputs'/n).resolve().is_relative_to((ROOT/'outputs').resolve()) or sha(ROOT/'outputs'/n)!=h for n,h in ready['evidence_sha256'].items()):
            result['reason']='offline_or_safety_gate_missing';return
        source=ROOT.with_name('etf-dual-shadow-v3.2-candidate')
        private=source/'config/market-data.env'
        if private.is_symlink():raise ValueError('credential_reference_symlink_denied')
        # A one-shot local credential bridge; no secret is copied to disk. The
        # candidate's own keys() policy and config remain unchanged.
        local_loader=types.FunctionType(quotes.keys.__code__,dict(quotes.keys.__globals__,ROOT=source))
        headers=local_loader()
        from run import boundary,watch_memory
        boundary();watch_memory()
        from intraday_store import connect
        db=connect(folder/'network-only');network=MarketOnly(db,args.day)
        seal=utcnow();result['probe_sealed_at']=seal;result['seal_scope']='quote readiness cutoff, not an Agent A/B forward decision'
        result['timestamp_provenance']='Alpaca event t and exchange codes; independent participant/SIP timestamps and clock calibration not established'
        observed=acquire(network,folder/'acquisition',sealed_at=seal,window_end=min(slot+timedelta(seconds=300),exchange().session_close(args.day).to_pydatetime()).isoformat(),protocol=read(ROOT/'protocol.json'),credential_loader=lambda:dict(headers))
        result.update(status=observed['status'],acquisition=observed,GET_attempts=observed['GET_attempts']);verify()
    except (Exception,ProbeDeadline) as exc:
        result.update(status='FAIL',error_type=type(exc).__name__,reason='read_only_probe_rejected')
    finally:
        headers.clear();signal.alarm(0)
        if db is not None:db.close()
        result.update(completed_at=utcnow(),wall_seconds=round(time.monotonic()-start,6),cpu_seconds=round(time.process_time()-cpu,6),peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        result['resource_budget_pass']=result['wall_seconds']<=90 and result['cpu_seconds']<=40 and result['peak_rss_bytes']<=384*1024**2
        if not result['resource_budget_pass']:result.update(status='FAIL',reason='resource_budget_exceeded')
        with (folder/'result.json').open('x') as out:json.dump(result,out,indent=2,allow_nan=False)
        (folder/'result.json').chmod(0o400)
        print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
