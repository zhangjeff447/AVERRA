"""Read-only public data -> independent analysts -> sealed review. No simulations."""
import argparse
import json
import resource
import signal
import sys
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'runtime'), str(ROOT/'frozen'), str(ROOT/'conclusion_review')]
from common import verify, database, atomic, read, utcnow
from intraday_analysis import inputs
from feeds import MarketOnly, b_input
from daily_market import obtain
from pipeline import run as analyze
sys.path.insert(0,str(ROOT.parent))
from report_calendar import scheduled


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--day',required=True);parser.add_argument('--slot',required=True)
    parser.add_argument('--preflight',action='store_true')
    args=parser.parse_args()
    now=datetime.now(timezone.utc)
    today=now.astimezone(__import__('zoneinfo').ZoneInfo('America/New_York')).date().isoformat()
    if args.preflight:
        if args.slot!='PREFLIGHT' or args.day!=today:raise ValueError('invalid_installation_preflight')
    elif scheduled(now)!=args.slot or today!=args.day:
        raise ValueError('outside_authorized_analysis_window')
    verify()
    # No keys are needed for the free public-data routes. Existing broker modules
    # and production paths are outside this engine's runtime read/write boundary.
    from run import boundary, watch_memory
    boundary();watch_memory()
    resource.setrlimit(resource.RLIMIT_CPU,(40,45))
    def deadline(*unused):raise TimeoutError('analysis_wall_deadline')
    signal.signal(signal.SIGALRM,deadline);signal.alarm(90)
    state=ROOT/'state';db=database(state)
    try:
        network=MarketOnly(db,args.day)
        market=obtain(state,args.day,network)
        b=b_input(state,args.day,network)
        a,bi=inputs(market,b['input'],args.day)
        cutoff=utcnow();key=args.day+':'+args.slot
        package=dict(a=a,b=bi,current_signal=market['current_signal'],slot_key=key,
            observed_cutoff=cutoff,b_source_date=args.day,b_raw_root=str(state/'B'),source_context=b.get('context',{}),
            run_kind='INSTALLATION_PREFLIGHT_NOT_NATURAL_WINDOW' if args.preflight else 'SCHEDULED_PUBLIC_DATA_ANALYSIS_ONLY_PRIOR_COMPLETED_SESSION')
        latest=state/'latest-review-pointer.json'
        previous=read(Path(read(latest)['path'])) if latest.exists() else None
        output=state/'analysis'/args.day/args.slot.replace(':','-')
        result=analyze(ROOT,package,output,previous)
        atomic(latest,dict(path=str(output/'conclusion-review.json'),at=utcnow()))
        print(json.dumps(dict(status='ANALYZED',pair=str(output/'sealed-pair.json'),review=str(output/'conclusion-review.json'),
            day=args.day,slot=args.slot,data_date=a['date'],network_attempts=db.execute('SELECT COALESCE(sum(n),0) FROM network WHERE day=?',(args.day,)).fetchone()[0])))
    finally:
        db.close();signal.alarm(0)


if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps(dict(status='ANALYSIS_FAILED',error_type=type(error).__name__)))
        raise SystemExit(1)
