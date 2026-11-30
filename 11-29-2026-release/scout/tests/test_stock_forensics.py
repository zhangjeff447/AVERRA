import json
import sqlite3
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import patch

from market_regime import previous_session
from quant_screen import init_db
from selection_history import trace_history
from stock_forensics import months_before, next_session, prefix_features, profit_replay, rally_label, render, synthesis

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT / "forensics_config.json").read_text())
QUANT = json.loads((ROOT / "quant_config.json").read_text())
EXIT = json.loads((ROOT / "exit_config.json").read_text())


class SavedHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()
        self.path = self.root / "data" / "market_data.db"
        self.db = sqlite3.connect(self.path)
        init_db(self.db)
        with self.db:
            self.db.execute("INSERT INTO quant_runs VALUES(1,'2026-10-01T20:20:00Z','2026-10-01','{}',2,1,1,1,'live')")
            self.db.execute("INSERT INTO quant_scores VALUES(1,'GOOD',150,70,70,70,70,70,70,'{}','{}')")
            self.db.execute("INSERT INTO quant_failures VALUES(1,'BAD','insufficient_history')")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_saved_cutoff_and_missing_phase1_not_fabricated(self):
        before = self.path.read_bytes()
        report = trace_history(self.root, "GOOD", "2026-08-01", "2026-10-28")
        self.assertEqual(report["timeline"][0]["first_recorded_stop"], "PHASE2_RANK_CUTOFF")
        self.assertEqual(report["timeline"][0]["stages"][0]["status"], "HISTORICAL_PHASE1_NOT_LOGGED")
        self.assertEqual(report["selected_dates"]["quant_top100"], [])
        self.assertEqual(before, self.path.read_bytes())

    def test_actual_failure_reason_is_preserved(self):
        report = trace_history(self.root, "BAD", "2026-08-01", "2026-10-28")
        self.assertEqual(report["timeline"][0]["stages"][1]["reason"], "insufficient_history")

    def test_absence_does_not_imply_universe_rejection(self):
        report = trace_history(self.root, "ABSENT", "2026-08-01", "2026-10-28")
        self.assertIsNone(report["timeline"][0]["first_recorded_stop"])
        self.assertEqual(report["timeline"][0]["stages"][1]["status"], "NO_TICKER_RECORD")

    def test_later_backfilled_phase1_is_not_treated_as_original(self):
        with self.db:
            self.db.execute("CREATE TABLE universe_screen_runs(id INTEGER,asof TEXT,recorded_at TEXT)")
            self.db.execute("CREATE TABLE universe_screen_events(run_id INTEGER,ticker TEXT,outcome TEXT,reason TEXT,facts_json TEXT)")
            self.db.execute("INSERT INTO universe_screen_runs VALUES(1,'2026-10-01','2026-10-28T20:00:00Z')")
            self.db.execute("INSERT INTO universe_screen_events VALUES(1,'GOOD','UNIVERSE_REJECT','inactive_security','{}')")
        report = trace_history(self.root, "GOOD", "2026-08-01", "2026-10-28")
        self.assertEqual(report["timeline"][0]["stages"][0]["status"], "HISTORICAL_PHASE1_NOT_LOGGED")

    def test_mock_run_does_not_become_actual_history(self):
        with self.db:
            self.db.execute("INSERT INTO quant_runs VALUES(2,'2026-10-02T20:20:00Z','2026-10-02','{}',2,1,0,1,'mock')")
        report = trace_history(self.root, "GOOD", "2026-08-01", "2026-10-28")
        self.assertEqual(len(report["timeline"]), 1)

    def test_late_live_backfill_is_not_early_discovery_or_available_before_recording(self):
        with self.db:
            self.db.execute("INSERT INTO quant_runs VALUES(2,'2026-10-02T20:20:00Z','2026-09-30','{}',1,1,0,1,'live')")
            self.db.execute("INSERT INTO quant_scores VALUES(2,'GOOD',1,90,90,90,90,90,90,'{}','{}')")
        earlier = trace_history(self.root, "GOOD", "2026-08-01", "2026-10-01")
        self.assertEqual(len(earlier["timeline"]), 1)
        report = trace_history(self.root, "GOOD", "2026-08-01", "2026-10-28")
        summary = synthesis(report, [], {"anchor_date": "2026-10-01"}, {})
        self.assertEqual(summary["selection_timing_vs_rally_anchor"]["quant_top100"]["before_anchor"], [])
        self.assertEqual(summary["selection_timing_vs_rally_anchor"]["quant_top100"]["at_or_after_anchor"], ["2026-10-02"])

    def test_quant_cutoff_row_does_not_replace_timestamp_for_next_stage(self):
        with sqlite3.connect(self.root / "data" / "fundamental_data.db") as db:
            db.executescript((ROOT / "phase3_schema.sql").read_text())
            db.execute("INSERT INTO fundamental_runs VALUES(1,1,'2026-10-01','2026-10-01T20:21:00Z','{}','SEC',0,0,100,1)")
        report = trace_history(self.root, "GOOD", "2026-08-01", "2026-10-28")
        self.assertEqual(len(report["timeline"]), 1)


class PriceResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        days = [date(2026, 10, 28)]
        for _ in range(339):
            days.append(previous_session(days[-1]))
        days.reverse()
        cls.bars = []
        for i, day in enumerate(days):
            price = 50 * (1.001 ** i)
            cls.bars.append({"date": day.isoformat(), "open": price * .998, "high": price * 1.01,
                "low": price * .99, "close": price, "volume": 1_000_000 + i * 100,
                "source": "ALPACA_SIP", "quality_status": "OK"})
        cls.benchmarks = {name: deepcopy(cls.bars) for name in ("SPY", "QQQ")}

    def test_exact_calendar_two_months(self):
        self.assertEqual(months_before("2026-08-31", 2), "2026-06-30")
        self.assertEqual(months_before("2026-03-31", 1), "2026-02-28")

    def test_future_prices_cannot_change_earlier_features(self):
        cutoff = self.bars[280]["date"]
        original = prefix_features(self.bars, self.benchmarks, cutoff, CFG, QUANT)
        self.assertEqual(original["status"], "RECONSTRUCTED_CURRENT_DATA")
        changed = deepcopy(self.bars)
        for bar in changed[281:]:
            bar["close"] *= 10
            bar["volume"] *= 20
        self.assertEqual(original, prefix_features(changed, self.benchmarks, cutoff, CFG, QUANT))

    def test_insufficient_history_is_not_filled(self):
        result = prefix_features(self.bars[:20], self.benchmarks, self.bars[19]["date"], CFG, QUANT)
        self.assertEqual(result["status"], "FEATURES_UNAVAILABLE")
        self.assertIsNone(result["features"])

    def test_known_split_blocks_unverified_feature_reconstruction(self):
        result = prefix_features(self.bars, self.benchmarks, self.bars[280]["date"], CFG, QUANT,
            [{"action_date": self.bars[270]["date"]}])
        self.assertEqual(result["reason"], "corporate_action_adjustment_unverified")

    def test_no_rally_is_not_reported_as_a_winner(self):
        self.assertEqual(rally_label(self.bars, "2026-10-28", CFG)["status"], "NO_QUALIFYING_MATURE_RALLY")

    def test_hindsight_label_separate_from_prefix_signal(self):
        changed = deepcopy(self.bars)
        for i in range(300, 321):
            changed[i]["close"] *= 1 + (i-300) * .02
        result = rally_label(changed, "2026-10-28", CFG, self.bars[300]["date"])
        self.assertEqual(result["status"], "HINDSIGHT_LABEL_ONLY")
        self.assertTrue(result["not_detectable_at_anchor_from_this_label"])

    def test_exit_replay_no_future_bars_and_next_open_only(self):
        label = {"status": "HINDSIGHT_LABEL_ONLY", "anchor_date": self.bars[330]["date"]}
        def reviewer(bars, benchmarks, position, context, asof, cfg):
            self.assertTrue(all(row["date"] <= asof for row in bars))
            self.assertTrue(all(row["date"] <= asof for series in benchmarks.values() for row in series))
            self.assertEqual(context["events"], [])
            return {"action": "TRIM_CANDIDATE", "reason": "TEST", "reasons": ["TEST"]}
        with patch("stock_forensics.exit_review", side_effect=reviewer):
            report = profit_replay("ABC", self.bars, self.benchmarks, label, EXIT, [])
        first = report["first_alert_by_action"]["TRIM_CANDIDATE"]
        self.assertEqual(first["next_session_reference"]["date"], next_session(first["date"]))
        self.assertEqual(report["hypothetical_entry"]["entry_date"], next_session(label["anchor_date"]))
        self.assertEqual(report["decisions"][-1]["next_session_reference"]["status"], "PENDING_OR_MISSING_OPEN")

    def test_html_escapes_external_strings(self):
        page = render({"asof": "2026-10-28", "cases": [{"ticker": "<script>", "status": "TEST",
                       "history": {"timeline": [], "selected_dates": {}}}]})
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)

    def test_selection_after_rally_is_not_early_discovery(self):
        summary = synthesis({"selected_dates": {"quant_top100": ["2026-10-28"]},
            "log_date_range": ["2026-09-22", "2026-10-28"], "timeline": []}, [],
            {"anchor_date": "2026-09-30"}, {})
        self.assertEqual(summary["selection_timing_vs_rally_anchor"]["quant_top100"]["before_anchor"], [])
        self.assertTrue(any("不算提前发现" in note for note in summary["notes"]))

    def test_logs_starting_after_rally_do_not_prove_missed_selection(self):
        summary = synthesis({"selected_dates": {}, "log_date_range": ["2026-09-22", "2026-10-28"],
                             "timeline": []}, [], {"anchor_date": "2026-06-12"}, {})
        self.assertTrue(any("不能据此判断" in note for note in summary["notes"]))


if __name__ == "__main__":
    unittest.main()
