"""Independent append-only slot and account checkpoints. No legacy database path."""
import sqlite3,json
from pathlib import Path
from common import encode,digest,utcnow

def connect(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True,mode=0o700)
    db=sqlite3.connect(root/'intraday.sqlite',timeout=3)
    db.executescript('''
      CREATE TABLE IF NOT EXISTS claims(key TEXT PRIMARY KEY,at TEXT);
      CREATE TABLE IF NOT EXISTS observations(key TEXT PRIMARY KEY,at TEXT,payload TEXT,hash TEXT);
      CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,at TEXT,kind TEXT,payload TEXT,hash TEXT);
      CREATE TABLE IF NOT EXISTS snapshots(key TEXT PRIMARY KEY,payload TEXT,hash TEXT);
      CREATE TABLE IF NOT EXISTS funding(day TEXT PRIMARY KEY,amount REAL);
      CREATE TABLE IF NOT EXISTS network(day TEXT,provider TEXT,n INTEGER,PRIMARY KEY(day,provider));
      CREATE TABLE IF NOT EXISTS checkpoints(key TEXT PRIMARY KEY,payload TEXT,hash TEXT);
    ''')
    for table in ('claims','observations','audit','snapshots','funding','checkpoints'):
        for op in ('UPDATE','DELETE'):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table}_{op} BEFORE {op} ON {table} BEGIN SELECT RAISE(ABORT,'immutable');END")
    db.commit();(root/'intraday.sqlite').chmod(0o600);return db

def append(db,key,payload):
    db.execute('INSERT INTO observations VALUES(?,?,?,?)',(key,utcnow(),encode(payload),digest(payload)))

def recorded(db,key):
    row=db.execute('SELECT payload,hash FROM observations WHERE key=?',(key,)).fetchone()
    if row is None:return None
    value=json.loads(row[0])
    if digest(value)!=row[1]:raise ValueError('observation_hash_corrupt')
    return value

def checkpoint(db,key,payload):
    db.execute('INSERT INTO checkpoints VALUES(?,?,?)',(key,encode(payload),digest(payload)))

def latest(db):
    row=db.execute('SELECT payload,hash FROM checkpoints ORDER BY key DESC LIMIT 1').fetchone()
    if not row:return None
    value=json.loads(row[0])
    if digest(value)!=row[1]:raise ValueError('account_checkpoint_corrupt')
    return value

def log(db,kind,payload):
    db.execute('INSERT INTO audit(at,kind,payload,hash) VALUES(?,?,?,?)',(utcnow(),kind,encode(payload),digest(payload)));db.commit()
