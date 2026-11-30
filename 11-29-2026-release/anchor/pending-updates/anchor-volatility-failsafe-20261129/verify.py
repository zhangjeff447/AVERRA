from pathlib import Path
from shutil import copy2, copytree, ignore_patterns
from tempfile import TemporaryDirectory
import os
import subprocess

STAGE='code';YEAR=None
here=Path(__file__).resolve().parent
project=here.parents[1]
source=here.parent/'quant-anchor-live-20261124'
tests=here.parent/'quant-anchor-core300-weekly-candidate-20261123'
cooldown=here.parent/'anchor-core-qqq-cooldown-20261126'
agent=project/'production/etf-return-first/agent'
python=agent.parent/'.venv/bin/python3'
LOG=here/('tests.log' if STAGE=='code' else f'tests-roster-{YEAR}.log')
with TemporaryDirectory(dir=here.parent,prefix='anchor-volsafe-test-') as scratch:
    temp=Path(scratch)
    # Keep historical fixture paths by installing the copied suite next to historical project work directories.
    for item in (*tests.glob('*.py'),*tests.glob('*.json')):
        copy2(item,temp/item.name)
    copytree(source,temp,dirs_exist_ok=True,ignore=ignore_patterns('__pycache__'))
    # Live already contains the installed cooldown candidate (verified by hash), plus later Codex fixes.
    # 先叠加 1555 定投候选（本候选要求它已上线），再叠加本候选
    copytree(here.parent/'anchor-core-dca-1555-20261128'/'candidate',temp,dirs_exist_ok=True)
    copytree(here.parent/'anchor-quant-ma200-ban-20261128'/'candidate',temp,dirs_exist_ok=True)
    copytree(here.parent/'anchor-annual-universe-20261128'/'candidate',temp,dirs_exist_ok=True)
    copytree(here.parent/'anchor-state-backup-20261128'/'candidate',temp,dirs_exist_ok=True)
    copytree(here.parent/'anchor-recent-orders-20261128'/'candidate',temp,dirs_exist_ok=True)
    copytree(here/'candidate',temp,dirs_exist_ok=True)
    if STAGE=='roster':
        copytree(here/f'roster-{YEAR}'/'candidate',temp,dirs_exist_ok=True)
    copy2(here.parent/'anchor-quant-ma200-ban-20261128'/'test_ma200_ban.py',temp/'test_ma200_ban.py')
    copy2(here.parent/'anchor-annual-universe-20261128'/'test_annual_universe.py',temp/'test_annual_universe.py')
    copy2(here.parent/'anchor-state-backup-20261128'/'test_state_backup.py',temp/'test_state_backup.py')
    copy2(here.parent/'anchor-recent-orders-20261128'/'test_recent_orders.py',temp/'test_recent_orders.py')
    copy2(here/'test_volatility_failsafe.py',temp/'test_volatility_failsafe.py')
    (temp/'_annual').mkdir()
    for name in ('build_roster.py','add_roster.py'):
        copy2(here.parent/'anchor-annual-universe-20261128'/name,temp/'_annual'/name)
    copy2(cooldown/'test_entry_observation.py',temp/'test_entry_observation.py')
    copy2(here.parent/'anchor-manual-fills-v2-20261126/test_manual_overlay.py',temp/'test_manual_overlay.py')
    copy2(here.parent/'anchor-core-friday-fix-20261127/test_fix.py',temp/'test_friday_fix.py')
    copy2(here.parent/'anchor-en1-shadow-20261127/test_en1_shadow.py',temp/'test_en1_shadow.py')
    fix=temp/'test_friday_fix.py'
    f=fix.read_text();a=f.index('W=Path(');b=f.index('import core_schedule as c');fix.write_text(f[:a]+f[b:])
    parity=temp/'test_quant_plan.py'
    source_test=parity.read_text()
    original="assert cycle(path, broker, opening, frame, policy, writer=writer, now=lambda: NOW) == {'status': 'SUBMITTED'}"
    assert source_test.count(original)==1
    parity.write_text(source_test.replace(original,'''submitted = cycle(path, broker, opening, frame, policy, writer=writer, now=lambda: NOW)
    assert submitted.pop("quant_entry_observation") == {"at": NOW.isoformat(), "symbols": ["CRWD"]}
    assert submitted == {"status": "SUBMITTED"}'''))
    suite=parity.read_text()
    start=suite.index('    assert advance_risk(paused, days[19]')
    end=suite.index(chr(10)*2,start)
    part=suite[start:end].replace("'2026-11-23'","'2026-11-25'")
    for before,after in ((30,40),(25,35),(20,30),(19,29)):
        part=part.replace(f'days[{before}]',f'days[{after}]')
    part="    assert advance_risk(paused, days[20], 5, flat=True, proceeds_clear=True, cal=cal)['paused']\n"+part
    parity.write_text(suite[:start]+part+suite[end:])
    parity.write_text(parity.read_text().replace("for symbol in ('VOO', 'SMH'):", "for symbol in ('VOO', 'SMH', 'QQQ'):").replace("{'VOO': 4000, 'SMH': 1000}", "{'QQQ': 2500, 'VOO': 2000, 'SMH': 500}"))
    equity = temp/'test_paper_forward.py'
    equity.write_text(equity.read_text().replace("['CRWD', 'QQQ', 'TQQQ', 'SPY', 'BRK.B']", "['CRWD', 'TQQQ', 'SPY', 'BRK.B']"))
    core = temp/'test_core_integration.py'
    core.write_text(core.read_text().replace("for s in ('VOO', 'SMH'):", "for s in ('VOO', 'SMH', 'QQQ'):").replace("(40 if source == 'WEEKLY' else 80)", "(25 if source == 'WEEKLY' else 50)").replace("symbol='VOO', side='buy'", "symbol='QQQ', side='buy'").replace("snapshot['positions']['VOO']", "snapshot['positions']['QQQ']").replace("== ['VOO', 'SMH']", "== ['QQQ', 'VOO']").replace("(10 if source == 'WEEKLY' else 20)", "(20 if source == 'WEEKLY' else 40)").replace("else 6000", "else 7500"))
    copy2(cooldown/'test_release.py',temp/'test_release.py')
    broker_test=temp/'test_anchor_broker.py'
    old_case="    ('options_value', '1.00', 'account_has_unsupported_assets'),"
    assert broker_test.read_text().count(old_case)==1
    # Long options are now an OUTSIDE holding; short options and other assets still fail closed.
    broker_test.write_text(broker_test.read_text().replace(old_case,
        "    ('options_value', '-1.00', 'account_has_short_options'),\n    ('crypto_value', '1.00', 'account_has_unsupported_assets'),"))
    # 量化窗口结束时间 15:30 → 16:00：边界测试同步移动，并增加"15:30 现在允许"一项
    qp = temp/'test_quant_plan.py'; t = qp.read_text()
    old_p = "@pytest.mark.parametrize('clock,allowed', [('09:59:59',False),('10:00:00',True),\n                                             ('15:29:59',True),('15:30:00',False)])"
    assert t.count(old_p) == 1
    t = t.replace(old_p, "@pytest.mark.parametrize('clock,allowed', [('09:59:59',False),('10:00:00',True),('15:30:00',True),\n                                             ('15:59:59',True)])")
    a = "    for hour, minute in ((9,30),(9,59),(15,59)):"
    assert t.count(a) == 1; t = t.replace(a, "    for hour, minute in ((9,30),(9,59)):")
    qp.write_text(t)
    no = temp/'test_native_order.py'; t = no.read_text()
    for a, b in (("now=lambda:NOW.replace(hour=15,minute=30))", "now=lambda:NOW.replace(hour=16,minute=0))"),
                 ("start = NOW.replace(hour=15,minute=29,second=59)", "start = NOW.replace(hour=15,minute=59,second=59)"),
                 ("with pytest.raises(ValueError,match='outside_quant_window'):\n        execute(path", "with pytest.raises(ValueError,match='outside_regular_session'):\n        execute(path")):
        assert t.count(a) == 1, a; t = t.replace(a, b)
    no.write_text(t)
    # 核心定投 11:00 → 前一交易日收盘前 5 分钟：旧测试里的定投时刻同步移动，语义不变
    copy2(here.parent/'anchor-core-dca-1555-20261128'/'test_core_1555.py',temp/'test_core_1555.py')
    def sub(name,pairs):
        path=temp/name; s=path.read_text()
        for a,b in pairs:
            assert s.count(a)==1,(name,a); s=s.replace(a,b)
        path.write_text(s)
    sub('test_core_schedule.py',(
        ("    assert core_window_open(datetime.fromisoformat('2024-03-28T11:00:59-04:00'))\n"
         "    assert not core_window_open(datetime.fromisoformat('2024-03-28T10:59:59-04:00'))\n"
         "    assert not core_window_open(datetime.fromisoformat('2024-03-27T11:00:00-04:00'))\n",
         "    assert core_window_open(datetime.fromisoformat('2024-03-27T15:55:59-04:00'))\n"
         "    assert not core_window_open(datetime.fromisoformat('2024-03-27T15:54:59-04:00'))\n"
         "    assert not core_window_open(datetime.fromisoformat('2024-03-28T11:00:00-04:00'))\n"
         "    assert not core_window_open(datetime.fromisoformat('2024-03-26T15:55:00-04:00'))\n"),))
    sub('test_core_integration.py',(
        ("monday = datetime.fromisoformat('2026-11-23T11:00:00-05:00')","monday = datetime.fromisoformat('2026-11-20T15:55:00-05:00')"),
        ("friday = datetime.fromisoformat('2026-11-27T11:00:00-05:00')","friday = datetime.fromisoformat('2026-11-25T15:55:00-05:00')"),
        ("    hour = 11 if source == 'WEEKLY' else 13\n    now = datetime.fromisoformat(f'2026-11-23T{hour}:00:00-05:00')",
         "    now = datetime.fromisoformat('2026-11-20T15:55:00-05:00' if source == 'WEEKLY' else '2026-11-23T13:00:00-05:00')\n"
         "    prior = '2026-11-19' if source == 'WEEKLY' else '2026-11-20'"),
        ("known_through='2026-11-20', regime='DEFENSIVE',\n                 regimes_by_close={'2026-11-20': 'DEFENSIVE'}",
         "known_through=prior, regime='DEFENSIVE',\n                 regimes_by_close={prior: 'DEFENSIVE'}"),
        ("next_week = datetime.fromisoformat('2026-12-07T11:00:00-05:00')","next_week = datetime.fromisoformat('2026-12-11T15:55:00-05:00')"),))
    sub('test_friday_fix.py',(
        ("now=datetime.fromisoformat('2026-11-27T11:00:00-05:00')","now=datetime.fromisoformat('2026-11-25T15:55:00-05:00')"),
        ("assert c.core_window_open(datetime.fromisoformat('2026-11-27T11:00:00-05:00'))","assert c.core_window_open(datetime.fromisoformat('2026-11-25T15:55:00-05:00'))"),
        ("assert not c.core_window_open(datetime.fromisoformat('2026-11-27T11:01:00-05:00'))","assert not c.core_window_open(datetime.fromisoformat('2026-11-27T11:00:00-05:00'))"),))
    sub('test_quant_plan.py',(
        ("    at = NOW.replace(hour=11, minute=0, second=0)\n    books['as_of'] = snapshot['as_of'] = at.isoformat()\n    for symbol in ('VOO', 'SMH', 'QQQ'):",
         "    at = NOW.replace(hour=11, minute=0, second=0)\n    books['as_of'] = snapshot['as_of'] = at.isoformat()\n"
         "    assert core_plan(frame, books, snapshot, at, policy, db)['reason'] == 'OUTSIDE_CORE_WINDOW'\n"
         "    at = NOW.replace(day=20, hour=15, minute=55, second=0)\n    frame['known_through'] = '2026-11-19'\n"
         "    books['as_of'] = snapshot['as_of'] = at.isoformat()\n    for symbol in ('VOO', 'SMH', 'QQQ'):"),))
    env=dict(os.environ,PYTHONPATH=os.pathsep.join(map(str,(temp,agent))))
    with (LOG).open('w') as log:
        result=subprocess.run([python,'-B','-m','pytest','-q','-p','no:cacheprovider'],cwd=temp,env=env,
                              stdout=log,stderr=subprocess.STDOUT)
print((LOG).read_text()[-5000:])
raise SystemExit(result.returncode)
