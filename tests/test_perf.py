# TM - #BAMCP-PERF - Giam token va thoi gian cho quy trinh phan tich hang ngay
"""Tieu chi nghiem thu #BAMCP-PERF. DB tam, khong goi mang.

Fixture "san xuat": TR 15 event, moi note 2000 ky tu (ticket muc 0: note su kien dai 1-2k ky tu, gui lai
o moi lan goi), tren nen gia lap cua HOM NAY. SMA20 / vr kiem tren nen M15 that BTCUSDT 05-07/11/2026.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_dashboard as td  # noqa: E402  dat BAMCP_DATA_ROOT ve thu muc tam truoc khi import server

import pydantic_core  # noqa: E402

import perf_logic  # noqa: E402
import server  # noqa: E402
import sqlite_db  # noqa: E402

M15 = 900_000
H1 = 3_600_000
H4 = 14_400_000
D1 = 86_400_000
def note(size: int) -> str:
    """Ghi chu dung `size` ky tu, khong co khoang trang o cuoi (server strip note khi luu)."""
    base = ("Nen M15 spread rong, vol 2.4x SMA20, dong o 70% than nen; phan ung: gia bat lai tu day TR, "
            "order flow: hap thu ban o 79,990. ") * (size // 50 + 1)
    return base[:size - 1] + "."


LONG_NOTE = note(2000)
EVENT_TYPES = ("SC", "AR", "ST", "ST_B", "UA", "mSOW", "SPRING", "TEST", "SOS", "LPS", "BU", "JAC",
               "SHAKEOUT", "PS", "SOW")
VOLATILE = {"generated_at", "last_closed_bar_age_minutes", "m5_age_minutes", "checked_at", "computed_at",
            "completion_pct", "age_minutes", "elapsed_ms", "size_chars", "refreshed_at"}


def run(coro):
    return asyncio.run(coro)


def stable(obj):
    """Bo cac truong doi theo dong ho (tuoi nen, gio tao) truoc khi so sanh hai lan goi."""
    if isinstance(obj, dict):
        return {k: stable(v) for k, v in obj.items() if k not in VOLATILE}
    if isinstance(obj, list):
        return [stable(v) for v in obj]
    return obj


def old_text(value) -> str:
    """Text content cua SDK truoc #BAMCP-PERF: pydantic indent=2."""
    return pydantic_core.to_json(value, fallback=str, indent=2).decode()


def wipe_metrics():
    with sqlite_db.connect(server.SQLITE_PATH) as conn:
        conn.execute("DELETE FROM tool_metrics")


class PerfBase(td.Base):
    """Nen gia lap ket thuc o nen vua dong (gia 80000 +-5) cho 5m / 15m / 1h / 4h."""

    def setUp(self):
        super().setUp()
        wipe_metrics()
        for tf, span, count in (("5m", 300_000, 300), ("15m", M15, 400), ("1h", H1, 200), ("4h", H4, 120)):
            self.klines.upsert(self.symbol, tf, td.flat_rows(span, count))
        self.m15 = td.flat_rows(M15, 400)

    def plan_today(self, events: int = 15, created_ago_ms: int = 2 * H1) -> dict:
        """TR 15 event note 2000 ky tu + 1 setup + 1 kich ban, TR tao truoc 2 gio (de update sau do)."""
        bars = self.m15[-(events * 4 + 10):]
        tr = {"timeframe": "15m", "tr_high": 80500, "tr_low": 79500, "since": bars[0][0],
              "note": note(1500), "redraw_rule": "M15 dong ngoai 79500-80500",
              "phases": [{"phase": "A", "start": bars[0][0], "note": note(900)}],
              "events": [{"type": kind, "t": bars[2 + i * 4][0], "price": 80000, "note": LONG_NOTE}
                         for i, kind in enumerate(EVENT_TYPES[:events])]}
        setup = {"direction": "long", "zone_low": 79900, "zone_high": 79990, "trigger_type": "rejection",
                 "trigger_params": {"max_vol_mult": 0.8}, "entry": 79950, "stop": 79700, "target": 80600,
                 "invalidate_level": 79750, "note": note(1200), "branch": "range", "entry_event": "TEST"}
        saved = server.save_setups(self.symbol, [setup])
        self.assertEqual(saved["rejected"], [])
        scenario = {"kind": "main", "label": "KB chinh", "setup_codes": saved["codes"],
                    "points": [{"t": {"bars": 1, "tf": "15m"}, "price": 80000, "note": note(500)},
                               {"t": {"bars": 8, "tf": "15m"}, "price": 80400}],
                    "condition": note(700)}
        created = int(time.time() * 1000) - created_ago_ms
        with mock.patch.object(server.PLANS, "now_ms", return_value=created):
            out = server.save_scenarios(self.symbol, [scenario], tr=tr)
        self.assertEqual(out["rejected"], [])
        return out


# ---------------------------------------------------------------- logic thuan

class RoundingTest(unittest.TestCase):
    def test_rules_by_key(self):
        out = perf_logic.round_payload({
            "vol_ratio": 2.34567, "close_pct": 71.23456, "imbalance": -0.123456, "score": 3.14159,
            "dist_pct": 0.98765, "volume": 1234.56789, "buy_vol": 1.23456, "qty_now": 0.0012345,
            "vol_avg": [1234.5678, None, 0.4567], "price": 91234.56789, "high": 0.123456789,
            "count": 3, "flag": True, "buffer_pct": 0.005, "liq_safety_pct": 80.0})
        self.assertEqual(out["vol_ratio"], 2.35)
        self.assertEqual(out["close_pct"], 71.23)
        self.assertEqual(out["imbalance"], -0.12)
        self.assertEqual(out["score"], 3.14)
        self.assertEqual(out["dist_pct"], 0.99)
        self.assertEqual(out["volume"], 1234.568)
        self.assertEqual(out["buy_vol"], 1.235)
        self.assertEqual(out["qty_now"], 0.0012, "so nho giu 2 chu so co nghia")
        self.assertEqual(out["vol_avg"], [1234.6, None, 0.46])
        self.assertEqual(out["price"], 91234.56789, "gia giu nguyen")
        self.assertEqual(out["high"], 0.123456789)
        self.assertIs(out["flag"], True)
        self.assertEqual(out["count"], 3)
        self.assertEqual(out["buffer_pct"], 0.005, "gia tri cau hinh nho khong bi lam tron thanh 0.01")
        self.assertEqual(out["liq_safety_pct"], 80.0)

    def test_candle_columns(self):
        out = perf_logic.round_payload({"candle_columns": ["t", "o", "h", "l", "c", "v", "is_closed", "vr"],
                                        "candles": [[1, 91234.56, 91300.1, 91200.0, 91250.5, 12.345678, 1,
                                                     2.34567]]})
        self.assertEqual(out["candles"][0], [1, 91234.56, 91300.1, 91200.0, 91250.5, 12.346, 1, 2.35])

    def test_reformat_text_same_json_after_rounding(self):
        payload = {"a": [1.234567, {"vol_ratio": 1.98765}], "s": "Đứng ngoài", "n": None}
        text = perf_logic.reformat_text(old_text(payload), compact=True, round_floats=True)
        self.assertNotIn("\n", text)
        self.assertIn("Đứng ngoài", text, "ensure_ascii=False")
        self.assertEqual(json.loads(text), perf_logic.round_payload(payload))
        self.assertEqual(perf_logic.reformat_text("khong phai json", compact=True, round_floats=True),
                         "khong phai json")


class NoteCutterTest(unittest.TestCase):
    def test_short_keeps_recent_and_counts(self):
        now = 10 * D1
        tr = {"updated_at": now - 2 * D1, "note": "x" * 500,
              "events": [{"note": "a" * 500, "updated_at": now - 2 * D1},
                         {"note": "b" * 500, "updated_at": now - H1},
                         {"note": "short", "updated_at": now - 2 * D1}],
              "phases": [{"phase": "A", "note": "p" * 300}],
              "prob_evidence": [{"factor": "htf_trend", "note": "e" * 300}]}
        cutter = perf_logic.NoteCutter("short", 160, now - D1)
        out = cutter.tr(tr)
        self.assertEqual(out["note"], "x" * 160 + "…")
        self.assertEqual(out["events"][0]["note"], "a" * 160 + "…")
        self.assertEqual(out["events"][1]["note"], "b" * 500, "event cap nhat trong 24h giu day du")
        self.assertEqual(out["events"][2]["note"], "short")
        self.assertEqual(out["phases"][0]["note"], "p" * 160 + "…", "pha khong co updated_at theo TR")
        self.assertEqual(cutter.count, 4)
        self.assertEqual(tr["note"], "x" * 500, "khong sua dau vao (core chart nam trong cache)")

    def test_none_drops_keys_and_scope(self):
        cutter = perf_logic.NoteCutter("none", 160, 0)
        out = cutter.payload({"setups": [{"note": "n", "label": "L"}],
                              "scenarios": [{"condition": "c", "label": "S", "points": [{"t": 1, "note": "p"}]}],
                              "tr": {"note": "t", "redraw_rule": "r", "events": [{"note": "e", "label": "SC#1"}]}})
        self.assertNotIn("note", out["setups"][0])
        self.assertEqual(out["setups"][0]["label"], "L")
        self.assertNotIn("condition", out["scenarios"][0])
        self.assertNotIn("note", out["scenarios"][0]["points"][0])
        self.assertEqual(out["tr"]["redraw_rule"], "r", "khong cat redraw_rule")
        self.assertNotIn("note", out["tr"]["events"][0])
        self.assertEqual(cutter.count, 5)


class NoteLimiterTest(unittest.TestCase):
    def test_modes(self):
        rows = [{"ref": "SPRING#1", "note": "x" * 1830}, {"type": "sos", "note": "ok"}]
        warn = perf_logic.NoteLimiter({"event": 400}, "warn")
        self.assertIs(warn.items(rows, "event", lambda i, e: perf_logic.event_label(i, e))[0], rows[0])
        self.assertEqual(warn.warnings, ["note SPRING#1 dài 1830 > 400 ký tự"])
        cut = perf_logic.NoteLimiter({"event": 400}, "truncate")
        self.assertEqual(len(cut.items(rows, "event", lambda i, e: "x")[0]["note"]), 400)
        self.assertEqual(len(cut.warnings), 1)
        off = perf_logic.NoteLimiter({"event": 400}, "off")
        self.assertIs(off.items(rows, "event", lambda i, e: "x"), rows)
        self.assertEqual(off.warnings, [])


class CompactViewTest(unittest.TestCase):
    def test_walls_filter(self):
        walls = [{"price": 100, "side": "BID", "status": "ACTIVE", "distance_pct": -1},
                 {"price": 100, "side": "BID", "status": "FADED", "distance_pct": -1},
                 {"price": 105, "side": "ASK", "status": "PULLED", "distance_pct": 2},
                 {"price": 101, "side": "ASK", "status": "FADED", "distance_pct": 0.5},
                 {"price": 90, "side": "BID", "status": "CONSUMED", "distance_pct": -3}]
        out = perf_logic.walls_filter(walls, 2)
        self.assertEqual([(w["price"], w["status"]) for w in out], [(100, "ACTIVE"), (101, "FADED"), (105, "PULLED")])
        self.assertIs(perf_logic.walls_filter(walls, 0), walls)

    def test_sq9_and_windows(self):
        sq9 = perf_logic.sq9_compact({"anchors_used": [1], "zones": [{"mid": 1, "sources": ["a"]}],
                                      "warnings": ["w1", "w2"], "note": "n"})
        self.assertEqual(sq9, {"zones": [{"mid": 1}], "note": "n", "warnings_count": 2})
        win = perf_logic.windows_compact({"windows": [{"from": "a", "to": "b", "peak": "a", "score": 5, "days": 2,
                                                       "hit_count": 4, "hits": [1, 2, 3, 4]}]}, 2)
        self.assertEqual(win["windows"], [{"from": "a", "to": "b", "peak": "a", "score": 5, "hit_count": 4,
                                           "hits": [1, 2]}])

    def test_metrics_sessions(self):
        rows = [{"ts": t, "tool": tool, "symbol": "BTCUSDT", "response_chars": 100, "elapsed_ms": ms, "error": None}
                for t, tool, ms in ((0, "a", 10), (60_000, "b", 30), (9 * 60_000, "a", 20),
                                    (30 * 60_000, "a", 40))]
        out = perf_logic.metrics_summary(rows, 600_000, str)
        self.assertEqual(out["total"]["calls"], 4)
        self.assertEqual(out["total"]["p95_ms"], 40)
        self.assertEqual(out["sessions_total"], 2)
        self.assertEqual(out["sessions"][1]["calls"], 3, "cach nhau < 10 phut la mot phien")
        self.assertEqual(out["by_tool"][0]["tool"], "a")


# ---------------------------------------------------------------- R1 + R8: lop MCP

class McpFormatTest(PerfBase):
    def call(self, name, args):
        return run(server.mcp.call_tool(name, args))

    def assert_same_after_rounding(self, name, args, direct):
        result = self.call(name, args)
        text = result.content[0].text
        self.assertNotIn("\n", text, "JSON gon, khong thut le")
        expected = perf_logic.round_payload(json.loads(old_text(direct)))
        self.assertEqual(stable(json.loads(text)), stable(expected))
        self.assertEqual(stable(result.structured_content), stable(expected))
        return text

    def test_get_rules_get_context_get_chart_data_same_json(self):
        self.plan_today()
        sym = self.symbol
        self.assert_same_after_rounding("get_rules", {"symbol": sym}, server.get_rules(symbol=sym))
        self.assert_same_after_rounding("get_context", {"symbol": sym, "timeframes": ["4h", "1h", "15m"]},
                                        server.get_context(symbol=sym, timeframes=["4h", "1h", "15m"]))
        direct = run(server.get_chart_data(sym, "15m", 96))
        self.assert_same_after_rounding("get_chart_data", {"symbol": sym, "timeframe": "15m", "bars": 96}, direct)

    def test_compact_json_halves_candle_heavy_payload(self):
        """Ticket muc 0: 15m 300 nen ton token vi moi so mot dong. Khong co ke hoach thi phan lon la nen."""
        direct = run(server.get_chart_data(self.symbol, "15m", 300))
        text = self.call("get_chart_data", {"symbol": self.symbol, "timeframe": "15m", "bars": 300}).content[0].text
        self.assertLess(len(text), len(old_text(direct)) * 0.55, f"{len(text)} / {len(old_text(direct))}")

    def test_metrics_recorded_and_summarised(self):
        self.call("get_rules", {"symbol": self.symbol})
        self.call("get_rules", {})
        with self.assertRaises(Exception):
            self.call("get_chart_data", {"symbol": self.symbol, "vol": "sai"})
        with sqlite_db.connect(server.SQLITE_PATH) as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM tool_metrics ORDER BY id")]
        self.assertEqual([r["tool"] for r in rows], ["get_rules", "get_rules", "get_chart_data"])
        self.assertEqual(rows[0]["symbol"], self.symbol)
        self.assertGreater(rows[0]["response_chars"], 100)
        self.assertNotEqual(rows[0]["args_hash"], rows[1]["args_hash"])
        self.assertIsNone(rows[0]["error"])
        self.assertIn("vol", rows[2]["error"])
        self.call("get_tool_metrics", {})
        out = server.get_tool_metrics(days=1)
        self.assertEqual(out["total"]["calls"], 3, "get_tool_metrics khong tu ghi vao so do")
        self.assertEqual(out["total"]["errors"], 1)
        self.assertEqual({t["tool"] for t in out["by_tool"]}, {"get_rules", "get_chart_data"})
        self.assertEqual(out["sessions_total"], 1)
        self.assertEqual(server.get_tool_metrics(days=1, symbol=self.symbol)["total"]["calls"], 2)

    def test_admin_metrics_table(self):
        import admin
        self.assertEqual(admin._metrics_block(None), "")
        self.assertIn("Chưa có lời gọi", admin._metrics_block(server._admin_metrics()))
        self.call("get_rules", {"symbol": self.symbol})
        block = admin._metrics_block(server._admin_metrics())
        self.assertIn("<code>get_rules</code>", block)
        self.assertIn("1 lời gọi", block)

    def test_metrics_failure_never_breaks_tool(self):
        with mock.patch.object(server, "_metrics_store", side_effect=RuntimeError("db hong")):
            result = self.call("get_rules", {"symbol": self.symbol})
        self.assertEqual(json.loads(result.content[0].text)["symbol"], self.symbol)


# ---------------------------------------------------------------- R2 / R3 / R4: get_chart_data

class ChartPerfTest(PerfBase):
    def size(self, value) -> int:
        return len(perf_logic.dumps(perf_logic.round_payload(value)))

    def test_default_unchanged_keys(self):
        out = run(server.get_chart_data(self.symbol, "1h", 96))
        self.assertIn("vol_avg", out)
        self.assertEqual(out["candle_columns"], ["t", "o", "h", "l", "c", "v", "is_closed"])
        self.assertIs(out["candles"][-1][6], True)
        for key in ("range", "notes_truncated"):
            self.assertNotIn(key, out)

    def test_candles_ratio_small_and_without_plan(self):
        self.plan_today()
        full = run(server.get_chart_data(timeframe="1h", bars=96))
        lean = run(server.get_chart_data(timeframe="1h", bars=96, include="candles", vol="ratio"))
        for key in ("tr", "setups", "scenarios", "markers", "vol_avg", "positions", "prob_history"):
            self.assertNotIn(key, lean)
        for key in ("symbol", "timeframe", "date", "dashboard_url", "freshness"):
            self.assertIn(key, lean)
        self.assertEqual(lean["candle_columns"][-1], "vr")
        self.assertEqual(len(lean["candles"]), 96)
        self.assertIn(lean["candles"][-1][6], (0, 1))
        self.assertNotIsInstance(lean["candles"][-1][6], bool)
        reduction = 1 - self.size(lean) / self.size(full)
        self.assertGreaterEqual(reduction, 0.85, f"chi giam {reduction:.0%}")

    def test_vol_none_and_bad_values(self):
        out = run(server.get_chart_data(timeframe="1h", bars=10, vol="none"))
        self.assertNotIn("vol_avg", out)
        self.assertNotIn("vol_spike", out)
        self.assertEqual(len(out["candles"][0]), 7)
        for kw in ({"vol": "x"}, {"notes": "x"}, {"include": "candles,abc"}):
            with self.assertRaises(ValueError):
                run(server.get_chart_data(timeframe="1h", **kw))

    def test_notes_short_none_full(self):
        self.plan_today()
        with mock.patch.dict(server.PERF, {"note_full_hours": 0}):
            short = run(server.get_chart_data(timeframe="15m", bars=20, include="tr,plan", notes="short"))
            none = run(server.get_chart_data(timeframe="15m", bars=20, include="tr,plan", notes="none"))
        full = run(server.get_chart_data(timeframe="15m", bars=20, include="tr,plan"))
        self.assertTrue(all(len(e["note"]) == 161 for e in short["tr"]["events"]))
        self.assertEqual(len(short["tr"]["note"]), 161)
        self.assertEqual(len(short["setups"][0]["note"]), 161)
        self.assertEqual(len(short["scenarios"][0]["condition"]), 161)
        # 15 event + tr.note + 1 pha + setup + condition + 1 diem kich ban
        self.assertEqual(short["notes_truncated"], 20)
        self.assertEqual(short["tr"]["redraw_rule"], full["tr"]["redraw_rule"])
        self.assertEqual([e["label"] for e in short["tr"]["events"]], [e["label"] for e in full["tr"]["events"]])
        self.assertTrue(all("note" not in e for e in none["tr"]["events"]))
        self.assertNotIn("notes_truncated", full)
        self.assertEqual(len(full["tr"]["events"][0]["note"]), 2000)
        # Moi cap nhat trong 24h (mac dinh) thi giu day du
        recent = run(server.get_chart_data(timeframe="15m", bars=20, include="tr", notes="short"))
        self.assertEqual(len(recent["tr"]["events"][0]["note"]), 2000)
        # Cache chart dung chung dashboard khong bi cat theo
        again = run(server.get_chart_data(timeframe="15m", bars=20, include="tr,plan"))
        self.assertEqual(len(again["tr"]["note"]), 1500)

    def test_from_time_sma_padding_on_real_m15(self):
        self.klines.upsert(self.symbol, "15m", td.real_m15_rows("2026-11-07 16:00"))
        rows = td.real_m15_rows("2026-11-07 16:00")
        start = td.vn_ms("2026-11-07 08:00")
        out = run(server.get_chart_data(timeframe="15m", date="2026-11-07", include="candles", vol="ratio",
                                        from_time="2026-11-07 08:00"))
        self.assertEqual(out["range"]["from_t"], start)
        self.assertEqual(out["range"]["count"], 32)
        self.assertFalse(out["range"]["truncated"])
        index = [r[0] for r in rows].index(start)
        sma = sum(r[5] for r in rows[index - 20:index]) / 20
        self.assertEqual(out["candles"][0][7], round(rows[index][5] / sma, 2), "nen dau van du SMA20 (20 nen dem)")
        self.assertEqual(out["candles"][0][0], start, "khong tra nen dem")
        same = run(server.get_chart_data(timeframe="15m", date="2026-11-07", from_time=str(start)))
        self.assertEqual(len(same["vol_avg"]), len(same["candles"]))
        self.assertEqual(same["candles"][0][0], start, "epoch ms cung doc duoc")

    def test_from_time_truncated_at_500(self):
        self.klines.upsert(self.symbol, "15m", td.flat_rows(M15, 3000))
        out = run(server.get_chart_data(timeframe="15m", include="candles", vol="ratio",
                                        from_time=str(int(time.time() * 1000) - 30 * D1)))
        self.assertTrue(out["range"]["truncated"])
        self.assertLessEqual(out["range"]["count"], 500)

    def test_from_time_tr_update(self):
        self.plan_today()
        tr = server.PLANS.active_tr(self.symbol)
        out = run(server.get_chart_data(timeframe="15m", include="candles", from_time="tr_update"))
        self.assertEqual(out["range"]["from_t"], tr["since"], "TR chua tung update thi lay tr.since")
        server.update_tr(self.symbol, status="confirmed")
        tr = server.PLANS.active_tr(self.symbol)
        out = run(server.get_chart_data(timeframe="15m", include="candles", from_time="tr_update"))
        expected = tr["updated_at"] - 8 * M15
        self.assertLessEqual(out["range"]["from_t"], expected)
        self.assertGreater(out["range"]["from_t"] + M15, expected)


# ---------------------------------------------------------------- R5

class CompactToolsTest(PerfBase):
    def test_get_rules_compact(self):
        out = server.get_rules(symbol=self.symbol, compact=True)
        self.assertEqual(set(out), {"symbol", "rules", "min_rr", "orb_resolved"})
        self.assertEqual(set(out["orb_resolved"]), {"values"})
        full = server.get_rules(symbol=self.symbol)
        self.assertEqual(out["rules"], full["rules"])
        self.assertEqual(out["min_rr"], full["min_rr"])

    def test_get_today_status_compact(self):
        out = run(server.get_today_status(symbol=self.symbol, compact=True))
        for key in ("rules", "rules_scope"):
            self.assertNotIn(key, out)
        self.assertNotIn("rules", out["orb_status"])
        self.assertNotIn("sources", out["orb_status"])
        for key in ("can_trade", "can_trade_orb", "trades_taken", "trades_remaining", "realized_pnl",
                    "daily_stop_hit", "exchange", "off_plan", "rules_changed_today"):
            self.assertIn(key, out)
        self.assertEqual(set(out["notifications"]), {"totals", "failed"})
        full = run(server.get_today_status(symbol=self.symbol))
        self.assertIn("rules", full)
        self.assertIn("by_symbol", full["notifications"])


# ---------------------------------------------------------------- R6: get_analysis_pack

PACK_KEYS = {"meta", "rules", "today", "positions", "plan", "tr", "candles", "context", "htf_levels", "gann",
             "orderflow", "notes_truncated", "size_chars", "elapsed_ms"}


class AnalysisPackTest(PerfBase):
    def test_all_sections_and_size(self):
        self.plan_today()
        server.update_tr(self.symbol, status="confirmed")
        with mock.patch.dict(server.PERF, {"note_full_hours": 0}):
            result = run(server.mcp.call_tool("get_analysis_pack", {"symbol": self.symbol}))
        text = result.content[0].text
        pack = json.loads(text)
        self.assertEqual(set(pack), PACK_KEYS)
        self.assertEqual(set(pack["meta"]), {"symbol", "generated_at", "freshness", "dashboard_url"})
        self.assertEqual(set(pack["candles"]), {"15m", "1h", "4h"})
        self.assertEqual(pack["candles"]["15m"]["candle_columns"][-1], "vr")
        self.assertIn("range", pack["candles"]["15m"])
        self.assertEqual(len(pack["candles"]["1h"]["candles"]), 96)
        self.assertEqual(len(pack["candles"]["4h"]["candles"]), 60)
        self.assertLess(len(pack["candles"]["15m"]["candles"]), 20, "M15 tu lan update TR, khong phai tu tr.since")
        self.assertEqual(set(pack["rules"]), {"symbol", "rules", "min_rr", "orb_resolved"})
        self.assertNotIn("rules", pack["today"])
        self.assertEqual(pack["positions"], {"enabled": False, "positions": []})
        self.assertEqual(set(pack["plan"]), {"bias", "setups", "scenarios", "revisions"})
        self.assertEqual(len(pack["plan"]["setups"]), 1)
        self.assertEqual(len(pack["tr"]["events"]), 15)
        self.assertTrue(all(len(e["note"]) == 161 for e in pack["tr"]["events"]))
        self.assertIn("prob_history", pack["tr"])
        self.assertGreater(pack["notes_truncated"], 15)
        self.assertEqual(set(pack["context"]) & {"1w", "1d", "4h"}, {"1w", "1d", "4h"})
        self.assertIn("status", pack["orderflow"]) if "error" not in pack["orderflow"] else None
        self.assertEqual(pack["size_chars"], len(text))
        self.assertLessEqual(pack["size_chars"], 120_000)
        # Ca chuoi cu (cung du lieu) lon hon nhieu
        old = sum(len(old_text(x)) for x in (
            run(server.get_chart_data(self.symbol, "15m", 300)), run(server.get_chart_data(self.symbol, "1h", 96)),
            run(server.get_chart_data(self.symbol, "4h", 60)), server.get_setups(self.symbol, status="active"),
            server.get_rules(symbol=self.symbol), run(server.get_today_status(symbol=self.symbol))))
        self.assertLess(pack["size_chars"], old * 0.4, f"pack {pack['size_chars']} / chuoi cu {old}")

    def test_sections_and_error_isolation(self):
        self.plan_today()
        out = run(server.get_analysis_pack(self.symbol, sections="rules,tr"))
        self.assertEqual(set(out), {"meta", "rules", "tr", "notes_truncated", "size_chars", "elapsed_ms"})
        with mock.patch.object(server, "_pack_context", side_effect=RuntimeError("context hong")), \
                mock.patch.object(server, "_get_setups", side_effect=RuntimeError("setup hong")):
            out = run(server.get_analysis_pack(self.symbol, sections="context,gann,plan,candles,rules"))
        self.assertEqual(out["context"], {"error": "context hong"})
        self.assertIn("rules", out["rules"])
        self.assertIn("15m", out["candles"])
        self.assertEqual(out["plan"], {"error": "setup hong"}, "chi phan plan loi")
        with self.assertRaises(ValueError):
            run(server.get_analysis_pack(self.symbol, sections="rules,abc"))
        with self.assertRaises(ValueError):
            run(server.get_analysis_pack(""))

    def test_m15_without_tr_uses_bars(self):
        out = run(server.get_analysis_pack(self.symbol, sections="candles"))
        self.assertEqual(len(out["candles"]["15m"]["candles"]), 96)
        self.assertIn("note", out["candles"]["15m"])


# ---------------------------------------------------------------- R7: gioi han note khi ghi

class NoteLimitWriteTest(PerfBase):
    def test_warn_keeps_full_text(self):
        out = self.plan_today(events=2)
        self.assertTrue(any("dài 2000 > 400 ký tự" in w for w in out["warnings"]), out["warnings"])
        self.assertTrue(any("condition scenarios[0]" in w for w in out["warnings"]))
        tr = server.PLANS.active_tr(self.symbol)
        self.assertEqual(len(tr["events"][0]["note"]), 2000, "warn van luu du")
        upd = server.update_tr(self.symbol, update_events=[{"ref": "SC#1", "note": "y" * 1830}])
        self.assertIn("note SC#1 dài 1830 > 400 ký tự", upd["warnings"])

    def test_truncate_mode(self):
        self.plan_today(events=2)
        with mock.patch.dict(server.PERF, {"note_limit_mode": "truncate"}):
            upd = server.update_tr(self.symbol, note="z" * 1500,
                                   update_events=[{"ref": "SC#1", "note": "y" * 1830}])
            saved = server.save_setups(self.symbol, [{
                "direction": "long", "zone_low": 79900, "zone_high": 79990, "trigger_type": "rejection",
                "trigger_params": {"max_vol_mult": 0.8}, "entry": 79950, "stop": 79700, "target": 80600,
                "invalidate_level": 79750, "note": "n" * 900, "branch": "range", "entry_event": "TEST"}])
        tr = server.PLANS.active_tr(self.symbol)
        self.assertEqual(len(tr["note"]), 1200)
        self.assertEqual(len(next(e for e in tr["events"] if e["ref"] == "SC#1")["note"]), 400)
        self.assertTrue(any("đã cắt" in w for w in upd["warnings"]))
        self.assertEqual(len(server.SETUPS.get(saved["codes"][0])["note"]), 500)


if __name__ == "__main__":
    unittest.main()
