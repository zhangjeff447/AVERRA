"""One private append-only memory per analyst; immutable daily results."""
import hashlib,json,sqlite3
from pathlib import Path


def encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(value):return hashlib.sha256(encoded(value).encode()).hexdigest()


def locked(path,key,inputs,compute):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with sqlite3.connect(path,timeout=10) as db:
        path.chmod(0o600)
        db.executescript('''CREATE TABLE IF NOT EXISTS results (
          key TEXT PRIMARY KEY,input_hash TEXT NOT NULL,payload TEXT NOT NULL,output_hash TEXT NOT NULL);
          CREATE TRIGGER IF NOT EXISTS immutable_update BEFORE UPDATE ON results BEGIN SELECT RAISE(ABORT,'locked_result');END;
          CREATE TRIGGER IF NOT EXISTS immutable_delete BEFORE DELETE ON results BEGIN SELECT RAISE(ABORT,'locked_result');END;''')
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT input_hash,payload,output_hash FROM results WHERE key=?',(key,)).fetchone()
        if row:
            if row[0]!=digest(inputs):raise ValueError('locked_input_changed:'+key)
            result=json.loads(row[1])
            if digest(result)!=row[2]:raise ValueError('locked_result_corrupt')
            return result
        result=compute();blob=encoded(result)
        db.execute('INSERT INTO results VALUES(?,?,?,?)',(key,digest(inputs),blob,digest(result)))
        return result
