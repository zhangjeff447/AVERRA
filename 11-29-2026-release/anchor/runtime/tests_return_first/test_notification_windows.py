"""Different scheduled windows notify independently; uncertain delivery is not replayed."""
from copy import deepcopy
from etf import notifications
from agent_ops import Operations


def result(at):
    return dict(run_at=at,version='test',phase='ATTACK',selected=None,
                reason='WAIT_POLICY_OR_SESSION_USED',executions=[])


def test_identical_waits_in_three_windows_are_three_notices(tmp_path,monkeypatch):
    monkeypatch.setattr(notifications,'ROOT',tmp_path/'agent')
    rows=[notifications.enqueue(result(at),None) for at in
          ('2026-10-26T14:05:09+00:00','2026-10-26T16:30:08+00:00','2026-10-26T19:30:02+00:00')]
    assert len({r['key'] for r in rows})==3
    assert all(r['state']=='PENDING' for r in rows)


def test_completed_window_result_reuse_deduplicates_without_mutation(tmp_path,monkeypatch):
    monkeypatch.setattr(notifications,'ROOT',tmp_path/'agent')
    r=result('2026-10-26T14:05:09+00:00');original=deepcopy(r)
    first=notifications.enqueue(r,None);second=notifications.enqueue(r,None)
    assert first['key']==second['key'] and r==original
    store=Operations(tmp_path/'state/operations.sqlite')
    try:assert store.db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0]==1
    finally:store.close()


def test_unknown_first_window_stays_unknown_and_does_not_block_next(tmp_path,monkeypatch):
    monkeypatch.setattr(notifications,'ROOT',tmp_path/'agent')
    first=notifications.enqueue(result('2026-10-26T14:05:09+00:00'),None)
    store=Operations(tmp_path/'state/operations.sqlite')
    try:
        assert store.claim(first['key'])
        store.finish(first['key'],'UNKNOWN',error='TRANSPORT_UNCERTAIN')
        retry=notifications.enqueue(result('2026-10-26T14:05:09+00:00'),None)
        later=notifications.enqueue(result('2026-10-26T16:30:08+00:00'),None)
        assert retry['state']=='UNKNOWN' and retry['attempts']==1
        assert later['state']=='PENDING' and later['key']!=first['key']
    finally:store.close()
