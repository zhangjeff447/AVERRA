from pathlib import Path
import json,shutil,subprocess
W=Path(__file__).resolve().parent;A=Path('<EXTERNAL_DRIVE>/Averra Archives/Quant Research')/W.name
shutil.copytree(W,A,ignore=shutil.ignore_patterns('__pycache__','*.pyc'),dirs_exist_ok=True)
B=A.parent/'量化错题本'
r=dict(id='20261127-EARLY-CLOSE-VALUATION-DISPATCH',error='估值维护的非空返回值吞掉提前收市后的15:50报告窗',impact='报告任务没有被认领，也无发送记录；守护者笼统猜测断网断电。前轮只测gate未覆盖main维护分支。',prevention='测试完整调度优先级，普通/半日/休市；维护已发布、延后、失败均不得阻止报告；保留自然运行证据。',evidence=str(A/'CODEX-ACCEPTANCE.md'),status='修复已安装，报告162和守护者15测试通过，安装回滚演练PASS；自然15:50待验。')
rows=[json.loads(x) for x in (B/'记录.jsonl').read_text().splitlines() if x.strip()]
if not any(x['id']==r['id'] for x in rows):subprocess.run(['/usr/bin/python3','-B',str(B/'book.py'),'add'],input=json.dumps(r,ensure_ascii=False),text=True,check=True)
print('Evidence and failure archived')
