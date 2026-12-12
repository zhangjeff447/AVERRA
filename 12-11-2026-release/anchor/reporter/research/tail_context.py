"""Frozen R124 inference and read-only display adapters."""
import csv
from datetime import datetime, time
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import mean, quantiles, stdev
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
MODEL = json.loads(Path(__file__).with_name("m1_frozen.json").read_text())


def probability(features):
    z = MODEL["coef"]["const"]
    for key in MODEL["features"]:
        value = float(features[key])
        if not math.isfinite(value):
            raise ValueError("invalid_tail_feature")
        z += MODEL["coef"][key] * (value - MODEL["mean"][key]) / MODEL["std"][key]
    return 1 / (1 + math.exp(-z)) if z >= 0 else math.exp(z) / (1 + math.exp(z))


def summary(bars):
    required = [f"{minute // 60:02d}:{minute % 60:02d}" for minute in range(570, 930)]
    if any(key not in bars for key in required):
        raise ValueError("missing_tail_minute")
    close = bars["15:29"]["c"]
    window = [bars[key] for key in required]
    log_prices = [math.log(bar["c"]) for bar in window[-31:]]
    vol = stdev(b-a for a, b in zip(log_prices, log_prices[1:]))
    return dict(c1529=close, range=(max(b["h"] for b in window)-min(b["l"] for b in window))/close,
                rv15=vol)


def infer(current, history, flags):
    if len(history) < 15:
        raise ValueError("insufficient_tail_history")
    recent = history[-20:]
    features = dict(lrange=math.log(current["range"]/mean(x["range"] for x in recent)),
                    absday=abs(math.log(current["c1529"]/recent[-1]["c1559"])),
                    rvr=current["rv15"]/mean(x["rv15"] for x in recent), **flags)
    p = probability(features)
    return dict(p=p, high=p >= MODEL["high_threshold_prob"], features=features)


def actual(bars, anchor, previous_abs_returns):
    if len(previous_abs_returns) < 120:
        raise ValueError("insufficient_tail_outcome_history")
    window = [bars[f"15:{minute:02d}"] for minute in range(30, 60)]
    net = math.log(window[-1]["c"] / anchor)
    cutoff = quantiles(previous_abs_returns[-250:], n=5, method="inclusive")[3]
    return dict(net_log_return=net,
                amplitude=(max(b["h"] for b in window)-min(b["l"] for b in window))/anchor,
                clear=abs(net) >= cutoff, cutoff=cutoff)


def digest(payload):
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def seal(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(dict(sealed=payload, sha256=digest(payload)), handle,
                  ensure_ascii=False, allow_nan=False)


def read_seal(path):
    row = json.loads(path.read_text())
    if row["sha256"] != digest(row["sealed"]):
        raise ValueError("tail_seal_mismatch")
    return row["sealed"]


def gamma_snapshot(path, day):
    data = json.loads(path.read_text())
    captured = datetime.fromisoformat(data["read_at"]).astimezone(ET)
    if data["symbol"] != "QQQ" or captured.date().isoformat() != day or not time(15, 30) <= captured.time() < time(15, 40):
        raise ValueError("wrong_gamma_snapshot")
    view = data["views"]["nearest"]
    expiry, = view["expirations"]
    if expiry != data["nearest_expiry"]:
        raise ValueError("wrong_gamma_expiry")
    return dict(expiry=expiry, captured_at=captured.isoformat(), source=data["source"],
                total_gex=view["total_gex"], flip=view["flip"], max_pain=view["max_pain"],
                call_wall=next((row["K"] for row in view["call_walls"]), None),
                put_wall=next((row["K"] for row in view["put_walls"]), None))


def short_line(path, day, prior, as_of):
    with path.open(newline="") as handle:
        rows = [r for r in csv.DictReader(handle)
                if r["symbol"] == "QQQ" and r["date"] < day and r["total_volume"]
                and datetime.fromisoformat(r["published_at"]) <= as_of]
    ratios = {r["date"]: float(r["short_volume"])/float(r["total_volume"])
              for r in rows if r["short_volume"] and float(r["total_volume"]) > 0}
    if prior not in ratios:
        return "空头｜前一交易日数据未到"
    recent = [ratios[key] for key in sorted(ratios)[-60:]]
    ratio = ratios[prior]
    percentile = 100 * sum(value <= ratio for value in recent) / len(recent)
    return f"空头｜前一交易日 QQQ 卖空成交比例 {ratio:.1%}（近 {len(recent)} 日第 {percentile:.0f} 百分位）· 未检验"


def display_lines(state, day, config, *, prior=None, as_of=None):
    lines = []
    if config.get("show_tail_m1"):
        try:
            item = read_seal(state / "tail-m1" / f"{day}.json")
            if item["day"] != day:
                raise ValueError("wrong_tail_session")
            if "precision_alert" in item:
                labels = {"CONFIRMED": "高置信触发", "BELOW_GATE": "未达高置信门槛",
                          "DATA_UNAVAILABLE": "确认数据不足"}
                lines.append(f"尾盘｜大动 {labels[item['precision_alert']['status']]} · 方向看不出")
            else:
                lines.append(f"尾盘｜大动机会 {'较高' if item['high'] else '平常'} · 方向看不出")
            if config.get("linked_context"):
                context_file = state / "tail-m1" / f"{day}-context.json"
                try:
                    context = read_seal(context_file)
                    if context["day"] != day or context["decision_sha256"] != digest(item):
                        raise ValueError("tail_context_decision_mismatch")
                    lines.extend(line for line in context["lines"] if not line.startswith("尾盘新闻｜"))
                    options = read_seal(state / "tail-m1" / f"{day}-options.json")
                    if (options["day"] == day and options["context_sha256"] == digest(context)
                            and (as_of is None or datetime.fromisoformat(options["requested_at"]) <= as_of)):
                        labels = {"OK": "可用", "PARTIAL": "部分可用", "NOT_NEEDED": "未启用备用"}
                        sources = (("moomoo", "moomoo"), ("OpenD", "opend"), ("Robinhood", "robinhood"))
                        source_status = " · ".join(f"{label} {labels.get(options[key]['status'], '未取得')}" for label,key in sources)
                        lines.append("尾盘期权｜" + source_status + " · 仅作参考")
                except (OSError, KeyError, ValueError, TypeError):
                    pass
        except (OSError, KeyError, ValueError, TypeError):
            lines.append("尾盘｜数据未到")
        if as_of and as_of.astimezone(ET).time() >= time(16):
            try:
                item = read_seal(state / "tail-m1" / f"{day}-actual.json")
                if item["day"] != day:
                    raise ValueError("wrong_tail_session")
                lines.append(f"尾盘实际｜净变动 {math.expm1(item['net_log_return']):+.2%} · "
                             f"振幅 {item['amplitude']:.2%} · {'明显方向' if item['clear'] else '平常'}")
            except (OSError, KeyError, ValueError, TypeError):
                pass
    if config.get("show_gamma"):
        try:
            g = read_seal(state / "tail-m1" / f"{day}-gamma.json")
            if g["day"] != day:
                raise ValueError("wrong_gamma_session")
            def price(key):
                return f"{g[key]:.2f}" if g[key] is not None else "缺"
            lines.append(f"Gamma｜{g['expiry']} 到期 · 总 Gamma {g['total_gex']/1e8:+.1f} 亿 · "
                         f"转正价 {price('flip')} · 看涨墙 {price('call_wall')} · 看跌墙 {price('put_wall')} · "
                         f"最大痛点 {price('max_pain')} · 未检验，只作参考")
        except (OSError, KeyError, ValueError, TypeError):
            lines.append("Gamma｜当日快照未到")
    if config.get("show_short") and prior and as_of:
        try:
            lines.append(short_line(Path(config["short_csv"]), day, prior, as_of))
        except (OSError, KeyError, ValueError, TypeError):
            lines.append("空头｜前一交易日数据未到")
    return lines
