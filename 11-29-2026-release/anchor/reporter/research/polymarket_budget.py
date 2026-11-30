"""Reserve Polymarket reads without consuming the core research budget."""

from contextlib import closing
from pathlib import Path
import sqlite3


# Shared by scheduled events, discovery, quote checks and the batched trade lookup.
REQUESTS_PER_WINDOW = 10


def reserve(root, day, slot, *, keep=0):
    path = Path(root)/'state/polymarket/request-budget.sqlite'
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        path.chmod(0o600)
        db.execute('CREATE TABLE IF NOT EXISTS windows(day TEXT, slot TEXT, n INTEGER, PRIMARY KEY(day,slot))')
        return db.execute(
            'INSERT INTO windows VALUES(?,?,1) ON CONFLICT(day,slot) DO UPDATE SET n=n+1 WHERE n<?',
            (day,slot,REQUESTS_PER_WINDOW-keep)).rowcount == 1
