"""Saved-data-only real Codex debate check; no fetching, trading or Telegram."""
from pathlib import Path
import sys,json
P=Path(__file__).resolve().parents[2];W=Path(__file__).resolve().parent;C=W/'candidate'
sys.path[:0]=[str(C),str(C/'research'),str(C/'engine/frozen')]
from ledger import read_seal
from debate import run
from model import CodexResearch
root=P/'production/etf-duo-reporter';f=root/'state/debate/2026-11-27/10-05'
pair=json.loads((root/'engine/state/analysis/2026-11-27/10-05/sealed-pair.json').read_text())
review=json.loads((root/'engine/state/analysis/2026-11-27/10-05/conclusion-review.json').read_text())
class SavedOnly:
 timeout=1;requests=0;failures=[]
 def retrieve(self,*args,**kwargs):return None
rows={k:read_seal(f/(k[0]+'-evidence.json'))['payload'] for k in ('a_evidence','b_evidence','c_evidence','d_evidence','e_evidence')}
# Shared uses a descriptive name rather than first letter.
rows['shared_evidence']=read_seal(f/'shared-evidence.json')['payload']
m=CodexResearch(W/'validation-model-sessions',max_calls=7,call_seconds=45,judge_seconds=70)
r=run(pair,W/'validation-debate',m,day='2026-11-27',wall_seconds=155,max_rounds=2,client=SavedOnly(),sections=review['report']['components'],**rows)
(W/'validation-result.json').write_text(json.dumps(r,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({k:r.get(k) for k in ('status','error_code','model_calls','rounds')},ensure_ascii=False))
assert r['adjudication'] is not None,r.get('error_code')
