"""收盘后状态备份：时机、一致性、外置盘未挂载、只备份一次、按天数清理。"""
from datetime import datetime
import gzip
import json
import sqlite3

from paper_forward import ET
import state_backup as sb


def write(path, value):
    path.write_text(json.dumps(value))


def make_state(tmp_path, checkpoint_day=None):
    state = tmp_path / 'state'; state.mkdir()
    with sqlite3.connect(state / 'risk.sqlite') as db:
        db.execute('CREATE TABLE risk_checkpoints (session TEXT PRIMARY KEY, payload TEXT)')
        if checkpoint_day:
            db.execute('INSERT INTO risk_checkpoints VALUES (?, ?)', (checkpoint_day, '{}'))
    with sqlite3.connect(state / 'journal.sqlite') as db:
        db.execute('CREATE TABLE native_intents (ref TEXT PRIMARY KEY, state TEXT)')
        db.execute("INSERT INTO native_intents VALUES ('a', 'FILLED')")
    (state / 'cycles.jsonl').write_text('{"tick": "x"}\n')
    (state / 'enabled').write_text('release')
    vol = tmp_path / 'vol'; vol.mkdir()
    return state, vol / 'Agent-Backups' / 'anchor-state'


def at(text):
    return datetime.fromisoformat(text)


def test_waits_for_close_and_checkpoint_then_backs_up_once(tmp_path):
    state, target = make_state(tmp_path)
    sb.capture(state, at('2026-12-01T16:10:00-05:00'), write, target=target)   # 收盘 20 分钟内
    sb.capture(state, at('2026-12-01T16:40:00-05:00'), write, target=target)   # 无当天检查点、未到 90 分钟
    assert not (state / 'backup-2026-12-01.json').exists()
    with sqlite3.connect(state / 'risk.sqlite') as db:
        db.execute("INSERT INTO risk_checkpoints VALUES ('2026-12-01', '{}')")
    sb.capture(state, at('2026-12-01T16:41:00-05:00'), write, target=target)
    marker = json.loads((state / 'backup-2026-12-01.json').read_text())
    assert marker['status'] == 'OK' and marker['files'] == 4
    dest = target / '2026-12-01'
    with sqlite3.connect(dest / 'journal.sqlite') as db:
        assert db.execute('SELECT state FROM native_intents').fetchone() == ('FILLED',)
    assert gzip.open(dest / 'cycles.jsonl.gz').read() == b'{"tick": "x"}\n'
    manifest = json.loads((dest / 'MANIFEST.json').read_text())
    assert set(manifest['files']) == {'journal.sqlite', 'risk.sqlite', 'cycles.jsonl', 'enabled'}
    (state / 'cycles.jsonl').write_text('changed\n')
    sb.capture(state, at('2026-12-01T18:00:00-05:00'), write, target=target)   # 当天只备份一次
    assert gzip.open(dest / 'cycles.jsonl.gz').read() == b'{"tick": "x"}\n'


def test_fallback_after_90_minutes_without_checkpoint(tmp_path):
    state, target = make_state(tmp_path)
    sb.capture(state, at('2026-12-01T17:31:00-05:00'), write, target=target)
    assert (target / '2026-12-01' / 'risk.sqlite').exists()


def test_half_day_and_non_sessions(tmp_path):
    state, target = make_state(tmp_path, checkpoint_day='2026-11-27')
    sb.capture(state, at('2026-11-27T13:25:00-05:00'), write, target=target)   # 半日市 13:00 收盘
    assert (target / '2026-11-27').is_dir()
    sb.capture(state, at('2026-11-28T18:00:00-05:00'), write, target=target)   # 周六
    sb.capture(state, at('2026-11-26T18:00:00-05:00'), write, target=target)   # 感恩节
    assert sorted(p.name for p in target.iterdir()) == ['2026-11-27']


def test_missing_drive_retries_without_marker(tmp_path):
    state, _ = make_state(tmp_path, checkpoint_day='2026-12-01')
    missing = tmp_path / 'nodrive' / 'Agent-Backups' / 'anchor-state'
    sb.capture(state, at('2026-12-01T16:30:00-05:00'), write, target=missing)
    assert json.loads((state / 'backup-status.json').read_text())['status'] == 'TARGET_MISSING'
    assert not (state / 'backup-2026-12-01.json').exists()


def test_prune_keeps_recent_and_ignores_other_folders(tmp_path):
    target = tmp_path / 't'; target.mkdir()
    for name in ('2026-07-01', '2026-08-04', '2026-12-01', 'notes', '.2026-01-01.partial'):
        (target / name).mkdir()
    assert sb.prune(target, '2026-12-01') == ['2026-07-01']
    assert sorted(p.name for p in target.iterdir()) == ['.2026-01-01.partial', '2026-08-04', '2026-12-01', 'notes']


def test_live_service_calls_backup_after_market_close():
    import live_service
    assert live_service.capture_backup is sb.capture
