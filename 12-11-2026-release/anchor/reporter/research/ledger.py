"""Append-only, integrity-checked evidence and round records for report research."""
import hashlib
import json
import os
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def seal(path,payload):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    envelope=dict(payload=payload,sha256=digest(payload))
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as handle:
        json.dump(envelope,handle,ensure_ascii=False,indent=2,allow_nan=False)
        handle.flush();os.fsync(handle.fileno())
    return envelope


def read_seal(path):
    envelope=json.loads(Path(path).read_text())
    if digest(envelope['payload'])!=envelope['sha256']:raise ValueError('research_record_tampered')
    return envelope


def source_groups(records):
    """Merge identical content and disclosed common origins, transitively."""
    groups=[]
    for record in records:
        keys=set()
        if record.get('raw_sha256'):keys.add(('raw',record['raw_sha256']))
        if record.get('origin_id'):keys.add(('origin',record['origin_id']))
        group=dict(ids={record['id']},keys=keys,origin_known=bool(record.get('origin_id')))
        for old in list(groups):
            if old['keys'] & group['keys']:
                group['ids'].update(old['ids']);group['keys'].update(old['keys']);group['origin_known'] &= old['origin_known'];groups.remove(old)
        groups.append(group)
    return [dict(ids=sorted(g['ids']),origin_known=g['origin_known']) for g in groups]
