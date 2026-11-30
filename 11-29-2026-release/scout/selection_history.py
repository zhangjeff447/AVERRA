"""Explain saved screening decisions without reconstructing absent historical logs."""
import json
import sqlite3
from contextlib import ExitStack
from pathlib import Path
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def recording_day(stamp):
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        return parsed.astimezone(ET).date().isoformat() if parsed.tzinfo is not None else None
    except (ValueError, TypeError, AttributeError):
        return None


def table(db, name):
    return db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE name=? AND type IN ('table','view')", (name,)).fetchone() is not None


def _json(value):
    try:
        return json.loads(value or "null")
    except (ValueError, TypeError):
        return {"status": "MALFORMED_SAVED_JSON"}


def trace_history(root, ticker, start, end):
    """Saved live runs only; absence never proves an old universe exclusion."""
    root = Path(root)
    report_cutoff = datetime.combine(date.fromisoformat(end), time.max, ET).isoformat()
    with ExitStack() as stack:
        databases = {}
        for key, name in (("market", "market_data.db"), ("fundamental", "fundamental_data.db"),
                          ("research", "research_data.db"), ("entry", "entry_data.db"),
                          ("shadow", "shadow_daily_results.db")):
            path = root / "data" / name
            if not path.is_file():
                databases[key] = None
                continue
            db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            stack.callback(db.close)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            databases[key] = db
        market, fundamental, research, entry, shadow = (databases[k] for k in databases)
        if not table(market, "quant_runs"):
            return {"ticker": ticker, "status": "HISTORICAL_LOG_UNAVAILABLE", "timeline": []}
        rows = market.execute("""SELECT id,asof,scanned_at,config_json FROM quant_runs
            WHERE asof>=? AND asof<=? AND data_mode='live' AND julianday(scanned_at)<=julianday(?)
            ORDER BY asof,id""", (start, end, report_cutoff)).fetchall()
        coverage = market.execute("SELECT MIN(asof),MAX(asof) FROM quant_runs WHERE data_mode='live'").fetchone()
        recording_coverage = market.execute("SELECT MIN(scanned_at),MAX(scanned_at) FROM quant_runs WHERE data_mode='live'").fetchone()
        timeline = []
        for run in rows:
            day = run["asof"]
            stages = []
            if table(market, "universe_screen_events"):
                audit = market.execute("""SELECT e.*,r.recorded_at FROM universe_screen_events e
                    JOIN universe_screen_runs r ON e.run_id=r.id WHERE e.ticker=? AND r.asof=?
                    AND r.recorded_at<=? ORDER BY r.recorded_at DESC,r.id DESC LIMIT 1""",
                    (ticker, day, run["scanned_at"])).fetchone()
            else:
                audit = None
            stages.append({"stage": "PHASE1", "status": audit["outcome"] if audit else "HISTORICAL_PHASE1_NOT_LOGGED",
                "reason": audit["reason"] if audit else "旧汇总日志不能证明该股当时的排除原因",
                "facts": _json(audit["facts_json"]) if audit else None,
                "recorded_at": audit["recorded_at"] if audit else None})
            score = market.execute("SELECT * FROM quant_scores WHERE run_id=? AND ticker=?", (run["id"], ticker)).fetchone()
            failure = market.execute("SELECT reason FROM quant_failures WHERE run_id=? AND ticker=?", (run["id"], ticker)).fetchone()
            stop = None
            if audit and audit["outcome"] != "PASSED_PHASE1":
                stop = "PHASE1"
            if failure:
                stages.append({"stage": "PHASE2", "status": "DATA_OR_CALCULATION_REJECT", "reason": failure[0]})
                stop = stop or "PHASE2"
            elif score:
                features = _json(score["features_json"])
                components = {name: score[name + "_score"] for name in
                              ("momentum", "relative_strength", "technical", "volume", "risk")}
                cutoff = market.execute("SELECT quant_score FROM quant_scores WHERE run_id=? AND rank=100",
                                        (run["id"],)).fetchone()
                saved_config = _json(run["config_json"]) or {}
                weights = saved_config.get("component_weights", {})
                stages.append({"stage": "PHASE2", "status": "TOP100" if score["rank"] <= 100 else "OUTSIDE_TOP100",
                    "recorded_at": run["scanned_at"],
                    "rank": score["rank"], "quant_score": score["quant_score"], "component_scores": components,
                    "weighted_component_contributions": {name: round(value * weights[name], 4)
                        for name, value in components.items() if name in weights},
                    "score_gap_vs_rank100": round(score["quant_score"] - cutoff[0], 4) if cutoff else None,
                    "reason": "真实保存的排名门槛为Top100；单个指标不等于被筛原因",
                    "raw_features": features})
                if score["rank"] > 100:
                    stop = stop or "PHASE2_RANK_CUTOFF"
                if stop == "PHASE1":
                    stages.append({"stage": "AUDIT", "status": "PHASE1_PHASE2_SCOPE_DIFFERENCE",
                        "reason": "Phase1排除但Phase2独立评分仍有结果；保留两条真实记录，不伪造单一路径"})
            else:
                stages.append({"stage": "PHASE2", "status": "NO_TICKER_RECORD",
                               "reason": "无逐股记录，不能推断当时未在Universe或从未被选中过"})
            f_run = (fundamental.execute("SELECT id,scanned_at FROM fundamental_runs WHERE quant_run_id=? AND julianday(scanned_at)<=julianday(?) ORDER BY id DESC LIMIT 1",
                     (run["id"], report_cutoff)).fetchone() if table(fundamental, "fundamental_runs") else None)
            if f_run:
                f = fundamental.execute("SELECT * FROM fundamental_scores WHERE run_id=? AND ticker=?",
                                        (f_run[0], ticker)).fetchone()
                if f:
                    rejected = f["data_quality_status"] == "DATA_QUALITY_REJECT"
                    cutoff = fundamental.execute("SELECT candidate_score FROM fundamental_scores WHERE run_id=? AND candidate_rank=30",
                                                 (f_run[0],)).fetchone()
                    stages.append({"stage": "PHASE3", "status": "DATA_QUALITY_REJECT" if rejected else
                        "CANDIDATE_TOP30" if f["candidate_rank"] <= 30 else "OUTSIDE_CANDIDATE_TOP30",
                        "candidate_rank": f["candidate_rank"], "candidate_score": f["candidate_score"],
                        "recorded_at": f_run["scanned_at"],
                        "fundamental_score": f["fundamental_score"], "confidence": f["confidence"],
                        "coverage_pct": f["coverage_pct"], "flags": _json(f["flags_json"]),
                        "score_gap_vs_rank30": round(f["candidate_score"] - cutoff[0], 4) if cutoff else None,
                        "missing_fields": _json(f["missing_json"]), "explanation": _json(f["explanation_json"])})
                    if rejected or f["candidate_rank"] > 30:
                        stop = stop or "PHASE3"
            r_run = (research.execute("SELECT id,created_at FROM research_runs WHERE quant_run_id=? AND julianday(created_at)<=julianday(?) ORDER BY id DESC LIMIT 1",
                     (run["id"], report_cutoff)).fetchone() if table(research, "research_runs") else None)
            if r_run:
                r = research.execute("SELECT * FROM research_priority WHERE run_id=? AND ticker=?", (r_run[0], ticker)).fetchone()
                if r:
                    stages.append({"stage": "PHASE4_PRIORITY", "status": "AI_PRIORITY_TOP15" if r["priority_rank"] <= 15 else "OUTSIDE_AI_TOP15",
                        "recorded_at": r_run["created_at"],
                        "rank": r["priority_rank"], "priority_score": r["priority_score"], "reasons": _json(r["reasons_json"])})
                    if r["priority_rank"] > 15:
                        stop = stop or "PHASE4_PRIORITY"
            if table(shadow, "snapshots"):
                s = shadow.execute("SELECT * FROM snapshots WHERE trading_date=? AND ticker=? AND julianday(recorded_at)<=julianday(?)", (day, ticker, report_cutoff)).fetchone()
                if s:
                    stages.append({"stage": "FINAL_RESEARCH", "status": s["research_eligibility"],
                        "quality_tier": s["research_quality_tier"], "conviction": s["effective_conviction"],
                        "recorded_at": s["recorded_at"]})
                    artifact = root / "data" / "shadow_daily" / day / "eligibility.json"
                    if artifact.is_file():
                        try:
                            payload = json.loads(artifact.read_text())
                            saved = next((c for c in payload.get("cases", []) if c.get("ticker") == ticker), None)
                            if saved:
                                stages[-1]["saved_details"] = {key: saved.get(key) for key in
                                    ("reasons", "error_class", "entry_observation_allowed", "research_completed_at", "evidence_asof")}
                        except (OSError, ValueError, TypeError, AttributeError):
                            stages[-1]["saved_details_status"] = "ARTIFACT_UNREADABLE"
                    if s["research_eligibility"] not in {"FINAL_RESEARCH_AVAILABLE", "RESEARCH_LIMITED"}:
                        stop = stop or "PHASE4_RESEARCH_ELIGIBILITY"
            if table(entry, "entry_decisions"):
                e = entry.execute("""SELECT d.* FROM entry_decisions d JOIN entry_runs r ON r.id=d.run_id
                    WHERE r.asof=? AND d.ticker=? AND julianday(d.decided_at)<=julianday(?) ORDER BY r.id DESC LIMIT 1""", (day, ticker, report_cutoff)).fetchone()
                if e:
                    stages.append({"stage": "PHASE5_ENTRY", "status": e["entry_state"],
                        "entry_score": e["entry_score"], "decided_at": e["decided_at"],
                        "explanation": _json(e["explanation_json"]), "chase_risk": e["chase_risk"]})
                    if e["entry_state"] != "BUY_TOMORROW_CANDIDATE":
                        stop = stop or "PHASE5_ENTRY"
            timeline.append({"date": day, "quant_run_id": run["id"], "recorded_at": run["scanned_at"],
                             "evidence_kind": "SAVED_RECORD", "first_recorded_stop": stop, "stages": stages})
        selected = {"quant_top100": [], "candidate_top30": [], "buy_tomorrow": []}
        availability = {key: [] for key in selected}
        for item in timeline:
            statuses = {s["status"] for s in item["stages"]}
            for key, state in (("quant_top100", "TOP100"), ("candidate_top30", "CANDIDATE_TOP30"),
                               ("buy_tomorrow", "BUY_TOMORROW_CANDIDATE")):
                if state in statuses and item["date"] not in selected[key]:
                    selected[key].append(item["date"])
                match = next((s for s in item["stages"] if s["status"] == state), None)
                if match:
                    stamp = match.get("recorded_at") or match.get("decided_at")
                    availability[key].append({"scan_date": item["date"], "available_at": stamp,
                        "available_date_et": recording_day(stamp),
                        "recorded_after_scan_date": recording_day(stamp) != item["date"]})
        orphaned = []
        if table(market, "universe_screen_events"):
            for record in market.execute("""SELECT r.asof,r.recorded_at,e.outcome,e.reason,e.facts_json
                FROM universe_screen_events e JOIN universe_screen_runs r ON r.id=e.run_id
                WHERE e.ticker=? AND r.asof>=? AND r.asof<=? AND NOT EXISTS(
                SELECT 1 FROM quant_runs q WHERE q.asof=r.asof AND q.data_mode='live') ORDER BY r.asof,r.id""",
                (ticker, start, end)):
                orphaned.append({"date": record["asof"], "recorded_at": record["recorded_at"],
                    "outcome": record["outcome"], "reason": record["reason"], "facts": _json(record["facts_json"]),
                    "next_stage": "NO_COMPLETED_QUANT_RUN_RECORDED"})
        return {"ticker": ticker, "status": "SAVED_HISTORY_ONLY", "requested_start": start, "requested_end": end,
                "log_date_range": list(coverage), "selected_dates": selected, "timeline": timeline,
                "log_recording_date_range": [recording_day(v) for v in recording_coverage],
                "selected_availability": availability,
                "phase1_without_quant_run": orphaned,
                "limitations": ["没有记录不等于从未入选；不使用当前证券目录伪造历史Universe结果。",
                    "阶段排名门槛与个股指标相关性不同；报告不把某个弱指标直接说成被筛原因。"]}
