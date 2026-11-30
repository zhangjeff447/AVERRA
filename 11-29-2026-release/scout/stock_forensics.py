"""Offline saved-selection trace and hindsight-labelled rally/Exit research."""
from __future__ import annotations

import argparse
import calendar
import csv
import hashlib
import html
import json
import math
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from exit_engine import evaluate as exit_review
from market_regime import market_session
from quant_ranking import DataQualityError, raw_features, validate_bars
from quant_screen import ticker as valid_ticker
from selection_history import trace_history

ROOT = Path(__file__).resolve().parent
ET = ZoneInfo("America/New_York")
SELL_ACTIONS = {"TRIM_CANDIDATE", "REDUCE_CANDIDATE", "EXIT_CANDIDATE"}


def months_before(day, count):
    value = date.fromisoformat(day)
    year, month = divmod(value.year * 12 + value.month - 1 - count, 12)
    return date(year, month + 1, min(value.day, calendar.monthrange(year, month + 1)[1])).isoformat()


def next_session(day):
    value = date.fromisoformat(day) + timedelta(days=1)
    while not market_session(value):
        value += timedelta(days=1)
    return value.isoformat()


def finite_positive(value):
    return isinstance(value, (int, float)) and math.isfinite(value) and value > 0


def rally_label(bars, asof, cfg, event_start=None):
    """Future endpoints label the example only; they never enter feature calculation."""
    window = cfg["rally_horizon_sessions"]
    cutoff = months_before(asof, cfg["rally_search_calendar_months"])
    candidates = []
    for index in range(len(bars) - window):
        start, end = bars[index], bars[index + window]
        if start["date"] < cutoff or end["date"] > asof or event_start and start["date"] != event_start:
            continue
        if not finite_positive(start["close"]) or not finite_positive(end["close"]):
            continue
        change = (end["close"] / start["close"] - 1) * 100
        if change >= cfg["minimum_rally_return_pct"]:
            candidates.append((change, index))
    if not candidates:
        return {"status": "NO_QUALIFYING_MATURE_RALLY", "event_start_requested": event_start}
    change, index = max(candidates, key=lambda item: (item[0], -item[1]))
    return {"status": "HINDSIGHT_LABEL_ONLY", "anchor_date": bars[index]["date"],
        "end_date": bars[index + window]["date"], "return_pct": round(change, 4),
        "anchor_index": index, "horizon_sessions": window,
        "method": "largest qualifying fixed-horizon close return in configured search window",
        "not_detectable_at_anchor_from_this_label": True}


def prefix_features(bars, benchmarks, asof, cfg, quant_cfg, actions=()):
    prefix = [row for row in bars if row["date"] <= asof][-cfg["warmup_bars"]:]
    benchmark_prefix = {name: [r for r in rows if r["date"] <= asof][-cfg["warmup_bars"]:]
                        for name, rows in benchmarks.items()}
    try:
        validate_bars(prefix, asof, quant_cfg["quality"], minimum=cfg["warmup_bars"])
        if any(row.get("quality_status") not in {"OK", "VALID"} for row in prefix):
            raise DataQualityError("unverified_historical_bar_quality")
        for name, other in benchmark_prefix.items():
            validate_bars(other, asof, quant_cfg["quality"], minimum=cfg["warmup_bars"])
            if [r["date"] for r in prefix] != [r["date"] for r in other]:
                raise DataQualityError("benchmark_calendar_mismatch:" + name)
        if any(prefix[0]["date"] < a["action_date"] <= asof for a in actions):
            raise DataQualityError("corporate_action_adjustment_unverified")
        features = raw_features(prefix, benchmark_prefix, None, quant_cfg["feature_parameters"])
        if any(isinstance(v, float) and not math.isfinite(v) for v in features.values()):
            raise DataQualityError("non_finite_feature")
    except (DataQualityError, ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
        return {"date": asof, "status": "FEATURES_UNAVAILABLE", "reason": str(exc), "features": None, "signals": []}
    previous = prefix[-cfg["breakout_lookback_sessions"]-1:-1]
    flags = []
    if prefix[-1]["close"] > max(row["high"] for row in previous):
        flags.append(f"PRIOR_{cfg['breakout_lookback_sessions']}_SESSION_HIGH_BREAKOUT")
    if features["rvol"] >= cfg["volume_confirmation_rvol"]:
        flags.append("RELATIVE_VOLUME_CONFIRMATION")
    if features["rs_spy_20d"] > 0 and features["rs_qqq_20d"] > 0:
        flags.append("OUTPERFORMING_SPY_AND_QQQ_20D")
    if features["close"] > features["ema21"] > features["sma50"]:
        flags.append("PRICE_EMA21_SMA50_ALIGNED")
    if features["macd_hist"] > 0 and features["macd_hist_slope"] > 0:
        flags.append("POSITIVE_IMPROVING_MACD_HISTOGRAM")
    return {"date": asof, "status": "RECONSTRUCTED_CURRENT_DATA", "features": features,
            "signals": flags, "available_after": datetime.combine(date.fromisoformat(asof), time(16), ET).isoformat()}


def profit_replay(symbol, bars, benchmarks, label, exit_cfg, actions):
    if label["status"] != "HINDSIGHT_LABEL_ONLY":
        return {"status": "NO_RALLY_SCENARIO", "decisions": []}
    entry_day = next_session(label["anchor_date"])
    by_date = {row["date"]: row for row in bars}
    entry = by_date.get(entry_day)
    if not entry or not finite_positive(entry["open"]):
        return {"status": "NEXT_SESSION_OPEN_UNAVAILABLE", "decisions": []}
    if any(label["anchor_date"] < a["action_date"] <= bars[-1]["date"] for a in actions):
        return {"status": "CORPORATE_ACTION_ADJUSTMENT_UNVERIFIED", "decisions": []}
    position = {"ticker": symbol, "entry_date": entry_day, "entry_price": entry["open"],
                "confirmed_at": datetime.combine(date.fromisoformat(entry_day), time(9, 30), ET).isoformat()}
    decisions, first_alerts = [], {}
    for row in bars:
        day = row["date"]
        if day < entry_day:
            continue
        result = exit_review([bar for bar in bars if bar["date"] <= day],
            {name: [bar for bar in series if bar["date"] <= day] for name, series in benchmarks.items()},
            position, {"original_thesis": None, "events": [], "sector_etf": None}, day, exit_cfg)
        detail = {"date": day, "action": result["action"], "reasons": result["reasons"] if "reasons" in result else [result["reason"]],
            "exit_score": result.get("exit_score"), "position": result.get("position"),
            "trend": result.get("trend"), "relative_strength": result.get("relative_strength"),
            "profit_protection_zone": result.get("profit_protection_zone"),
            "sell_review_zone": result.get("sell_review_zone")}
        if result["action"] in SELL_ACTIONS:
            execution_day = next_session(day)
            opening = by_date.get(execution_day)
            possible = opening["open"] if opening and finite_positive(opening["open"]) else None
            detail["next_session_reference"] = {"date": execution_day, "open": possible,
                "gross_return_pct": round((possible / entry["open"] - 1) * 100, 4) if possible else None,
                "status": "ASSUMED_OPEN_NOT_ACTUAL_FILL" if possible else "PENDING_OR_MISSING_OPEN"}
            following = [b for b in bars if b["date"] >= execution_day]
            observations = {}
            for horizon in (5, 10, 20):
                expected = execution_day
                valid = True
                for bar in following[:horizon]:
                    if (bar["date"] != expected or bar.get("quality_status") not in {"OK", "VALID"}
                            or not all(finite_positive(bar[k]) for k in ("close", "high", "low"))):
                        valid = False
                        break
                    expected = next_session(expected)
                if any(abs(after["close"] / before["close"] - 1) * 100 > exit_cfg["thresholds"]["max_single_day_move_pct"]
                       for before, after in zip(following[:horizon-1], following[1:horizon])
                       if finite_positive(before["close"]) and finite_positive(after["close"])):
                    valid = False
                if possible and len(following) >= horizon and valid:
                    period = following[:horizon]
                    observations[str(horizon)] = {"status": "FUTURE_OUTCOME_EVALUATION_ONLY",
                        "end_date": period[-1]["date"],
                        "close_return_from_next_open_pct": round((period[-1]["close"] / possible - 1) * 100, 4),
                        "mfe_from_next_open_pct": round((max(b["high"] for b in period) / possible - 1) * 100, 4),
                        "mae_from_next_open_pct": round((min(b["low"] for b in period) / possible - 1) * 100, 4)}
                else:
                    observations[str(horizon)] = {"status": "PENDING_OR_DATA_GAP"}
            detail["after_alert_observations"] = observations
            first_alerts.setdefault(result["action"], detail)
        decisions.append(detail)
    return {"status": "CURRENT_FROZEN_EXIT_PRICE_ONLY_REPLAY", "hypothetical_entry": position,
        "entry_basis": "rally label anchor's next-session open, selected retrospectively; not an actual BUY",
        "first_alert_by_action": first_alerts, "decisions": decisions,
        "data_insufficient_decisions": sum(d["action"] == "HOLD_DATA_INSUFFICIENT" for d in decisions),
        "first_evaluable_date": next((d["date"] for d in decisions if d["action"] != "HOLD_DATA_INSUFFICIENT"), None),
        "exit_alert_within_label_window": any(d["action"] in SELL_ACTIONS and d["date"] <= label["end_date"]
                                               for d in decisions) if label.get("end_date") else None,
        "limitations": ["场景按事后大涨样本选定，不代表策略当时能找到买点。",
            "所有Exit计算仅使用对应日及以前K线；信号后的次日开盘仅作成交参考。",
            "未模拟费用、滑点、区间成交、减仓数量；没有真实交易或持仓变动。",
            "未注入后来获知的新闻、财报或Thesis；这里只重放价格相关保护。",
            "历史数据已被修订与否不能仅靠现库确认；这不是当时实际发送的提醒。"]}


def synthesis(history, technical, label, replay):
    anchor = label.get("anchor_date")
    selected = history.get("selected_dates", {})
    availability = history.get("selected_availability")
    if availability is not None:
        selected = {key: sorted({item["available_date_et"] for item in records if item.get("available_date_et")})
                    for key, records in availability.items()}
    timing = {key: {"before_anchor": [d for d in days if anchor and d < anchor],
                    "at_or_after_anchor": [d for d in days if anchor and d >= anchor]}
              for key, days in selected.items()}
    latest_by_day = {row["date"]: row for row in history.get("timeline", [])}
    stops = Counter(row["first_recorded_stop"] or "NO_EXPLICIT_STOP_RECORDED" for row in latest_by_day.values())
    earliest_log = (history.get("log_recording_date_range") or history.get("log_date_range") or [None])[0]
    notes = []
    if anchor and (not earliest_log or earliest_log > anchor):
        notes.append("大涨观察起点早于可用扫描日志；不能据此判断当时为什么没选中。")
    elif anchor and not timing.get("quant_top100", {}).get("before_anchor"):
        notes.append("可用日志中未见观察起点前进入Quant Top100；起点后入选不算提前发现。")
    elif anchor:
        notes.append("观察起点前存在真实Top100记录，仍需区分Candidate、Research与Entry后续是否放行。")
    feature_summary = {}
    for signal in sorted({signal for row in technical for signal in row["signals"]}):
        days = [row["date"] for row in technical if signal in row["signals"]]
        feature_summary[signal] = {"first_date": days[0], "last_date": days[-1], "occurrences": len(days),
            "calendar_days_before_anchor": (date.fromisoformat(anchor) - date.fromisoformat(days[0])).days if anchor else None,
            "present_at_anchor": bool(anchor and anchor in days)}
    if feature_summary:
        notes.append("特征可能提前数周反复出现；首次出现时间不是可直接交易的预测结论。")
    if any(row["status"] == "FEATURES_UNAVAILABLE" for row in technical):
        notes.append("部分日期指标历史或质量不足，未补值；完整原因保存在逐日明细。")
    if replay.get("data_insufficient_decisions"):
        notes.append("部分历史日不满足现行Exit数据要求；未放宽来源/历史门槛，缺失期间不能声称有有效卖出判断。")
    notes.append("止盈既检查卖后下跌，也检查卖后继续上涨；过早减仓的机会损失不能忽略。")
    return {"selection_timing_vs_rally_anchor": timing, "recorded_stop_counts_by_scan_day": dict(stops),
            "pre_rally_feature_occurrences": feature_summary, "notes": notes,
            "first_exit_actions_with_followup": replay.get("first_alert_by_action", {}),
            "rule_changes": "NONE_REQUIRES_SEPARATE_VALIDATION"}


def analyze(root, symbol, asof, cfg, quant_cfg, exit_cfg, event_start=None):
    symbol = valid_ticker(symbol)
    with closing(sqlite3.connect((root / "data" / "market_data.db").resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        series = {name: [dict(row) for row in db.execute("SELECT * FROM daily_bars WHERE ticker=? AND date<=? ORDER BY date",
                   (name, asof))] for name in (symbol, "SPY", "QQQ")}
        actions = [dict(row) for row in db.execute("""SELECT action_date,action_type,source FROM corporate_actions
            WHERE ticker=? AND action_date<=? AND (lower(action_type) LIKE '%split%' OR
            lower(action_type) IN ('stock_dividend','spin_off','spinoff'))""", (symbol, asof))]
    bars = series[symbol]
    benchmarks = {name: series[name] for name in ("SPY", "QQQ")}
    if not bars:
        return {"ticker": symbol, "status": "NO_LOCAL_DAILY_DATA", "history": trace_history(root, symbol, months_before(asof, 2), asof)}
    label = rally_label(bars, asof, cfg, event_start)
    anchor = label.get("anchor_date", asof)
    start = months_before(anchor, cfg["pre_rally_calendar_months"])
    history = trace_history(root, symbol, start, asof)
    technical = [prefix_features(bars, benchmarks, row["date"], cfg, quant_cfg, actions)
                 for row in bars if start <= row["date"] <= anchor]
    first_signals = {}
    for row in technical:
        for signal in row["signals"]:
            first_signals.setdefault(signal, row["date"])
    replay = profit_replay(symbol, bars, benchmarks, label, exit_cfg, actions)
    return {"ticker": symbol, "status": "OFFLINE_FORENSICS_COMPLETE", "asof": asof,
        "local_data_range": [bars[0]["date"], bars[-1]["date"]], "rally_label": label,
        "data_sources": sorted({str(row.get("source")) for row in bars}),
        "pre_rally_start": start, "history": history, "pre_rally_daily_features": technical,
        "first_feature_signal_dates": first_signals,
        "profit_replay": replay, "analysis": synthesis(history, technical, label, replay),
        "input_daily_sha256": hashlib.sha256(json.dumps(series, sort_keys=True).encode()).hexdigest(),
        "limitations": ["大涨样本由事后收益定义，存在幸存者/选择偏差，信号出现不等于有效买点。",
            "历史K线重算与真实保存的筛选日志分开；缺少历史分类时不猜测被筛原因。",
            "前两个月是两个日历月；指标仍需要更早的预热数据，不足时不生成虚假数值。"]}


def render(report):
    escape = lambda value: html.escape(str(value))
    parts = ["<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>Stock Agent 历史复盘</title>",
        "<style>body{font:16px system-ui;margin:4vw;line-height:1.7;background:#10151b;color:#e2e6ef}"
        "table{border-collapse:collapse;width:100%}td,th{padding:10px;text-align:left;border-bottom:1px solid #35414b}"
        "pre{white-space:pre-wrap;overflow-wrap:anywhere}section{margin:40px 0}</style>",
        f"<h1>Stock Agent · 筛选追踪与涨前/止盈复盘</h1><p>截止 {escape(report['asof'])} · 本地分析 · AI费用 $0</p>",
        "<p>真实日志、事后样本标签、现行规则重放分别展示。未更改交易策略。</p>"]
    for case in report["cases"]:
        parts.append(f"<section><h2>{escape(case['ticker'])} — {escape(case['status'])}</h2>")
        parts.append("<ul>" + "".join("<li>" + escape(note) + "</li>" for note in case.get("analysis", {}).get("notes", [])) + "</ul>")
        selected = case["history"].get("selected_dates", {})
        parts.append("<p>曾入Quant Top100：" + escape(", ".join(selected.get("quant_top100", [])) or "无保存记录") +
            "<br>曾入Candidate Top30：" + escape(", ".join(selected.get("candidate_top30", [])) or "无保存记录") +
            "<br>曾生成BUY候选（非实际买入）：" + escape(", ".join(selected.get("buy_tomorrow", [])) or "无保存记录") + "</p>")
        parts.append("<table><tr><th>日期</th><th>有记录的停止阶段</th><th>各轮状态/原因</th></tr>")
        for row in case["history"]["timeline"]:
            summary = "；".join(s["stage"] + ": " + s["status"] + (" / " + str(s["reason"]) if "reason" in s else "") for s in row["stages"])
            parts.append(f"<tr><td>{escape(row['date'])}</td><td>{escape(row['first_recorded_stop'] or '未记录排除/需看后续')}</td><td>{escape(summary)}</td></tr>")
        parts.append("</table><h3>涨前特征首次出现日期（不是买入建议）</h3><pre>" + escape(json.dumps(case.get("first_feature_signal_dates", {}), ensure_ascii=False, indent=2)) + "</pre>")
        parts.append("<h3>当前冻结Exit引擎的首次价格保护信号（不是过去实际提醒）</h3><pre>" +
            escape(json.dumps(case.get("profit_replay", {}).get("first_alert_by_action", {}), ensure_ascii=False, indent=2)) + "</pre>")
        parts.append("<details><summary>完整日志、原始特征、标签与限制</summary><pre>" + escape(json.dumps(case, ensure_ascii=False, indent=2)) + "</pre></details></section>")
    return "".join(parts) + "</html>"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tickers", required=True, help="Comma-separated US stock tickers")
    parser.add_argument("--asof", default=datetime.now(ET).date().isoformat())
    parser.add_argument("--event-start", help="Optional rally anchor date; otherwise label largest mature rally")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if date.fromisoformat(args.asof) > datetime.now(ET).date():
        raise ValueError("FUTURE_ASOF")
    if args.event_start and date.fromisoformat(args.event_start) > date.fromisoformat(args.asof):
        raise ValueError("FUTURE_EVENT_START")
    cfg = json.loads((ROOT / "forensics_config.json").read_text())
    for key in ("pre_rally_calendar_months", "rally_search_calendar_months", "rally_horizon_sessions",
                "breakout_lookback_sessions", "warmup_bars", "max_tickers_per_report"):
        if not isinstance(cfg[key], int) or isinstance(cfg[key], bool) or cfg[key] < 1:
            raise ValueError("INVALID_FORENSICS_CONFIG:" + key)
    if cfg["warmup_bars"] < 252 or cfg["breakout_lookback_sessions"] >= cfg["warmup_bars"]:
        raise ValueError("INVALID_FORENSICS_WARMUP")
    for key in ("minimum_rally_return_pct", "volume_confirmation_rvol"):
        if not finite_positive(cfg[key]):
            raise ValueError("INVALID_FORENSICS_CONFIG:" + key)
    quant_cfg = json.loads((ROOT / "quant_config.json").read_text())
    exit_cfg = json.loads((ROOT / "exit_config.json").read_text())
    names = list(dict.fromkeys(valid_ticker(s) for s in args.tickers.split(",")))
    if not 1 <= len(names) <= cfg["max_tickers_per_report"]:
        raise ValueError("TICKER_COUNT_OUT_OF_RANGE")
    cases = []
    for symbol in names:
        try:
            cases.append(analyze(args.root, symbol, args.asof, cfg, quant_cfg, exit_cfg, args.event_start))
        except (sqlite3.Error, ValueError, TypeError, KeyError, OSError) as exc:
            cases.append({"ticker": symbol, "status": "FORENSICS_FAILED", "error_class": type(exc).__name__,
                          "history": {"timeline": [], "selected_dates": {}}})
    report = {"asof": args.asof, "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "OFFLINE_RESEARCH_ONLY", "cases": cases, "config": cfg,
        "exit_config_sha256": hashlib.sha256(json.dumps(exit_cfg, sort_keys=True).encode()).hexdigest(),
        "code_sha256": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in
                        ("stock_forensics.py", "selection_history.py", "exit_engine.py", "quant_ranking.py")},
        "network_requests": 0, "ai_calls": 0, "holdings_modified": False}
    folder = args.output or args.root / "data" / "forensics" / args.asof
    folder.mkdir(parents=True, exist_ok=True)
    for suffix, body in (("json", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)), ("html", render(report))):
        path = folder / ("stock-forensics." + suffix)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(body, encoding="utf-8")
        temporary.replace(path)
    for case in cases:
        with (folder / (case["ticker"] + "-pre-rally.csv")).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["date", "status", "signals", "raw_features_json"])
            for row in case.get("pre_rally_daily_features", []):
                writer.writerow([row["date"], row["status"], ";".join(row["signals"]), json.dumps(row["features"], ensure_ascii=False)])
    print(json.dumps({"output": str(folder), "cases": [{"ticker": c["ticker"], "status": c["status"]} for c in cases], "ai_calls": 0}))


if __name__ == "__main__":
    main()
