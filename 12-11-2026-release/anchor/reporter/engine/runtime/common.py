"""Shadow-only persistence and integrity. No broker dependency."""
import hashlib,json,os,re,sqlite3
from pathlib import Path
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[1]
WORKSPACE=ROOT.parents[1]
STATE=ROOT/'state'
NETWORK_ALLOWED=False

def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def encode(obj):return json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(obj):return hashlib.sha256(encode(obj).encode()).hexdigest()
def utcnow():return datetime.now(timezone.utc).isoformat()
def read(path):return json.loads(Path(path).read_text())
def atomic(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(obj,indent=2,allow_nan=False));tmp.chmod(0o600);tmp.replace(path)

def verify():
    manifest=read(ROOT/'frozen-manifest.json')
    actual=set()
    for path in (ROOT/'frozen').rglob('*'):
        if path.is_symlink():
            raise ValueError('frozen_file_inventory_changed')
        if not path.is_file():
            continue
        rel=str(path.relative_to(ROOT/'frozen'))
        if (rel not in manifest['files'] and path.parent.name=='__pycache__'
                and re.fullmatch(r'.+\.cpython-[0-9]+(?:\.opt-[0-9]+)?\.pyc', path.name)
                and (path.parent.parent/(path.name.split('.cpython-',1)[0]+'.py')).is_file()):
            continue
        actual.add(rel)
    if actual!=set(manifest['files']):raise ValueError('frozen_file_inventory_changed')
    for rel,value in manifest['files'].items():
        if sha(ROOT/'frozen'/rel)!=value:raise ValueError('frozen_strategy_changed:'+rel)
    release=ROOT/'release-manifest.json'
    if release.exists():
        frozen_release=read(release)
        for rel,value in frozen_release['files'].items():
            if sha(ROOT/rel)!=value:raise ValueError('shadow_runtime_changed:'+rel)
        import sys,importlib.metadata
        if sys.version!=frozen_release['python']:raise ValueError('python_version_changed')
        for name,version in frozen_release['dependencies'].items():
            if importlib.metadata.version(name)!=version:raise ValueError('dependency_version_changed:'+name)
    return digest(manifest)

def database(state=STATE):
    state=Path(state);state.mkdir(parents=True,exist_ok=True,mode=0o700)
    db=sqlite3.connect(state/'shadow.sqlite',timeout=3)
    db.execute('PRAGMA journal_mode=DELETE')
    db.executescript('''
      CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,at TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL,hash TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS days(day TEXT PRIMARY KEY,payload TEXT NOT NULL,hash TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS network(day TEXT,provider TEXT,n INTEGER,PRIMARY KEY(day,provider));
      CREATE TABLE IF NOT EXISTS attempts(day TEXT PRIMARY KEY,n INTEGER NOT NULL);
      CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'immutable');END;
      CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'immutable');END;
      CREATE TRIGGER IF NOT EXISTS days_no_update BEFORE UPDATE ON days BEGIN SELECT RAISE(ABORT,'immutable');END;
      CREATE TRIGGER IF NOT EXISTS days_no_delete BEFORE DELETE ON days BEGIN SELECT RAISE(ABORT,'immutable');END;
    ''')
    (state/'shadow.sqlite').chmod(0o600)
    return db

def event(db,kind,payload):
    db.execute('INSERT INTO events(at,kind,payload,hash) VALUES(?,?,?,?)',(utcnow(),kind,encode(payload),digest(payload)));db.commit()

def days(db,compact=False):
    out=[]
    for payload,expected in db.execute('SELECT payload,hash FROM days ORDER BY day'):
        value=json.loads(payload)
        if digest(value)!=expected:raise ValueError('paper_day_corrupt')
        if compact:
            value={k:v for k,v in value.items() if k in ('day','at','quality','curves','trades','rejections')}
        out.append(value)
    return out

def last_day(db):
    row=db.execute('SELECT payload,hash FROM days ORDER BY day DESC LIMIT 1').fetchone()
    if row is None:return None
    value=json.loads(row[0])
    if digest(value)!=row[1]:raise ValueError('paper_day_corrupt')
    return value
