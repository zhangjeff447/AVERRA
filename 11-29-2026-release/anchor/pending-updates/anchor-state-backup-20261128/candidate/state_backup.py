"""每个交易日收盘后，把 Anchor 的状态数据库和日志备份到外置盘（只读本地状态；不碰券商）。

- 时机：当天收盘检查点（risk_checkpoints 有当天记录）写好之后；若检查点迟迟没有，收盘 90 分钟后也备份。
- 内容：state 目录下全部 *.sqlite（用 SQLite 在线备份接口，保证一致）+ cycles.jsonl、session-frame.json、
  enabled、health 等小文件（gzip）。每份 SQLite 备份后做 integrity_check。
- 目标：<EXTERNAL_DRIVE>/Agent-Backups/anchor-state/<日期>/；外置盘没挂载时不报错、下一轮重试，并写 backup-status.json。
- 保留最近 120 个日期目录，更早的自动删除（只删符合日期格式的目录）。
"""
from contextlib import closing
from datetime import date, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sqlite3

import exchange_calendars

from paper_forward import ET

TARGET = Path('<EXTERNAL_DRIVE>/Agent-Backups/anchor-state')
KEEP_DAYS = 120
FILES = ('cycles.jsonl', 'session-frame.json', 'enabled', 'preflight.json', 'deployment.json',
         'manual-notification-health.json', 'close-failure.json')
DAY_DIR = re.compile(r'\d{4}-\d{2}-\d{2}')


def _ready(state, day, now, cal):
    close = cal.session_close(day)
    if now < close + timedelta(minutes=20):
        return False
    risk = state / 'risk.sqlite'
    if risk.is_file():
        with closing(sqlite3.connect(f'file:{risk}?mode=ro', uri=True)) as db:
            has_table = db.execute("SELECT 1 FROM sqlite_master WHERE name='risk_checkpoints'").fetchone()
            if has_table and db.execute('SELECT 1 FROM risk_checkpoints WHERE session=?', (day,)).fetchone():
                return True
    return now >= close + timedelta(minutes=90)


def _backup_sqlite(source, dest):
    with closing(sqlite3.connect(f'file:{source}?mode=ro', uri=True)) as src, closing(sqlite3.connect(dest)) as dst:
        src.backup(dst)
        if dst.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('backup_integrity_failed:' + source.name)


def prune(target, today, keep=KEEP_DAYS):
    cutoff = (date.fromisoformat(today) - timedelta(days=keep)).isoformat()
    removed = []
    for child in sorted(target.iterdir()):
        if child.is_dir() and DAY_DIR.fullmatch(child.name) and child.name < cutoff:
            shutil.rmtree(child)
            removed.append(child.name)
    return removed


def capture(state, now, write, *, target=TARGET):
    if now.utcoffset() is None:
        raise ValueError('timezone_required')
    day = now.astimezone(ET).date().isoformat()
    cal = exchange_calendars.get_calendar('XNYS')
    if not cal.is_session(day):
        return
    marker = state / f'backup-{day}.json'
    if marker.exists() or not _ready(state, day, now, cal):
        return
    if not target.parent.parent.is_dir():          # <EXTERNAL_DRIVE> 未挂载
        write(state / 'backup-status.json', dict(day=day, status='TARGET_MISSING', checked_at=now.isoformat()))
        return
    dest = target / day
    work = target / f'.{day}.partial'
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    digests = {}
    for db in sorted(state.glob('*.sqlite')):
        _backup_sqlite(db, work / db.name)
        digests[db.name] = sha256((work / db.name).read_bytes()).hexdigest()
    for name in FILES:
        src = state / name
        if src.is_file():
            data = src.read_bytes()
            with gzip.open(work / (name + '.gz'), 'wb') as out:
                out.write(data)
            digests[name] = sha256(data).hexdigest()
    (work / 'MANIFEST.json').write_text(json.dumps(dict(day=day, files=digests), indent=2))
    if dest.exists():
        shutil.rmtree(dest)
    work.rename(dest)
    removed = prune(target, day)
    result = dict(day=day, status='OK', target=str(dest), files=len(digests), pruned=removed, checked_at=now.isoformat())
    write(marker, result)
    write(state / 'backup-status.json', result)
