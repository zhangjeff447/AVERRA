"""One-time manual format revision from the frozen 2026-10-01 close report."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from phase5_entry import load_config
from price_plan import buy_plan
from shadow_daily_scheduler import render
from stock_agent import load_env, request_json


DAY = "2026-10-01"
KEY = "SHADOW_DAILY_UPDATED_2026-10-01_V4_PRICE_REFERENCES"
REPORT = ROOT / "data" / "shadow_daily" / DAY / "final.json"
STATE = ROOT / "data" / "shadow_daily_state.db"


def main():
    report = json.loads(REPORT.read_text())
    if (report.get("trading_date") != DAY or report.get("status") != "PIPELINE_COMPLETE" or
            report.get("market_data_as_of") != DAY or report.get("target_session") != "2026-10-02"):
        raise ValueError("FROZEN_REPORT_INVALID")
    with sqlite3.connect(f"file:{ROOT / 'data' / 'stock_agent.db'}?mode=ro", uri=True) as holdings:
        if holdings.execute("SELECT COUNT(*) FROM tracked_holdings WHERE status='HELD'").fetchone()[0] != 0:
            raise ValueError("LIVE_HOLDINGS_CHANGED_REVIEW_REQUIRED")
    with sqlite3.connect(STATE) as db:
        prior = db.execute("SELECT state,message_id FROM manual_telegram_revisions WHERE revision_key=?", (KEY,)).fetchone()
        if prior:
            print("ALREADY_ATTEMPTED", prior[0], prior[1])
            return
        run = db.execute("""SELECT state,telegram_message_id,completed_at FROM shadow_daily_runs
            WHERE run_type='SHADOW_DAILY' AND trading_date=?""", (DAY,)).fetchone()
        if not run or run[0] != "COMPLETE" or not isinstance(run[1], int) or not run[2]:
            raise ValueError("ORIGINAL_DAILY_RUN_NOT_COMPLETE")
        report["generated_at"] = run[2]
        report["portfolio"]["tracked_count"] = 0
        report["portfolio"]["holding_decisions"] = []
        thresholds = load_config()["thresholds"]
        for entry in report["entry_results"]:
            if entry["entry_state"] == "BUY_TOMORROW_CANDIDATE":
                entry["buy_plan"] = buy_plan({**entry, "target_session": report["target_session"]}, thresholds)
        message = ("📌 手动更新版：仅复用 2026-10-01 已完成的收盘数据；未重新扫描、未实时复核。\n\n"
                   + render(report))
        load_env(ROOT / ".env")
        token = os.environ.get("STOCK_TELEGRAM_BOT_TOKEN") or os.environ.get("STOCK_TELEGRAM_TOKEN")
        chat_id = os.environ.get("STOCK_TELEGRAM_CHAT_ID")
        if not token or not chat_id:
            raise ValueError("STOCK_BOT_CREDENTIALS_MISSING")
        with db:
            db.execute("""INSERT INTO manual_telegram_revisions
                (revision_key,trading_date,state,original_message_id,attempted_at)
                VALUES(?,?,'IN_FLIGHT',?,?)""",
                (KEY, DAY, run[1], datetime.now(timezone.utc).isoformat()))
        try:
            response = request_json(f"https://api.telegram.org/bot{token}/sendMessage",
                                    {"chat_id": chat_id, "text": message}, retry=False)
            message_id = (response.get("result") or {}).get("message_id") if response.get("ok") else None
            if not isinstance(message_id, int) or message_id <= 0:
                raise ValueError("TELEGRAM_SEND_UNCONFIRMED")
        except Exception as exc:
            with db:
                db.execute("UPDATE manual_telegram_revisions SET state='UNKNOWN' WHERE revision_key=?", (KEY,))
            print("TELEGRAM_SEND_UNKNOWN", type(exc).__name__)
            return
        with db:
            db.execute("""UPDATE manual_telegram_revisions SET state='SENT',message_id=?,completed_at=?
                WHERE revision_key=? AND state='IN_FLIGHT'""",
                (message_id, datetime.now(timezone.utc).isoformat(), KEY))
        print("TELEGRAM_SENT", message_id, "source_day", DAY, "target_day", report["target_session"])


if __name__ == "__main__":
    main()
