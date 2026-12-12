"""Read completed regular-session stock minutes through OpenD only."""

from datetime import datetime, time, timedelta
import json
from math import isfinite
from pathlib import Path
import socket
import sys
from zoneinfo import ZoneInfo

SYMBOLS = ("QQQ", "SPY", "SMH", "NVDA", "AVGO", "AMD", "MSFT", "AAPL")
ET = ZoneInfo("America/New_York")
OPEND_HOST = "127.0.0.1"
OPEND_PORT = 11112


def normalize(records, symbol, cutoff):
    rows = []
    for row in records:
        if row["code"] != "US."+symbol:
            raise ValueError("open_d_unexpected_symbol")
        finished = datetime.fromisoformat(row["time_key"]).replace(tzinfo=ET)
        if finished.date() != cutoff.date() or finished > cutoff or not time(9,31) <= finished.time() <= time(16):
            continue
        prices = {key: float(row[field]) for key,field in (("o", "open"), ("c", "close"), ("h", "high"), ("l", "low"))}
        if not all(isfinite(value) and value>0 for value in prices.values()):
            continue
        rows.append(dict(prices, t=(finished-timedelta(minutes=1)).isoformat()))
    return rows


def collect(cutoff, symbols):
    if not symbols or set(symbols)-set(SYMBOLS):
        raise ValueError("open_d_unexpected_symbols")
    from moomoo import AuType, KLType, OpenQuoteContext, RET_OK

    with socket.create_connection((OPEND_HOST, OPEND_PORT), timeout=2):
        pass
    day = cutoff.date().isoformat()
    bars = {}
    with OpenQuoteContext(host=OPEND_HOST, port=OPEND_PORT) as quote:
        for symbol in symbols:
            status, data, page = quote.request_history_kline(
                "US."+symbol, start=day, end=day, ktype=KLType.K_1M, autype=AuType.NONE,
                max_count=500, extended_time=False)
            if status == RET_OK and page is None:
                bars[symbol] = normalize(data.to_dict("records"), symbol, cutoff)
    return bars


if __name__ == "__main__":
    end = datetime.fromisoformat(sys.argv[1]).astimezone(ET)
    Path(sys.argv[2]).write_text(json.dumps(collect(end, sys.argv[3:]), allow_nan=False))
