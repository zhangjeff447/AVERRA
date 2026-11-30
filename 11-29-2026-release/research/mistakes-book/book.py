"""Append and verify the quant research error register."""
import argparse
import fcntl
import json
from pathlib import Path
import sys

FIELDS=('id','error','impact','prevention','evidence','status')
ROOT=Path(__file__).resolve().parent


def entries(stream):
    rows=[json.loads(line) for line in stream if line.strip()]
    unique=set()
    for row in rows:
        validate(row)
        if row['id'] in unique:
            raise ValueError('duplicate_identifier')
        unique.add(row['id'])
    return rows


def validate(row):
    if not all(isinstance(row.get(k),str) and row[k].strip() for k in FIELDS):
        raise ValueError('missing_required_field')


def render(rows):
    top=['# Averra 量化错题本','',
         '每次发现问题记录现象、影响、修正、防复发检查和对应证据。未复测通过的修正保留待验证状态。','']
    for r in rows:
        top.extend([f"## {r['id']} {r['error']}",'',
                    f"- 影响  {r['impact']}",f"- 防复发检查  {r['prevention']}",
                    f"- 状态  {r['status']}",f"- 归档线索  `{r['evidence']}`",''])
    tmp=ROOT/'.错题本.tmp'
    tmp.write_text('\n'.join(top),encoding='utf-8')
    tmp.replace(ROOT/'错题本.md')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=('verify','render','add'))
    args=p.parse_args()
    with (ROOT/'记录.jsonl').open('r+',encoding='utf-8') as f:
        fcntl.flock(f,fcntl.LOCK_EX)
        rows=entries(f)
        if args.mode=='add':
            row=json.load(sys.stdin)
            validate(row)
            if any(old['id']==row['id'] for old in rows):
                raise ValueError('duplicate_identifier')
            f.write(json.dumps(row,ensure_ascii=False)+'\n')
            f.flush()
            rows.append(row)
        if args.mode!='verify':
            render(rows)
        print(f'{len(rows)} 条记录，字段及 ID 校验通过')
