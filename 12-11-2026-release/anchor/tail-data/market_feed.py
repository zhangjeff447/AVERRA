"""Use moomoo OpenD for fresh session minutes, with Alpaca SIP as fallback."""

from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from opend_minutes import ET, SYMBOLS

HERE = Path(__file__).resolve().parent


def opend_minutes(python, end, symbols):
    with TemporaryDirectory(prefix="anchor-opend-") as folder:
        output = Path(folder)/"bars.json"
        subprocess.run([python, "-B", str(HERE/"opend_minutes.py"), end.isoformat(), str(output), *symbols],
                       timeout=9, check=True, capture_output=True)
        raw = output.read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


class TailMarketFeed:
    def __init__(self, primary, python, *, reader=opend_minutes, clock=None):
        self.primary, self.python, self.reader = primary, python, reader
        self.clock = clock or (lambda: datetime.now(ET))
        self.source = "Alpaca SIP"
        self.live_cache = None

    def __call__(self, symbols, begin, end, *, adjustment, timeframe):
        opened = end.astimezone(ET).replace(hour=9, minute=30, second=0, microsecond=0)
        now = self.clock()
        eligible = (timeframe == "1Min" and adjustment == "raw" and end.astimezone(ET).date() == now.date()
                    and timedelta(0) <= now-end < timedelta(minutes=16))
        kwargs = dict(adjustment=adjustment, timeframe=timeframe)
        self.source = "Alpaca SIP"
        if not eligible or not set(symbols).issubset(SYMBOLS):
            return self.primary(symbols, begin, end, **kwargs)
        if self.live_cache is None or self.live_cache[0] != end:
            try:
                current, proof = self.reader(self.python, end, SYMBOLS)
            except (OSError, subprocess.SubprocessError, ValueError):
                current, proof = {}, None
            self.live_cache = (end, current, proof)

        _, current, proof = self.live_cache
        start = max(begin, opened)
        expected = {start+timedelta(minutes=i) for i in range(int((end-start)/timedelta(minutes=1)))}
        current_rows = {}
        for symbol in symbols:
            rows = [(datetime.fromisoformat(row["t"]), row) for row in current.get(symbol, ())]
            rows = [(stamp, row) for stamp, row in rows if start <= stamp < end]
            if not expected or len(rows) != len(expected) or {stamp for stamp, _ in rows} != expected:
                return self.primary(symbols, begin, end, **kwargs)
            current_rows[symbol] = [row for _, row in rows]
        if begin < opened:
            historic, hashes = self.primary(symbols, begin, opened, **kwargs)
            self.source = "Alpaca SIP 历史 + moomoo OpenD 当日"
            output = {symbol: [r for r in historic.get(symbol, ()) if datetime.fromisoformat(r["t"])<opened]+current_rows[symbol]
                      for symbol in symbols}
            return output, [*hashes, proof]
        self.source = "moomoo OpenD 当日"
        return current_rows, [proof]
