"""Read the QQQ chain through moomoo OpenD. Quote service only."""
from collections import defaultdict
import json
import math
import socket
import sys
from time import sleep

from moomoo import OpenQuoteContext, RET_OK
from opend_minutes import OPEND_HOST, OPEND_PORT


def metric(row, field):
    try:
        value = float(row[field])
        return value if math.isfinite(value) and value >= 0 else None
    except (KeyError, TypeError, ValueError):
        return None


def collect(day):
    try:
        with socket.create_connection((OPEND_HOST, OPEND_PORT), timeout=2):
            pass
    except OSError:
        return {"status": "OPEND_UNAVAILABLE"}
    with OpenQuoteContext(host=OPEND_HOST, port=OPEND_PORT) as ctx:
        rc, expiries = ctx.get_option_expiration_date("US.QQQ")
        if rc != RET_OK:
            status = "OPEND_US_OPTIONS_PERMISSION_DENIED" if "permission" in str(expiries).lower() else "OPEND_UNAVAILABLE"
            return {"status": status}
        rc, underlying = ctx.get_market_snapshot(["US.QQQ"])
        if rc != RET_OK or underlying.empty:
            return {"status": "OPEND_SPOT_UNAVAILABLE"}
        spot = float(underlying.iloc[0]["last_price"])
        if not math.isfinite(spot) or spot <= 0:
            return {"status": "OPEND_SPOT_UNAVAILABLE"}
        selected = sorted(str(d) for d in expiries["strike_time"] if str(d) >= day)[:2]
        if not selected:
            return {"status": "OPEND_EMPTY_CHAIN"}
        rc, instruments = ctx.get_option_chain("US.QQQ", start=selected[0], end=selected[-1])
        if rc != RET_OK:
            return {"status": "OPEND_CHAIN_UNAVAILABLE"}
        contracts = instruments[instruments["strike_price"].between(spot*.94,spot*1.06)]
        codes = contracts["code"].tolist()
        rows = []
        for start in range(0, len(codes), 200):
            sleep(1)
            rc, snapshot = ctx.get_market_snapshot(codes[start:start+200])
            if rc != RET_OK:
                return {"status": "OPEND_SNAPSHOT_UNAVAILABLE"}
            rows.extend(snapshot.to_dict("records"))
    chain = {row["code"]: row for row in contracts.to_dict("records")}
    data = []
    for row in rows:
        contract = chain[row["code"]]
        item = dict(code=row["code"], expiry=str(contract["strike_time"]), strike=float(contract["strike_price"]),
                    side=str(contract["option_type"]), updated_at=str(row.get("update_time", "")))
        item.update({key:metric(row, column) for key,column in (
            ("volume", "volume"), ("open_interest", "option_open_interest"),
            ("iv_pct", "option_implied_volatility"), ("gamma", "option_gamma"),
            ("multiplier", "option_contract_size"))})
        data.append(item)
    distribution = defaultdict(lambda: {"volume": 0, "open_interest": 0, "gex_estimate": 0.0})
    for item in data:
        side = item["side"].upper()
        if side not in {"CALL", "PUT"}:
            continue
        key = (item["expiry"], item["strike"], side)
        stats = distribution[key]
        for field in ("volume", "open_interest"):
            if item[field] is not None:
                stats[field] += item[field]
        if all(item[field] is not None for field in ("gamma", "open_interest", "multiplier")):
            stats["gex_estimate"] += (1 if side=="CALL" else -1)*item["gamma"]*item["open_interest"]*item["multiplier"]*spot**2*.01
    strikes = [dict(expiry=exp,strike=strike,side=side,**values)
               for (exp,strike,side),values in sorted(distribution.items())]
    atm = {}
    for item in data:
        if item["iv_pct"] is None or item["iv_pct"] <= 0:
            continue
        key = (item["expiry"],item["side"])
        if key not in atm or abs(item["strike"]-spot) < abs(atm[key]["strike"]-spot):
            atm[key] = item
    term_structure = [dict(expiry=exp, side=side, strike=item["strike"], iv_pct=item["iv_pct"])
                      for (exp,side),item in sorted(atm.items())]
    complete = len(data) == len(codes) and all(
        all(item[field] is not None for field in ("volume", "open_interest", "iv_pct", "gamma", "multiplier"))
        for item in data
    )
    status = ("OK" if complete else "PARTIAL") if data else "OPEND_EMPTY_SNAPSHOT"
    return dict(status=status, scope="two expiries, spot +/-6%",
                spot=spot, contracts=data, strike_distribution=strikes, term_structure=term_structure)


if __name__ == "__main__":
    try:
        result = collect(sys.argv[1])
    except (OSError, KeyError, ValueError, TypeError):
        result = {"status":"OPEND_SCHEMA_UNAVAILABLE"}
    print("OPTION_CONTEXT " + json.dumps(result, allow_nan=False), flush=True)
