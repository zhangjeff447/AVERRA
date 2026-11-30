from pathlib import Path
import ast,json
import pandas as pd
from patterns import detect
HERE=Path(__file__).resolve().parent
examples=json.load(open(HERE/'examples.json'))
raw=json.load(open(HERE.parent/'anchor-sector-reclaim-20261124/split-sip.json'))
checks=0
for kind in ('W','M'):
    case=examples[kind];p=case['pattern']
    bars=pd.DataFrame.from_dict(raw['bars'][case['symbol']],orient='index').sort_index()
    signature=[x['index'] for x in p['points']]
    def matching(limit):
        return [q for q in detect(bars.iloc[:limit]) if [v['index'] for v in q['points']]==signature]
    assert not matching(p['known_at'])
    at_known=matching(p['known_at']+1)[0]
    assert at_known['break_at'] is None and at_known['retest_at'] is None
    at_break=matching(p['break_at']+1)[0]
    assert at_break['break_at']==p['break_at'] and at_break['retest_at'] is None
    at_retest=matching(p['retest_at']+1)[0]
    assert at_retest['retest_at']==p['retest_at']
    assert all(v['known_at']==v['index']+2 for v in p['points'])
    checks+=5

# Compare R23 EN1 position formula with the original function without executing its simulator.
tree=ast.parse((HERE/'source/r23.py').read_text())
function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='make_rules')
case=examples['R23'];b=pd.read_csv(HERE/'R23-bars.csv',index_col=0)
columns={'c20':'r23_center','zsup':'r23_support','atr':'r23_atr','close':'c'}
def g(key,symbol,i):return float(b[columns[key]].iloc[i-case['slice_start']])
ns={'g':g};exec(compile(ast.Module(body=[function],type_ignores=[]),'original-r23','exec'),ns)
rule=ns['make_rules']('EN1')['entry_ok']
for day in range(case['selected_at'],case['allowed_at']+1):
    result=rule(case['symbol'],day-1)
    assert result==(day==case['allowed_at'])
    checks+=1
assert case['waited_sessions']<=10
report=dict(status='PASS',checks=checks,scope='W/M no early confirmation; neckline break and retest dates; R23 original EN1 position formula parity',
orders=0,live_changes=0)
(HERE/'verification.json').write_text(json.dumps(report,indent=2))
print(report)
