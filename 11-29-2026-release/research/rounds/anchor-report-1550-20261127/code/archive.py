from pathlib import Path
import json,shutil,subprocess,hashlib
W=Path(__file__).resolve().parent
A=Path('<EXTERNAL_DRIVE>/Averra Archives/Quant Research/anchor-report-1550-20261127')
B=Path('<EXTERNAL_DRIVE>/Agent-Rollbacks/anchor-report-1550-20261127')
L=W.parents[1]/'production/etf-duo-reporter'
# Complete old manifest's unchanged source files in the external rollback.
old=json.loads((B/'reporter/package-manifest.json').read_text())
for rel,h in old['files'].items():
 target=B/'reporter'/rel
 if not target.exists():
  source=L/rel
  assert hashlib.sha256(source.read_bytes()).hexdigest()==h,rel
  target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
 assert hashlib.sha256(target.read_bytes()).hexdigest()==h,rel
shutil.copytree(W,A,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
book=Path('<EXTERNAL_DRIVE>/Averra Archives/Quant Research/量化错题本')
entry=dict(id='20261127-REPORT-CONTEXT-BUDGET',error='多源报告首轮成功，修订提示超过硬编码65000字符而整轮中断',
 impact='11月27日10:05整张复核表显示未完成，即使行情和财务资料已经取得。',
 prevention='真实封存上下文重放；不删证据；验证互评和最终裁判完成。调度改动同步验证守护者与半日市。',
 evidence=str(A),status='修复已安装；155+13项测试和5次真实模型裁决验证通过；首个自然15:50报告待验。')
rows=[json.loads(s) for s in (book/'记录.jsonl').read_text().splitlines() if s.strip()]
if not any(r['id']==entry['id'] for r in rows):
 subprocess.run(['/usr/bin/python3','-B',str(book/'book.py'),'add'],input=json.dumps(entry,ensure_ascii=False),text=True,check=True)
subprocess.run(['/usr/bin/python3','-B',str(book/'book.py'),'verify'],check=True)
print('ARCHIVED',A)
