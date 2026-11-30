"""Read-only dry run of the monthly selection with real Alpaca data (no broker, no orders, no live edits).

  --stage code               : candidate daily_inputs, cutoff 2026-10-30, year 2026 → must equal the live November basket
                               (ADI, AMGN, CRWD, MRK, TXN); also prints how long the monthly download takes.
  --stage roster --year 2027 : roster-2027/candidate, cutoff 2026-12-31 → January 2027 basket preview + exclusions.
Run from the project root with production/etf-return-first/.venv/bin/python3 -B.
"""
import argparse, json, shutil, sys, tempfile, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIVE = HERE.parent / 'quant-anchor-live-20261124'
ap = argparse.ArgumentParser(); ap.add_argument('--stage', choices=('code', 'roster'), default='code'); ap.add_argument('--year')
a = ap.parse_args()
with tempfile.TemporaryDirectory(dir=HERE.parent, prefix='anchor-annual-dryrun-') as tmp:
    tmp = Path(tmp)
    shutil.copytree(LIVE, tmp, dirs_exist_ok=True, ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(HERE / 'candidate', tmp, dirs_exist_ok=True)
    if a.stage == 'roster':
        shutil.copytree(HERE / f'roster-{a.year}' / 'candidate', tmp, dirs_exist_ok=True)
    sys.path.insert(0, str(LIVE.parents[1] / 'production/etf-return-first/agent'))
    sys.path.insert(0, str(tmp))
    import exchange_calendars
    import daily_inputs as di
    cal = exchange_calendars.get_calendar('XNYS')
    cutoff, year = ('2026-10-30', '2026') if a.stage == 'code' else (
        cal.date_to_session(f'{int(a.year) - 1}-12-31', direction='previous').date().isoformat(), a.year)
    t0 = time.monotonic()
    out = di.monthly_rollover(cutoff, year, cal)
    took = round(time.monotonic() - t0, 1)
    picked = [r['symbol'] for r in out['selected']]
    result = dict(stage=a.stage, cutoff=cutoff, year=year, selected=picked, exclusions=out['roster_exclusions'], seconds=took)
    if a.stage == 'code':
        result['matches_live_november'] = sorted(picked) == ['ADI', 'AMGN', 'CRWD', 'MRK', 'TXN']
    (HERE / f'dryrun-{a.stage}{"-" + a.year if a.year else ""}.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
