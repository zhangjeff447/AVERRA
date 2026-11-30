"""Prepare the year-end install: live daily_inputs.py + the new year's SHA, and the validated roster file.

Run after build_roster.py --year <Y> wrote frozen-<Y>-roster.json next to this file:
  production/etf-return-first/.venv/bin/python3 -B work/anchor-annual-universe-20261128/add_roster.py --year 2027
Output: roster-<Y>/candidate/{daily_inputs.py, frozen-<Y>-roster.json} (then run verify.py --stage roster --year <Y>,
install.py --stage roster --year <Y>). Never edits the live directory.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
LIVE = HERE.parent / 'quant-anchor-live-20261124'
sys.path.insert(0, str(HERE))


def add_year(source, year, digest):
    """Insert '<year>': '<digest>' into the ROSTER_SHAS dict (exactly once)."""
    if not re.fullmatch(r'20\d\d', year) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('bad_year_or_digest')
    head = 'ROSTER_SHAS = {\n'
    if source.count(head) != 1:
        raise ValueError('roster_table_missing_install_stage_code_first')
    start = source.index(head) + len(head); end = source.index('}\n', start)
    table = source[start:end]
    if f"'{year}':" in table:
        raise ValueError('year_already_present')
    return source[:end] + f"    '{year}': '{digest}',\n" + source[end:]


def main():
    from build_roster import validate_roster
    ap = argparse.ArgumentParser(); ap.add_argument('--year', required=True); a = ap.parse_args()
    roster = HERE / f'frozen-{a.year}-roster.json'
    text = roster.read_text()
    validate_roster(text, a.year)
    digest = sha256(text.encode()).hexdigest()
    out = HERE / f'roster-{a.year}' / 'candidate'
    out.mkdir(parents=True, exist_ok=False)
    (out / 'daily_inputs.py').write_text(add_year((LIVE / 'daily_inputs.py').read_text(), a.year, digest))
    (out / roster.name).write_text(text)
    print(dict(year=a.year, roster_sha256=digest, candidate=str(out)))


if __name__ == '__main__':
    main()
