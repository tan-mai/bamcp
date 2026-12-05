# TM - #TREND-ZONE - Lọc xu hướng & vùng entry động
"""Tieu chi nghiem thu #TREND-ZONE. DB tam, nen tong hop, khong goi mang.

Muc 7 (so lieu audit 29/11-05/12) can du lieu that tren server: o day chi kiem cach cham tren nen tong hop
(AutoOutcomeTest trong test_dashboard va ReviewRulesTest duoi day).
"""
from __future__ import annotations

import asyncio
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_dashboard as td  # noqa: E402  dat BAMCP_DATA_ROOT ve thu muc tam truoc khi import server

import dashboard_logic  # noqa: E402
import entry_logic  # noqa: E402
import server  # noqa: E402
import sqlite_db  # noqa: E402
import tr_logic  # noqa: E402
import trend_zone  # noqa: E402

M5, M15, H1, H4, D1 = 300_000, 900_000, 3_600_000, 14_400_000, 86_400_000
PASS = {"would_pass": True, "rule_violations": [], "rr": 2.0, "trade_type": "scalp", "quota": "0/3"}
# Dinh thap dan + day thap dan: dinh 63400 -> 62600, day 61200 -> 60400 (+- rau nen)
DOWN = [64000, 62000, 63400, 61200, 62600, 60400, 61000]
# Dinh cao dan + day cao dan: dinh 62800 -> 63600, day 60600 -> 61400
UP = [60000, 62000, 60600, 62800, 61400, 63600, 63000]
WICK = 50


def zigzag(points: list[float], legs: int = 4) -> list[float]:
    path = [float(points[0])]
    for a, b in zip(points, points[1:]):
        path += [a + (b - a) * i / legs for i in range(1, legs + 1)]
    return path


def candles(path: list[float], start: int, span: int, wick: float = WICK, volume: float = 10.0) -> list[list]:
    """Nen tu chuoi gia dong. Rau dai o phia nen di toi, ngan o phia mo cua: dinh / day khong bi trung."""
    rows, prev = [], path[0]
    for i, close in enumerate(path):
        o = prev
        high, low = (close + wick, o - wick / 2) if close >= o else (o + wick / 2, close - wick)
        t = start + i * span
        rows.append([t, o, high, low, close, volume, t + span - 1])
        prev = close
    return rows


def aligned_start(span: int, count: int) -> int:
    now = int(time.time() * 1000)
    return (now // span - count - 1) * span


SHORT = {"direction": "short", "zone_low": 61800, "zone_high": 62000, "entry": 61750, "stop": 62300,
         "target": 60500, "invalidate_level": 62200, "trigger_type": "rejection",
         "trigger_params": {"max_vol_mult": 0.8}, "branch": "distribution", "entry_event": "LPSY"}
LONG = {"direction": "long", "zone_low": 60000, "zone_high": 60200, "entry": 60250, "stop": 59800,
        "target": 61500, "invalidate_level": 59900, "trigger_type": "spring", "branch": "accumulation",
        "entry_event": "SPRING", "m15_filter": False}


def sos_tr(**kw) -> dict:
    now = int(time.time() * 1000)
    return tr_logic.decorate_tr({
        "id": "tr-sos", "symbol": "BTCUSDT", "timeframe": "15m", "tr_high": 62000.0, "tr_low": 59000.0,
        "since": now - 3 * D1, "created_at": now - 2 * D1, "schematic": "accumulation", "status": "hypothesis",
        "events": [{"id": "e-sos", "type": "SOS", "t": now - D1, "price": 61900.0, "status": "confirmed"}],
        "phases": [], **kw})


def wipe_replan() -> None:
    with closing(sqlite_db.connect(server.SQLITE_PATH)) as conn, conn:
        conn.execute("DELETE FROM replan_events")


class Base(td.Base):
    def setUp(self):
        super().setUp()
        wipe_replan()
        self.addCleanup(wipe_replan)
        patcher = mock.patch.object(server.WATCHER, "notify_threadsafe")
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self, *setups, replace=False):
        return server.save_setups(self.symbol, list(setups), replace)

    def future_bars(self):
        """Kho nen bo qua nen chua dong theo gio that; test watcher can nen sau luc tao setup."""
        self.klines.now_ms = lambda: 10 ** 14

    def downtrend(self):
        """D va H4 cung LH+LL -> cong HTF short."""
        self.klines.upsert(self.symbol, "1d", candles(zigzag(DOWN), aligned_start(D1, 30), D1))
        self.klines.upsert(self.symbol, "4h", candles(zigzag(DOWN), aligned_start(H4, 30), H4))


# ---------------------------------------------------------------- logic thuan

class LogicTest(unittest.TestCase):
    def test_structure(self):
        self.assertEqual(trend_zone.structure([62206.9, 61479.0], [57256.5, 50818.9]),
                         {"trend": "down", "last_highs": [62206.9, 61479.0], "last_lows": [57256.5, 50818.9],
                          "rule": "LH+LL"})
        self.assertEqual(trend_zone.structure([1, 2, 3], [1, 2])["rule"], "HH+HL")
        self.assertEqual(trend_zone.structure([3, 2], [1, 2])["trend"], "range")
        self.assertIsNone(trend_zone.structure([3], [1, 2])["trend"], "thieu swing thi khong doan")

    def test_atr_wilder(self):
        flat = [{"high": 110, "low": 100, "close": 105} for _ in range(20)]
        self.assertAlmostEqual(trend_zone.atr(flat), 10.0)
        self.assertIsNone(trend_zone.atr(flat[:14]))
        # TR cua nen cuoi = 25 (gap tu close 105): ATR = (10 x 13 + 25) / 14
        jump = flat[:15] + [{"high": 130, "low": 125, "close": 128}]
        self.assertAlmostEqual(trend_zone.atr(jump), (10 * 13 + 25) / 14)

    def test_htf_gate_reason(self):
        d = {"last_highs": [62206.9, 61479.0], "last_lows": [57256.5, 50818.9]}
        gate = trend_zone.htf_gate({"w": "range", "d": "down", "h4": "down"}, {"d": d})
        self.assertEqual(gate, {"bias": "short", "gate_reason": "D down (LH 62206.9→61479) + H4 down"})
        self.assertEqual(trend_zone.htf_gate({"w": "up", "d": "up", "h4": "range"})["bias"], "long")
        self.assertEqual(trend_zone.htf_gate({"w": "down", "d": "range", "h4": "down"})["bias"], "neutral")

    def test_config_merge_and_clean(self):
        cfg = trend_zone.merge_cfg({"checks": {"zone_min_atr_h1": "x", "dist_max_atr_h4": 3}, "zzz": {}})
        self.assertEqual(cfg["checks"]["zone_min_atr_h1"], 0.5, "gia tri hong giu mac dinh")
        self.assertEqual(cfg["checks"]["dist_max_atr_h4"], 3.0)
        with self.assertRaisesRegex(ValueError, "webhook_url"):
            trend_zone.clean_cfg({"replan": {"webhook_url": "ftp://x"}})
        with self.assertRaisesRegex(ValueError, "khoa khong ho tro"):
            trend_zone.clean_cfg({"replan": {"nope": 1}})

    def test_ladder_validation(self):
        self.assertEqual(trend_zone.clean_ladder({"ladder_id": "btc-1", "tier": 2, "capital_pct": 40}),
                         {"ladder_id": "BTC-1", "tier": 2, "capital_pct": 40.0})
        for raw in ({"ladder_id": "a"}, {"ladder_id": "a", "tier": 4}, {"tier": 1}, {"ladder_id": "a b", "tier": 1},
                    {"capital_pct": 0}):
            with self.assertRaises(ValueError, msg=raw):
                trend_zone.clean_ladder(raw)


# ---------------------------------------------------------------- muc 1: xu huong theo cau truc, cong HTF

class StructureTest(Base):
    def test_get_context_structure_and_gate(self):
        """Nghiem thu 1: D va H4 dinh thap dan + day thap dan -> trend down, htf_gate short, setup moi bias short."""
        self.downtrend()
        with mock.patch.object(server, "_gann_trend", lambda sym: None):
            out = server.get_context(self.symbol, ["1d", "4h"])
            for tf in ("1d", "4h"):
                block = out["contexts"][tf]["structure"]
                self.assertEqual((block["trend"], block["rule"], block["source"]), ("down", "LH+LL", "fractal"), tf)
                self.assertEqual(block["last_highs"], [63450.0, 62650.0])
                self.assertEqual(block["last_lows"], [61150.0, 60350.0])
                self.assertGreater(out["contexts"][tf]["atr14"], 0)
            self.assertEqual(out["htf_gate"]["bias"], "short")
            self.assertEqual(out["htf_gate"]["gate_reason"], "D down (LH 63450→62650) + H4 down")
            saved = self.save(SHORT)
        self.assertEqual(saved["rejected"], [])
        htf = saved["saved"][0]["htf"]
        self.assertEqual((htf["d"], htf["h4"], htf["bias"]), ("down", "down", "short"))
        self.assertEqual(htf["gate_reason"], "D down (LH 63450→62650) + H4 down")

    def test_daily_uses_gann_swing_state_when_available(self):
        """Nhu BTC 05/12: D fractal dinh thap dan nhung day cao dan (mixed), swing_state Gann 1d = down ->
        1d.structure.trend = down, cap dinh van la swing fractal (gate_reason dung dang cua ticket)."""
        self.klines.upsert(self.symbol, "1d", candles(zigzag([64000, 62000, 63400, 61200, 62600, 61500, 62000]),
                                                      aligned_start(D1, 30), D1))
        self.klines.upsert(self.symbol, "4h", candles(zigzag(DOWN), aligned_start(H4, 30), H4))
        with mock.patch.object(server, "_gann_trend", lambda sym: None):
            plain = server.get_context(self.symbol, ["1d", "4h"])
        self.assertEqual(plain["contexts"]["1d"]["structure"]["trend"], "range")
        self.assertEqual(plain["htf_gate"]["bias"], "neutral")
        with mock.patch.object(server, "_gann_trend", lambda sym: "down"):
            out = server.get_context(self.symbol, ["1d", "4h"])
            trends = server._setup_trends(self.symbol)
        block = out["contexts"]["1d"]["structure"]
        self.assertEqual((block["trend"], block["source"]), ("down", "gann_swing_state"))
        self.assertEqual(block["rule"], "mixed (trend: gann swing_state 1d)")
        self.assertEqual(block["last_highs"], [63450.0, 62650.0])
        self.assertEqual(out["contexts"]["4h"]["structure"]["source"], "fractal")
        self.assertEqual(trends["d"], "down", "nhan htf.d cua setup cung nguon")
        self.assertEqual(out["htf_gate"], {"w": None, "d": "down", "h4": "down", "bias": "short",
                                           "gate_reason": "D down (LH 63450→62650) + H4 down"})
        # Trend Gann nguoc cap fractal: khong ghi bang chung sai (LH khi dinh dang cao dan)
        self.assertEqual(trend_zone.htf_gate({"d": "down", "h4": "down"},
                                             {"d": {"last_highs": [1.0, 2.0]}})["gate_reason"], "D down + H4 down")

    def test_counter_htf_rejected_without_sos(self):
        """Nghiem thu 2: long SPRING khi htf.bias=short, chua co TR SOS confirmed -> tu choi 'ngược HTF'."""
        self.downtrend()
        with mock.patch.object(server, "_gann_trend", lambda sym: None):
            out = self.save(LONG)
        self.assertEqual(out["saved"], [])
        self.assertIn("ngược HTF", out["rejected"][0]["error"])
        self.assertIn("SOS/JAC confirmed", out["rejected"][0]["error"])

    def test_counter_htf_accepted_with_sos_confirmed(self):
        """Nghiem thu 3: TR co SOS#1 confirmed, entry_event LPS -> nhan, counter_htf=true, capital_cap_pct=30."""
        self.downtrend()
        tr = sos_tr()
        with mock.patch.object(server, "_gann_trend", lambda sym: None), \
                mock.patch.object(server.PLANS, "active_tr", lambda sym: tr):
            ok = self.save({**LONG, "entry_event": "LPS"})
            spring = self.save(LONG)
        self.assertEqual(ok["rejected"], [])
        saved = ok["saved"][0]
        self.assertTrue(saved["counter_htf"])
        self.assertEqual(saved["capital_cap_pct"], 30.0)
        self.assertEqual(saved["tr_id"], "tr-sos")
        self.assertTrue(any("nguoc HTF" in w for w in ok["warnings"]))
        view = next(s for s in server.get_setups(self.symbol)["setups"] if s["code"] == saved["code"])
        self.assertTrue(view["counter_htf"])
        self.assertIn("chi nhan entry_event LPS/BU", spring["rejected"][0]["error"])

    def test_range_branch_follows_daily_trend(self):
        """D down + H4 up -> cong neutral, nhung branch=range chi nhan setup cung chieu D."""
        self.klines.upsert(self.symbol, "1d", candles(zigzag(DOWN), aligned_start(D1, 30), D1))
        self.klines.upsert(self.symbol, "4h", candles(zigzag(UP), aligned_start(H4, 30), H4))
        rng_long = {**LONG, "branch": "range", "entry_event": "ST_B"}
        rng_short = {**SHORT, "branch": "range", "entry_event": "ST_D"}
        with mock.patch.object(server, "_gann_trend", lambda sym: None):
            out = self.save(rng_long, rng_short)
        self.assertEqual(out["saved"][0]["htf"]["bias"], "neutral")
        self.assertEqual([r["index"] for r in out["rejected"]], [0])
        self.assertIn("ngược HTF: branch=range long nguoc chieu D down", out["rejected"][0]["error"])
        self.assertTrue(any("coi nhu LPSY" in w for w in out["warnings"]))

    def test_gate_can_be_disabled(self):
        self.downtrend()
        cfg = trend_zone.merge_cfg({"htf_gate": {"enabled": False}})
        with mock.patch.object(server, "_gann_trend", lambda sym: None), \
                mock.patch.object(server, "_trend_cfg", lambda: cfg):
            out = self.save(LONG)
        self.assertEqual(out["rejected"], [])
        self.assertFalse(out["saved"][0]["counter_htf"])


# ---------------------------------------------------------------- muc 2: ATR va kiem tra vung

class ZoneCheckTest(Base):
    ATRS = {"4h": 1500.0, "1h": 800.0, "15m": 300.0}

    def test_zone_width_warning(self):
        """Nghiem thu 4: vung rong 200 diem khi ATR(H1)=800 -> canh bao do rong vung; luu ATR luc tao."""
        with mock.patch.object(server, "_atr", lambda sym, tf: self.ATRS[tf]):
            out = self.save({**LONG, "zone_low": 60000, "zone_high": 60200})
        self.assertEqual(out["rejected"], [])
        text = " | ".join(out["warnings"])
        self.assertIn("vung rong 200 < 0.5 x ATR(H1) 800", text)
        self.assertNotIn("SL de bi quet", text, "entry->stop 450 >= 1.0 x ATR(M15) 300")
        saved = out["saved"][0]
        self.assertEqual((saved["atr_h4"], saved["atr_h1"], saved["atr_m15"]), (1500.0, 800.0, 300.0))

    def test_stop_and_distance_warnings(self):
        far = {**LONG, "zone_low": 56000, "zone_high": 56500, "entry": 56550, "stop": 56350, "target": 57500,
               "invalidate_level": 56400}
        with mock.patch.object(server, "_atr", lambda sym, tf: self.ATRS[tf]), \
                mock.patch.object(server, "_last_price", lambda sym: 60000.0):
            out = self.save(far, {**far, "entry_event": "SOS", "trigger_type": "sos"})
        text = " | ".join(w for w in out["warnings"] if w.startswith("setup[0]"))
        self.assertIn("entry→stop 200 < 1 x ATR(M15) 300", text)
        self.assertIn("cach vung 3500 = 2.33 x ATR(H4) > 2", text)
        self.assertFalse(any("cach vung" in w for w in out["warnings"] if w.startswith("setup[1]")),
                         "SOS khong bi canh bao vung xa")
        saved = out["saved"][0]
        self.assertEqual((saved["dist_atr_h4"], saved["dist_pct"]), (2.333, 5.833))

    def test_default_expiry_is_24h(self):
        before = int(time.time() * 1000)
        out = self.save(LONG)
        row = server.SETUPS.get(out["codes"][0])
        self.assertAlmostEqual(row["expires_at"] - before, 24 * H1, delta=60_000)


# ---------------------------------------------------------------- muc 3: chia tang

class LadderTest(Base):
    def ladder(self):
        base = {**LONG, "ladder_id": "BTC-L-A", "trigger_type": "rejection", "trigger_params": {"max_vol_mult": 0.8},
                "target": 62500}
        return [{**base, "tier": 1, "capital_pct": 30, "zone_low": 60300, "zone_high": 60500, "entry": 60550},
                {**base, "tier": 2, "capital_pct": 40},
                {**base, "tier": 3, "capital_pct": 30, "zone_low": 59950, "zone_high": 60100, "entry": 60120}]

    def test_ladder_saved_with_label_suffix_and_validation(self):
        tiers = self.ladder()
        out = self.save(*tiers, {**tiers[1], "tier": 2}, {**tiers[0], "tier": 3, "stop": 59700})
        self.assertEqual(len(out["saved"]), 3)
        self.assertEqual([r["index"] for r in out["rejected"]], [3, 4])
        self.assertIn("tang 2 da co", out["rejected"][0]["error"])
        self.assertIn("stop 59700 khac tang 1", out["rejected"][1]["error"])
        self.assertTrue(out["saved"][0]["label"].endswith("· T1/3"))
        self.assertEqual([s["tier"] for s in out["saved"]], [1, 2, 3])
        self.assertEqual(out["saved"][1]["capital_pct"], 40.0)

    def run_watcher(self, bars):
        now = int(bars[-1][6]) + 1
        self.future_bars()
        self.klines.upsert(self.symbol, "5m", bars)
        with mock.patch.object(server.WATCHER, "check", lambda *a: PASS):
            return server.WATCHER.process_symbol(self.symbol, now)

    def test_tier_hits_stop_invalidates_waiting_tiers(self):
        """Nghiem thu 5: ladder 3 tang; tang 1 (da trigger) cham stop -> tang 2, 3 INVALIDATED ly do 'ladder stop'."""
        codes = self.save(*self.ladder())["codes"]
        first = server.SETUPS.get(codes[0])
        server.SETUPS.apply(first, "CONFIRMED", {"triggered_at": int(time.time() * 1000)}, [])
        start = (int(time.time() * 1000) // M5 + 1) * M5
        # Rau cham stop 59800 nhung dong 60300 > invalidate_level 59900: tang 2, 3 chi bi huy vi ladder stop
        out = self.run_watcher([[start, 60400, 60420, 59750, 60300, 10, start + M5 - 1]])
        rows = {c: server.SETUPS.get(c) for c in codes}
        self.assertEqual([rows[c]["status"] for c in codes], ["INVALIDATED"] * 3)
        self.assertEqual(rows[codes[0]]["state"]["invalidated_by"], "stop")
        for code in codes[1:]:
            last = server.SETUPS.events(setup_id=rows[code]["id"])[-1]
            self.assertEqual(last["details"]["reason"], "ladder stop")
            self.assertEqual(last["details"]["by_code"], codes[0])
        notified = [server.SETUPS.event(eid)["event"] for eid, _ in out]
        self.assertEqual(notified.count("INVALIDATED"), 3, "moi tang mot tin huy")

    def test_filled_tier_stop_and_fill_message(self):
        codes = self.save(*self.ladder())["codes"]
        logged = server.log_trade(side="long", entry=60550, stop=59800, target=62500, margin_usd=10,
                                  setup_id=codes[0])
        self.addCleanup(lambda: (server.JOURNAL_DIR / f"{server._today()}.json").unlink(missing_ok=True))
        self.assertEqual(logged["setup"]["status"], "FILLED")
        sent = []

        async def deliver(alert):
            sent.append(alert)

        fill = next(e for e in server.SETUPS.events(setup_id=server.SETUPS.get(codes[0])["id"]) if e["event"] == "FILLED")
        with mock.patch.object(server.WATCHER, "deliver", deliver):
            asyncio.run(server.WATCHER.send_event(fill["id"]))
        self.assertIn("Tầng 1/3 – còn 2 tầng chờ", sent[0].text)
        start = (int(time.time() * 1000) // M5 + 1) * M5
        self.run_watcher([[start, 60400, 60420, 59790, 59900, 10, start + M5 - 1]])
        self.assertEqual([server.SETUPS.get(c)["status"] for c in codes[1:]], ["INVALIDATED", "INVALIDATED"])


# ---------------------------------------------------------------- muc 4: SOW max_chase theo ATR + LPSY con

class BreakoutTest(Base):
    SOW = {"direction": "short", "zone_low": 64000, "zone_high": 64200, "entry": 63900, "stop": 64600,
           "target": 62000, "invalidate_level": 64500, "trigger_type": "sow", "branch": "distribution",
           "entry_event": "SOW", "m15_filter": False}

    def test_sow_entry_valid_half_and_child_lpsy(self):
        """Nghiem thu 6: SOW trigger, nen dong cach entry 0.8 x ATR(M15) -> ENTRY_VALID 50% + LPSY con dung vung."""
        out = self.save(self.SOW)
        code = out["codes"][0]
        self.assertEqual(out["saved"][0]["x_max"], 340.0, "x_max cu < 400 = do lech that: cach cu se MISSED")
        trigger_at = (int(time.time() * 1000) // M5 + 1) * M5
        self.future_bars()
        # 30 nen M15 bien do 500 -> ATR(M15) = 500; 25 nen M5 lich su vol 10
        m15_start = trigger_at - 31 * M15
        self.klines.upsert(self.symbol, "15m", [[m15_start + i * M15, 64300, 64550, 64050, 64300, 10,
                                                 m15_start + (i + 1) * M15 - 1] for i in range(30)])
        hist = [[trigger_at - (25 - i) * M5, 64300, 64320, 64280, 64300, 10, trigger_at - (24 - i) * M5 - 1]
                for i in range(25)]
        sow_bar = [trigger_at, 64150, 64180, 63450, 63500, 100, trigger_at + M5 - 1]
        self.klines.upsert(self.symbol, "5m", hist + [sow_bar])
        with mock.patch.object(server.WATCHER, "check", lambda *a: PASS):
            sent = server.WATCHER.process_symbol(self.symbol, trigger_at + M5)
        parent = server.SETUPS.get(code)
        self.assertEqual(parent["status"], "ENTRY_VALID")
        events = {e["event"]: e for e in server.SETUPS.events(setup_id=parent["id"])}
        valid = events["ENTRY_VALID"]["details"]
        self.assertEqual((valid["max_chase"], valid["max_chase_src"]), (500.0, "atr_m15"))
        self.assertEqual(valid["split"], {"first_pct": 50.0, "rest_pct": 50.0})
        self.assertEqual(valid["chase"], 400.0)
        child = server.SETUPS.get(parent["state"]["child_code"])
        self.assertEqual((child["entry_event"], child["parent_code"], child["branch"]), ("LPSY", code, "distribution"))
        self.assertEqual((child["zone_low"], child["zone_high"], child["entry"]), (63825.0, 64150.0, 63825.0))
        self.assertEqual((child["stop"], child["target"], child["invalidate_level"]), (64305.0, 62000.0, 64180.0))
        self.assertEqual(child["capital_pct"], 50.0)
        self.assertEqual(child["expires_at"], sow_bar[6] + 24 * H1)
        self.assertEqual(events["CHILD_SETUP"]["details"]["child_code"], child["code"])
        self.assertEqual(len(sent), 2, "tin ENTRY_VALID va tin CHILD_SETUP")
        alerts = {}

        async def deliver(alert):
            alerts[alert.meta["event"]] = alert

        with mock.patch.object(server.WATCHER, "deliver", deliver):
            for event_id, setup in sent:
                asyncio.run(server.WATCHER.send_event(event_id, setup))
        self.assertIn("Vào 50% vốn · 50% còn lại chờ LPSY con", alerts["ENTRY_VALID"].text)
        self.assertIn("SOW trigger → đã tạo LPSY con", alerts["CHILD_SETUP"].text)
        self.assertIn("max_chase 500 · ATR M15", alerts["ENTRY_VALID"].text)

    def test_child_expires_when_parent_target_hit_and_zone_tightens(self):
        child = {**self.SOW, "trigger_type": "retest", "entry_event": "LPSY", "zone_low": 63825, "zone_high": 64150,
                 "entry": 63825, "stop": 64305, "invalidate_level": 64180, "target": 62000, "id": "c",
                 "code": "C", "status": "WAITING", "state": {}, "parent_code": "P", "expires_at": 10 ** 15,
                 "max_chase": None, "confirm_type": None}
        bar = {"open_time": 0, "close_time": M5 - 1, "open": 62500, "high": 62600, "low": 61990, "close": 62100,
               "volume": 1}
        status, _, events = entry_logic.step(child, bar, {"params": td.server.ALERT_PARAM_DEFAULTS, "history": [],
                                                          "min_rr": 1.5, "day": "x", "check": lambda p: PASS})
        self.assertEqual((status, events[0]["details"]["parent_code"]), ("EXPIRED", "P"))
        h1 = [{"open_time": H1, "open": 63600, "close": 63500, "high": 63700},
              {"open_time": 2 * H1, "open": 63500, "close": 63900, "high": 64000}]
        pull = trend_zone.pullback_bar("short", 0, h1)
        self.assertEqual(pull["open_time"], 2 * H1, "nen H1 hoi = nen tang dau tien sau trigger")
        self.assertEqual(trend_zone.tightened_zone(child, pull), (63825.0, 64000.0))


# ---------------------------------------------------------------- muc 5: phan tich lai theo su kien

class ReplanTest(Base):
    TR = {"id": "tr-r", "symbol": "BTCUSDT", "timeframe": "15m", "tr_high": 61000.0, "tr_low": 60000.0}

    def scan(self, now):
        sent = []

        async def deliver(alert):
            sent.append(alert)

        with mock.patch.object(server.WATCHER, "deliver", deliver):
            asyncio.run(server._replan_scan(now))
        return sent

    def breakout_data(self):
        """TR 60000-61000, ATR(H4) = 400; H1 dong 61500 (> tr_high + 1 x ATR) va dinh H1 62000 da xac nhan."""
        start = aligned_start(H1, 40)
        tr = {**self.TR, "since": start - 2 * D1, "created_at": start}
        self.klines.upsert(self.symbol, "4h", [[aligned_start(H4, 40) + i * H4, 60500, 60700, 60300, 60500, 10,
                                               aligned_start(H4, 40) + (i + 1) * H4 - 1] for i in range(30)])
        path = [60500, 60600, 60700, 61200, 61500, 61800, 62000, 61700, 61600, 61500, 61400]
        self.klines.upsert(self.symbol, "1h", candles(path, start, H1, wick=20))
        return tr, start + len(path) * H1

    def test_tr_break_with_new_swing_requires_redraw(self):
        """Nghiem thu 9: H1 dong ngoai TR > 1 x ATR(H4) co swing moi -> TR_BREAK, redraw_required=true, co tin."""
        tr, now = self.breakout_data()
        with mock.patch.object(server.PLANS, "active_tr", lambda sym: tr if sym == self.symbol else None):
            sent = self.scan(now)
            again = self.scan(now)
            out = server.get_replan_events(self.symbol, since=str(now - D1))
        codes = [e["code"] for e in out["events"]]
        self.assertEqual(codes, ["TR_BREAK"])
        details = out["events"][0]["details"]
        self.assertTrue(details["redraw_required"])
        self.assertEqual((details["side"], details["swing"]["kind"], details["swing"]["price"]), ("up", "high", 62020.0))
        self.assertEqual(details["rebuild"]["min_bars"], 48)
        self.assertTrue(out["redraw_required"][self.symbol]["redraw_required"])
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].category, "REPLAN")
        self.assertIn("Cần phân tích lại BTCUSDT: TR_BREAK", sent[0].text)
        self.assertIn("redraw_required", sent[0].text)
        self.assertEqual(again, [], "su kien da ghi khong bao lai")

    def test_break_without_swing_then_redraw(self):
        tr, now = self.breakout_data()
        early = now - 5 * H1   # dinh 62000 chua du 3 nen ben phai
        with mock.patch.object(server.PLANS, "active_tr", lambda sym: tr if sym == self.symbol else None):
            self.scan(early)
            first = server.get_replan_events(self.symbol, since=str(now - D1))
            self.scan(now)
            later = server.get_replan_events(self.symbol, since=str(now - D1))
        self.assertEqual([e["details"]["redraw_required"] for e in first["events"]], [False])
        self.assertFalse(first["redraw_required"][self.symbol]["redraw_required"])
        self.assertEqual([e["details"]["redraw_required"] for e in later["events"]], [False, True])
        self.assertTrue(later["redraw_required"][self.symbol]["redraw_required"])

    def test_swing_stale_done_and_webhook(self):
        start = aligned_start(H1, 40)
        path = [60500, 60600, 60700, 60800, 60900, 60800, 60700, 60600, 60500]
        self.klines.upsert(self.symbol, "1h", candles(path, start, H1, wick=20))
        now = start + len(path) * H1
        server.save_bias("short", "test", symbol=self.symbol)
        bias_at = server._last_bias_ms(self.symbol)
        code = self.save(LONG)["codes"][0]
        setup = server.SETUPS.get(code)
        server.SETUPS.apply(setup, "INVALIDATED", setup["state"], [
            {"event": "INVALIDATED", "from_status": "WAITING", "to_status": "INVALIDATED", "price": 59800,
             "details": {"close": 59800}}])
        posts = []

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def post(self, url, json):
                posts.append((url, json))
                return mock.Mock(status_code=200)

        cfg = trend_zone.merge_cfg({"replan": {"webhook_url": "https://hook.example/replan", "swing_lookback_hours": 168}})
        pivot_at = start + 4 * H1
        with mock.patch.object(server, "_trend_cfg", lambda: cfg), \
                mock.patch.object(server, "_last_bias_ms", lambda sym: bias_at - 10 * D1 if sym == self.symbol else None), \
                mock.patch.object(server.httpx, "AsyncClient", Client):
            sent = self.scan(max(now, bias_at + H1))
            hook = asyncio.run(server._replan_webhook(self.symbol, max(now, bias_at + H1) + 60_000, cfg["replan"]))
            out = server.get_replan_events(self.symbol)
        codes = sorted({e["code"] for e in out["events"]})
        self.assertEqual(codes, ["NEW_H1_SWING", "PLAN_STALE", "SETUP_DONE"])
        swing = next(e for e in out["events"] if e["code"] == "NEW_H1_SWING")["details"]
        self.assertEqual((swing["kind"], swing["t"]), ("high", pivot_at))
        self.assertEqual(next(e for e in out["events"] if e["code"] == "PLAN_STALE")["details"]["reason"],
                         "khong con setup active")
        self.assertEqual(len(sent), 1, "mot tin cho ca lo su kien cua cap")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][0], "https://hook.example/replan")
        self.assertEqual(sorted(set(posts[0][1]["codes"])), codes)
        self.assertIsNone(hook, "khong con su kien chua gui webhook")
        self.assertNotIn("hook.example", str(out), "get_replan_events khong lo URL webhook")
        self.assertTrue(out["replan"]["webhook_configured"])

    def test_webhook_cooldown(self):
        cfg = trend_zone.merge_cfg({"replan": {"webhook_url": "https://hook.example/x"}})["replan"]
        now = int(time.time() * 1000)
        server.SETUPS.add_replan(self.symbol, "PLAN_STALE", "k1", {"reason": "x"}, now)
        server.SETUPS.mark_replan([r["id"] for r in server.SETUPS.replan_events(symbol=self.symbol)], webhook_at=now - 60_000)
        server.SETUPS.add_replan(self.symbol, "PLAN_STALE", "k2", {"reason": "y"}, now)
        out = asyncio.run(server._replan_webhook(self.symbol, now, cfg))
        self.assertEqual(out["skipped"], "cooldown")


# ---------------------------------------------------------------- muc 6: cham diem, chi so

class ReviewRulesTest(unittest.TestCase):
    def test_touch_rate_excludes_cancelled_and_pruned(self):
        """Nghiem thu 8 (dang so): 9/36 setup co gia cham vung -> touch_rate 25%; CANCELLED/PRUNED khong tinh."""
        rows = ([{"status": "EXPIRED", "touched": i < 9, "dist_atr_h4": 2.0} for i in range(36)]
                + [{"status": "CANCELLED", "touched": True}, {"status": "PRUNED", "touched": False}])
        stats = dashboard_logic.review_stats([{**r, "trigger_type": "x"} for r in rows], "trigger_type")["total"]
        self.assertEqual((stats["touched"], stats["touch_base"], stats["touch_rate"]), (9, 36, 25.0))
        self.assertEqual(stats["avg_dist_atr_h4"], 2.0)

    def test_direction_accuracy_and_counter_group(self):
        rows = [{"triggered": True, "target_72h": True, "counter_htf": "true"},
                {"triggered": True, "target_72h": False, "counter_htf": "false"},
                {"triggered": True, "target_72h": None, "counter_htf": "false"},
                {"triggered": False, "target_72h": None, "counter_htf": None}]
        out = dashboard_logic.review_stats([{**r, "trigger_type": "x"} for r in rows], "counter_htf")
        self.assertEqual((out["total"]["direction_hits"], out["total"]["direction_base"],
                          out["total"]["direction_accuracy"]), (1, 2, 50.0))
        self.assertEqual([g["key"] for g in out["counter_htf"]], ["chua_co", "false", "true"])
        for key in ("htf_bias", "counter_htf", "ladder", "tier"):
            self.assertIn(key, dashboard_logic.GROUP_BY)


class ReviewSyncTest(Base):
    def test_old_review_version_is_recomputed(self):
        """Review cham theo cach cu (tp_hit du chua khop) duoc tinh lai thanh missed khi goi thong ke."""
        code = self.save(LONG)["codes"][0]
        setup = server.SETUPS.get(code)
        start = (int(time.time() * 1000) // M5 - 20) * M5
        # Trigger dong 61000 (vuot max_chase), gia khong ve entry 60250 nhung cham target 61500
        self.klines.upsert(self.symbol, "5m", [[start + i * M5, 61000, 61600 if i == 3 else 61100, 60900, 61000, 10,
                                                start + (i + 1) * M5 - 1] for i in range(6)])
        server.SETUPS.apply(setup, "EXPIRED", setup["state"], [
            {"event": "TRIGGERED", "to_status": "TRIGGERED", "price": 61000, "candle_open_time": start, "details": {}},
            {"event": "CONFIRMED", "to_status": "CONFIRMED", "price": 61000, "candle_open_time": start, "details": {}},
            {"event": "MISSED", "to_status": "MISSED", "price": 61000, "candle_open_time": start, "details": {}},
            {"event": "EXPIRED", "from_status": "MISSED", "to_status": "EXPIRED", "price": 61000, "details": {}}])
        server.PLANS.set_auto(setup["id"], "tp_hit")      # ban cham cu (version 1)
        stats = server.get_review_stats(self.symbol, "2020-01-01", "2099-12-31")
        review = server.PLANS.reviews([setup["id"]])[setup["id"]]
        self.assertEqual((review["auto_outcome"], review["outcome"], review["auto_version"]),
                         ("missed", "missed", dashboard_logic.REVIEW_VERSION))
        self.assertTrue(review["auto_meta"]["target_72h"])
        self.assertEqual(stats["total"]["outcomes"], {"missed": 1})
        self.assertEqual(stats["total"]["direction_accuracy"], 100.0)
        self.assertEqual([g["key"] for g in stats["counter_htf"]], ["false"])


if __name__ == "__main__":
    unittest.main()
