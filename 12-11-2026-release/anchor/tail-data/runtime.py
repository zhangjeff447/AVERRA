"""Option context and one Telegram decision notice. No trading calls."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time
from math import isfinite
import json
from pathlib import Path
import subprocess
import sys

from option_sources import collect_moomoo

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "settings.json"


def opend(python, day):
    try:
        result = subprocess.run([python,"-B",str(HERE/"opend_options.py"),day],
                                capture_output=True,text=True,timeout=16,check=True)
        payload, = (line.removeprefix("OPTION_CONTEXT ") for line in result.stdout.splitlines()
                    if line.startswith("OPTION_CONTEXT "))
        return json.loads(payload)
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return dict(status="OPEND_UNAVAILABLE")


def robinhood_context(walls, day):
    """Reuse the already collected Robinhood quote file as a fallback."""
    path=Path(walls)/f"{day}-1530"
    try:
        raw=json.loads((path/"QQQ.json").read_text())
        if raw["underlying"]!="QQQ" or raw["read_at"][:10]!=day:
            return dict(status="ROBINHOOD_WRONG_SESSION")
        spot=float(raw["underlying_price"])
        nearest={}
        distribution=[]
        for row in raw["contracts"]:
            values=dict(expiry=row["expiration"],strike=float(row["strike"]),side=row["type"])
            for key in ("volume","open_interest","implied_volatility"):
                value=row.get(key)
                n=float(value) if value not in ("",None) else None
                values[key]=n if n is not None and isfinite(n) and n>=0 else None
            if values["implied_volatility"]:
                key=(values["expiry"],values["side"])
                if key not in nearest or abs(values["strike"]-spot)<abs(nearest[key]["strike"]-spot):
                    nearest[key]=values
            distribution.append(values)
        return dict(status="OK" if distribution else "ROBINHOOD_EMPTY_SNAPSHOT",
                    source_time=raw["read_at"],scope="existing Robinhood chain coverage",
                    strike_distribution=distribution,atm_iv_term_structure=list(nearest.values()),
                    iv_units="fraction")
    except (OSError, ValueError, TypeError, KeyError):
        return dict(status="ROBINHOOD_UNAVAILABLE")


def options(reporter, now, settings):
    day = now.date().isoformat()
    with ThreadPoolExecutor(max_workers=2) as pool:
        moo = pool.submit(collect_moomoo, reporter/"state/moomoo/grant.json", now,
                          clock=lambda:datetime.now(now.tzinfo))
        gateway = pool.submit(opend, settings["opend_python"], day)
        return dict(day=day, requested_at=now.isoformat(), use="research_only",
                    moomoo=moo.result(), opend=gateway.result())


def alert(state, day, deliver, *, read_seal, seal):
    decision = read_seal(state/f"{day}.json")
    if decision["day"] != day or type(decision["high"]) is not bool:
        raise ValueError("invalid_tail_alert_decision")
    if "precision_alert" in decision:
        labels = {"CONFIRMED": "高置信触发", "BELOW_GATE": "未达高置信门槛",
                  "DATA_UNAVAILABLE": "确认数据不足"}
        status = decision["precision_alert"]["status"]
        if decision["high"] != (status == "CONFIRMED"):
            raise ValueError("invalid_tail_alert_confirmation")
        label = labels[status]
        body = f"尾盘｜{day} 15:30 ET · QQQ 大动｜「{label}」"
    else:
        label = "较高" if decision["high"] else "平常"
        body = f"尾盘｜{day} 15:30 ET\nQQQ 大动机会 {label} · 模型概率 {decision['p']:.0%}\n上涨或下跌的大动都计入"
    receipt = state/f"{day}-telegram-claim.json"
    try:
        seal(receipt, dict(day=day, status="CLAIMED"))
    except FileExistsError:
        return "ALREADY_CLAIMED"
    try:
        result = deliver(body)
    except Exception:
        result = dict(status="UNKNOWN")
    seal(state/f"{day}-telegram-result.json", dict(day=day, **result))
    return result["status"]


def collect_context(reporter, state, day, quote_fetch, read_seal, seal):
    from linked_evidence import context
    from tail_context import digest
    target = state/f"{day}-context.json"
    decision = read_seal(state/f"{day}.json")
    decision_hash = digest(decision)
    if not target.exists():
        packet = context(reporter, decision, quote_fetch)
        seal(target, dict(packet, decision_sha256=decision_hash))
    packet = read_seal(target)
    if packet["day"] != day or packet["decision_sha256"] != decision_hash:
        raise ValueError("tail_context_decision_mismatch")
    return [*packet["lines"], "尾盘期权｜Gamma 与期权链随后入收盘报告"]


def after_capture(cfg, phase, now, status, *, read_seal, seal, quote_fetch=None):
    settings = json.loads(SETTINGS.read_text())
    reporter = Path(cfg["state"]).parent
    state = Path(cfg["state"])/"tail-m1"
    day = now.date().isoformat()
    if phase == "decision" and settings.get("telegram") and status in {"SEALED", "ALREADY_SEALED"}:
        sys.path[:0] = [str(reporter), str(reporter/"research"), str(reporter/"engine/frozen")]
        from sender import send
        if cfg.get("linked_context") and not (state/f"{day}-telegram-claim.json").exists():
            try:
                collect_context(reporter, state, day, quote_fetch, read_seal, seal)
            except Exception as exc:
                print("TAIL_CONTEXT_UNAVAILABLE", type(exc).__name__)
        def deliver(text):
            prefix, bracket, decision = text.rpartition("「")
            entities = None
            if bracket and decision.endswith("」"):
                offset = len(prefix.encode("utf-16-le")) // 2
                length = len((bracket + decision).encode("utf-16-le")) // 2
                entities = [dict(type=style, offset=offset, length=length)
                            for style in ("bold", "italic")]
            return send(reporter/"config/telegram.json", text, entities=entities)

        result = alert(state, day, deliver,
                       read_seal=read_seal, seal=seal)
        print("TAIL_ALERT",result)
    if (phase == "gamma" and settings.get("option_evidence") and time(15,31) <= now.time() < time(15,50)
            and status in {"SEALED", "ALREADY_SEALED", "GAMMA_UNAVAILABLE"}):
        target = state/f"{day}-options.json"
        if not target.exists():
            record = options(reporter,now,settings)
            if record["opend"]["status"] == "OK":
                record["contract_source"] = "moomoo OpenD"
                record["robinhood"] = dict(status="NOT_NEEDED")
            else:
                record["robinhood"] = robinhood_context(cfg["walls"], day)
                if record["robinhood"]["status"] == "OK":
                    record["contract_source"] = "Robinhood"
            if cfg.get("linked_context") and (state/f"{day}-context.json").is_file():
                from tail_context import digest
                try:
                    packet = read_seal(state/f"{day}-context.json")
                    decision = read_seal(state/f"{day}.json")
                    if packet["day"] == day and packet["decision_sha256"] == digest(decision):
                        record.update(decision_sha256=packet["decision_sha256"], context_sha256=digest(packet))
                except (OSError, KeyError, ValueError, TypeError):
                    pass
            seal(target,record)
