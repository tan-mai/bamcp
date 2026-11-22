# TM - #LIQ-WALLS - Tường thanh khoản
"""Nghiem thu #LIQ-WALLS phia Python: wall tracker (nghiem thu 1), dong nhat voi detect_walls, rebuild trung live va
idempotent (nghiem thu 3), gop vung (4), API / SSE (4), MCP (10), collector, admin, retention. DB tam, khong goi mang.

Phan trinh duyet (ve thanh tuong, preset, chong de nhan) kiem bang node: tests/check_liq_walls_ui.js.
"""
from __future__ import annotations

import json
import sys
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_dashboard as td  # noqa: E402  dat BAMCP_DATA_ROOT ve thu muc tam truoc khi import server
from test_dashboard import BASE, HttpBase  # noqa: E402
from test_orderflow_http import SYM, reset_orderflow, seed  # noqa: E402
from test_orderflow_logic import MIN, TmpConfig, WallTest, snap  # noqa: E402

import orderflow_collector  # noqa: E402
import orderflow_config  # noqa: E402
import orderflow_logic as logic  # noqa: E402
import orderflow_store  # noqa: E402
import orderflow_walls  # noqa: E402
import server  # noqa: E402

S = orderflow_store.OrderflowStore
SEC = 1000


def run_tracker(snaps, fp=(), **kw):
    """Chay tracker nhu collector: footprint o co ts <= snapshot dua vao truoc snapshot do."""
    tracker = logic.WallTracker("BTCUSDT", bucket_size=10, wall_k=5, range_pct=0.03, **kw)
    fp = sorted(fp)
    k, rows = 0, {}
    for s in snaps:
        while k < len(fp) and fp[k][0] <= s["ts"]:
            tracker.on_footprint([fp[k]])
            k += 1
        tracker.on_snapshot(s)
        for row in tracker.take_changes():
            rows[row["id"]] = row
    for row in tracker.close_all():
        rows[row["id"]] = row
    return sorted(rows.values(), key=lambda r: (r["first_seen"], r["side"], r["price"])), tracker


def series(t0, minutes, step=2 * SEC, mid=lambda m: 10000.0, bids=lambda m: {}, asks=lambda m: {}, skip=()):
    out = []
    t = t0
    while t < t0 + minutes * MIN:
        m = (t - t0) / MIN
        if not any(a <= m < b for a, b in skip):
            out.append(snap(t, mid(m), bids(m), asks(m)))
        t += step
    return out


# ---------------------------------------------------------------- nghiem thu 1: tracker

class TrackerTest(unittest.TestCase):
    def test_wall_20_minutes_is_one_active_row(self):
        rows, tracker = run_tracker(series(0, 20, bids=lambda m: {9900.0: 20.0}))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["side"], row["price"], row["status"]), ("BID", 9900.0, "ACTIVE"))
        self.assertGreaterEqual((row["last_seen"] - row["first_seen"]) / MIN, 19.9)
        self.assertEqual(row["qty_avg"], 20.0)
        self.assertEqual(row["ratio_max"], 20.0)
        self.assertEqual(row["id"], logic.wall_id("BTCUSDT", "BID", 990, 0))
        self.assertEqual(tracker.active_counts(), {"BID": 1, "ASK": 0})

    def test_pulled_when_price_near_without_trades(self):
        snaps = series(0, 18, mid=lambda m: 10045.0 if m >= 14.5 else 10000.0,
                       asks=lambda m: {10050.0: 20.0} if m < 15 else {})
        rows, _ = run_tracker(snaps)
        self.assertEqual([(r["price"], r["status"]) for r in rows], [(10050.0, "PULLED")])
        self.assertEqual(rows[0]["price_at_end"], 10045.0)
        self.assertEqual(rows[0]["touches"], 1, "gia toi cach tuong 1 bucket: mot lan cham")

    def test_consumed_when_eaten(self):
        snaps = series(0, 18, mid=lambda m: 9955.0 if m >= 14.5 else 10000.0,
                       bids=lambda m: {9950.0: 30.0} if m < 15 else {})
        fp = [(15 * MIN - 5 * SEC + k * 5 * SEC, 9950.0, 0.0, 29.0 / 6) for k in range(6)]
        rows, _ = run_tracker(snaps, fp)
        self.assertEqual([(r["price"], r["status"]) for r in rows], [(9950.0, "CONSUMED")])
        self.assertAlmostEqual(rows[0]["traded_at_level"], 29.0, places=3)

    def test_faded_when_shrinking_far_from_price(self):
        snaps = series(0, 30, asks=lambda m: {10250.0: max(1.0, 20.0 - 19.0 * m / 30.0)})
        rows, _ = run_tracker(snaps)
        self.assertEqual([(r["price"], r["status"]) for r in rows], [(10250.0, "FADED")])

    def test_short_gap_keeps_one_row_with_had_gap(self):
        snaps = series(0, 20, bids=lambda m: {9900.0: 20.0}, skip=[(10, 11)])       # lo 60 giay
        rows, _ = run_tracker(snaps)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"], rows[0]["had_gap"]), ("ACTIVE", 1))

    def test_long_gap_closes_unknown_and_starts_new_row(self):
        snaps = series(0, 30, bids=lambda m: {9900.0: 20.0}, skip=[(12, 17)])       # lo 5 phut
        rows, _ = run_tracker(snaps)
        self.assertEqual([r["status"] for r in rows], ["UNKNOWN", "ACTIVE"])
        before_gap = max(s["ts"] for s in snaps if s["ts"] < 12 * MIN)
        self.assertEqual(rows[0]["ended_at"], before_gap)
        self.assertGreaterEqual(rows[1]["first_seen"], 17 * MIN)
        self.assertNotEqual(rows[0]["id"], rows[1]["id"])

    def test_short_candidates_are_not_stored(self):
        rows, _ = run_tracker(series(0, 20, bids=lambda m: {9900.0: 20.0} if m < 8 else {}))
        self.assertEqual(rows, [])

    def test_same_statuses_as_detect_walls(self):
        snaps, fp = WallTest().build()
        rows, _ = run_tracker(snaps, fp, min_store_min=15)
        batch = logic.detect_walls(snaps, fp, bucket_size=10, wall_k=5, min_persist_min=15, range_pct=0.03,
                                   include_inactive=True)
        self.assertEqual(sorted((r["side"], r["price"], r["status"], r["first_seen"]) for r in rows),
                         sorted((w["side"], w["price"], w["status"], w["first_seen"]) for w in batch))


# ---------------------------------------------------------------- gop vung, xep hang

def wall_row(side, price, first, ended=None, status="ACTIVE", qty=100.0, ratio=7.0, **kw):
    return {"id": f"{side}-{price}-{first}", "symbol": "BTCUSDT", "side": side, "price": price, "bucket_size": 10.0,
            "first_seen": first, "last_seen": ended or first, "ended_at": ended, "status": status, "qty_first": qty,
            "qty_max": qty, "qty_max_ts": first, "qty_last": qty, "qty_avg": qty, "ratio_max": ratio, "median_ref": 1.0,
            "traded_at_level": 0.0, "touches": 1, "qty_before_drop": None, "qty_after_drop": None, "price_at_end": None,
            "had_gap": 0, **kw}


class ClusterTest(unittest.TestCase):
    def test_60500_60510_one_zone_on_1h(self):
        now = 100 * MIN
        rows = [wall_row("BID", 60500.0, 10 * MIN, qty=300), wall_row("BID", 60510.0, 20 * MIN, qty=100),
                wall_row("BID", 60700.0, 10 * MIN)]
        zones = logic.cluster_walls(rows, cluster_buckets=5, now=now)
        merged = next(z for z in zones if z["members"] == 2)
        self.assertEqual((merged["price_low"], merged["price_high"]), (60500.0, 60510.0))
        self.assertAlmostEqual(merged["price"], 60502.5)
        self.assertEqual(merged["qty_max"], 400.0)        # hai thanh phan cung ton tai
        self.assertEqual(merged["first_seen"], 10 * MIN)
        self.assertIsNone(merged["ended_at"])
        self.assertEqual(len(zones), 2)
        self.assertEqual(len(logic.cluster_walls(rows, cluster_buckets=0, now=now)), 3)

    def test_no_merge_without_time_overlap(self):
        rows = [wall_row("BID", 60500.0, 0, ended=10 * MIN, status="PULLED"), wall_row("BID", 60510.0, 20 * MIN)]
        self.assertEqual(len(logic.cluster_walls(rows, cluster_buckets=5, now=60 * MIN)), 2)

    def test_rank_active_first_and_limit(self):
        now = 300 * MIN
        rows = [wall_row("ASK", 70000.0 + 100 * i, 0, ended=None if i < 4 else 50 * MIN,
                         status="ACTIVE" if i < 4 else "PULLED", ratio=5 + i) for i in range(8)]
        zones = logic.cluster_walls(rows, cluster_buckets=0, now=now)
        ranked = logic.rank_walls(zones, mid=70100.0, max_per_side=3, max_distance_pct=3)
        self.assertEqual(len(ranked), 3)
        self.assertTrue(all(z["status"] == "ACTIVE" for z in ranked))
        self.assertEqual([z["price"] for z in ranked], [70300.0, 70200.0, 70100.0])   # score giam dan
        far = logic.rank_walls(zones, mid=60000.0, max_per_side=0, max_distance_pct=3)
        self.assertTrue(all(z["status"] != "ACTIVE" for z in far), "ACTIVE xa hon 3% bi loai")


# ---------------------------------------------------------------- store, rebuild, collector

class RebuildTest(TmpConfig):
    def write_market(self, snaps, fp):
        with closing(self.store.conn()) as conn, conn:
            for s in snaps:
                S.insert_snapshot(conn, "BTCUSDT", "futures", {**s, "best_bid": s["mid"] - 5, "best_ask": s["mid"] + 5})
            S.add_footprint(conn, "BTCUSDT", 5, [(t, pb, b, sl, 1, 1) for t, pb, b, sl in fp])

    def market(self, t0):
        """Bon tuong cua WallTest (ACTIVE / PULLED / CONSUMED / FADED) dich toi moc t0."""
        snaps, fp = WallTest().build()
        return [{**s, "ts": s["ts"] + t0} for s in snaps], [(t + t0, pb, b, sl) for t, pb, b, sl in fp]

    def live(self, snaps, fp):
        """Gia lap collector: tracker nhan snapshot / footprint theo thoi gian, ghi DB moi 10 giay."""
        cfg = self.config.get()
        tracker = orderflow_walls.make_tracker(self.config.symbol("BTCUSDT"), cfg["walls"])
        k, due = 0, 0
        with closing(self.store.conn()) as conn:
            for s in snaps:
                while k < len(fp) and fp[k][0] <= s["ts"]:
                    tracker.on_footprint([fp[k]])
                    k += 1
                tracker.on_snapshot(s)
                if s["ts"] >= due:
                    due = s["ts"] + 10 * SEC
                    with conn:
                        S.upsert_walls(conn, tracker.take_changes())
            with conn:
                S.upsert_walls(conn, tracker.close_all())

    def test_rebuild_matches_live_and_is_idempotent(self):
        t0 = int(time.time() * 1000) - 31 * MIN               # du lieu ket thuc ~1 phut truoc: collector "dang chay"
        snaps, fp = self.market(t0)
        self.write_market(snaps, fp)
        self.live(snaps, fp)
        stored = self.store.walls("BTCUSDT", t0, t0 + 31 * MIN)
        self.assertEqual(sorted(r["status"] for r in stored), ["ACTIVE", "CONSUMED", "FADED", "PULLED"])
        out = orderflow_walls.rebuild(self.config, "BTCUSDT", t0, t0 + 30 * MIN, compare=True)
        self.assertTrue(out["compare"]["same"], out["compare"])
        self.assertEqual(out["compare"]["max_first_seen_drift_ms"], 0)
        for _ in range(2):
            written = orderflow_walls.rebuild(self.config, "BTCUSDT", t0, t0 + 30 * MIN)
            self.assertEqual(len(self.store.walls("BTCUSDT", t0, t0 + 31 * MIN)), 4)
        self.assertEqual({r["id"] for r in self.store.walls("BTCUSDT", t0, t0 + 31 * MIN)}, {r["id"] for r in stored})
        self.assertEqual(written["walls"], 4)

    def test_old_data_closes_active_unknown(self):
        t0 = int(time.time() * 1000) - 3 * 60 * MIN             # collector da dung tu lau
        snaps, fp = self.market(t0)
        self.write_market(snaps, fp)
        orderflow_walls.rebuild(self.config, "BTCUSDT", t0, t0 + 30 * MIN)
        statuses = sorted(r["status"] for r in self.store.walls("BTCUSDT", t0, t0 + 31 * MIN))
        self.assertEqual(statuses, ["CONSUMED", "FADED", "PULLED", "UNKNOWN"])

    def test_collector_tracks_saves_and_resumes_after_restart(self):
        now = int(time.time() * 1000)
        t0 = now - 25 * MIN
        cfg_sym = self.config.symbol("BTCUSDT")
        collector = orderflow_collector.Collector(self.config)
        state = orderflow_collector.SymbolState(cfg_sym, None)
        collector.sync_tracker(state)
        snaps = series(t0, 24, bids=lambda m: {9900.0: 20.0})
        for i, s in enumerate(snaps):
            collector.track_walls(state, s, i * 2.0)
        collector.save_walls(state, state.tracker.close_all())
        collector.db.close()
        rows = self.store.active_walls("BTCUSDT")
        self.assertEqual(len(rows), 1)
        # Khoi dong lai trong gap_tolerance: noi tiep dung dot do, had_gap = 1
        again = orderflow_collector.Collector(self.config)
        state2 = orderflow_collector.SymbolState(cfg_sym, None)
        again.sync_tracker(state2)
        last = snaps[-1]["ts"]
        for i, s in enumerate(series(last + 30 * SEC, 1, bids=lambda m: {9900.0: 20.0})):
            again.track_walls(state2, s, 1000 + i * 2.0)
        again.save_walls(state2)
        again.db.close()
        after = self.store.active_walls("BTCUSDT")
        self.assertEqual([r["id"] for r in after], [rows[0]["id"]])
        self.assertEqual(after[0]["had_gap"], 1)

    def test_restart_after_tolerance_closes_unknown(self):
        old = int(time.time() * 1000) - 60 * MIN
        with closing(self.store.conn()) as conn, conn:
            S.upsert_walls(conn, [wall_row("BID", 9900.0, old - 20 * MIN, ended=None)])
            conn.execute("UPDATE liquidity_walls SET last_seen = ?", (old,))
        collector = orderflow_collector.Collector(self.config)
        state = orderflow_collector.SymbolState(self.config.symbol("BTCUSDT"), None)
        collector.sync_tracker(state)
        collector.db.close()
        row = self.store.walls("BTCUSDT", old - 30 * MIN, old + MIN)[0]
        self.assertEqual((row["status"], row["ended_at"]), ("UNKNOWN", old))

    def test_tracker_error_never_breaks_collector(self):
        collector = orderflow_collector.Collector(self.config)
        state = orderflow_collector.SymbolState(self.config.symbol("BTCUSDT"), None)
        collector.sync_tracker(state)
        with mock.patch.object(state.tracker, "on_snapshot", side_effect=RuntimeError("hong")):
            collector.track_walls(state, series(0, 1)[0], 0.0)
        collector.db.close()
        self.assertIsNone(state.tracker)
        self.assertIn("walls", state.last_error)

    def test_retention_keeps_active(self):
        now = int(time.time() * 1000)
        with closing(self.store.conn()) as conn, conn:
            S.upsert_walls(conn, [wall_row("BID", 9900.0, now - 100 * 86_400_000, ended=now - 99 * 86_400_000,
                                           status="PULLED"),
                                  wall_row("ASK", 9990.0, now - 100 * 86_400_000)])
        out = self.store.retention({**orderflow_config.RETENTION_DEFAULTS}, now)
        self.assertEqual(out["liquidity_walls"], 1)
        self.assertEqual([r["status"] for r in self.store.active_walls("BTCUSDT")], ["ACTIVE"])

    def test_config_validation(self):
        self.assertEqual(orderflow_config.clean_cluster("5m:1, 1h:3", "X")["1h"], 3)
        for bad in ("2h:1", "5m=1", {"1h": -1}):
            with self.assertRaises(orderflow_config.ConfigError):
                orderflow_config.clean_cluster(bad, "X")
        with self.assertRaises(orderflow_config.ConfigError):
            orderflow_config.clean_walls({"gap_tolerance_sec": 1})
        cfg = self.config.get()
        self.assertEqual(cfg["walls"]["display_defaults"]["max_per_side"], 3)
        self.assertEqual(cfg["retention"]["walls_days"], 90)


# ---------------------------------------------------------------- API, SSE, MCP, admin

def seed_walls(now: int, hours: int = 24, per_hour: int = 40) -> int:
    """Lich su day: moi gio per_hour dot tuong quanh 67,000 (moi trang thai), mot so con ACTIVE."""
    rows = []
    statuses = ["PULLED", "CONSUMED", "FADED", "UNKNOWN"]
    for h in range(hours):
        for i in range(per_hour):
            first = now - (hours - h) * 60 * MIN + i * 60 * SEC
            side = "BID" if i % 2 else "ASK"
            price = (66000.0 if side == "BID" else 67500.0) + 10 * ((i * 7 + h) % 80) * (1 if side == "ASK" else -1) + 1000 * (side == "BID")
            active = h == hours - 1 and i < 6
            rows.append(wall_row(side, price, first, ended=None if active else first + (15 + i % 30) * MIN,
                                 status="ACTIVE" if active else statuses[(i + h) % 4], qty=50 + i, ratio=5 + (i % 9),
                                 id=f"w-{h}-{i}"))
    with closing(server._of_store().conn()) as conn, conn:
        S.upsert_walls(conn, rows)
    return len(rows)


class WallsHttpTest(HttpBase):
    def setUp(self):
        super().setUp()
        reset_orderflow()
        self.addCleanup(reset_orderflow)
        self.now = int(time.time() * 1000)
        seed(self.now)
        self.total = seed_walls(self.now)

    def test_api_24h_fast_small_and_limited(self):
        async def main(c):
            self.assertEqual((await c.get(f"{BASE}/api/orderflow/walls", params={"symbol": SYM})).status_code, 400)
            q = {"symbol": SYM, "from": self.now - 24 * 60 * MIN, "to": self.now, "tf": "15m"}
            await c.get(f"{BASE}/api/orderflow/walls", params=q)              # lam nong ket noi
            started = time.perf_counter()
            res = await c.get(f"{BASE}/api/orderflow/walls", params=q)
            elapsed = time.perf_counter() - started
            self.assertEqual(res.status_code, 200, res.text)
            out = res.json()
            self.assertLess(elapsed, 0.3)
            self.assertLess(len(res.content), 100_000)
            self.assertEqual(out["cluster_buckets"], 2)
            self.assertEqual(set(out["coverage"]), {"has_gap", "gap_count", "data_from"})
            for side in ("BID", "ASK"):
                self.assertLessEqual(len([w for w in out["walls"] if w["side"] == side]), 3)
            keys = {"id", "side", "price", "price_low", "price_high", "first_seen", "ended_at", "status", "qty_max",
                    "qty_avg", "qty_last", "ratio_max", "persisted_min", "traded_at_level", "touches", "had_gap",
                    "members", "distance_pct", "score"}
            self.assertTrue(keys <= set(out["walls"][0]), keys - set(out["walls"][0]))
            one = (await c.get(f"{BASE}/api/orderflow/walls", params={**q, "max_per_side": 1})).json()
            self.assertLessEqual(len(one["walls"]), 2)
            nopull = (await c.get(f"{BASE}/api/orderflow/walls", params={**q, "statuses": "ACTIVE,CONSUMED"})).json()
            self.assertNotIn("PULLED", {w["status"] for w in nopull["walls"]})
            bad = await c.get(f"{BASE}/api/orderflow/walls", params={**q, "tf": "2h"})
            self.assertEqual(bad.status_code, 400)
            status = (await c.get(f"{BASE}/api/orderflow/status", params={"symbol": SYM})).json()
            self.assertEqual(status["symbol"]["wall_k"], 5)

        self.viewer_session(main)

    def test_stream_pushes_walls_when_table_changes(self):
        async def main(c):
            q = {"symbol": SYM, "layers": "walls", "once": "1", "after_walls": "0",
                 "w_from": str(self.now - 6 * 60 * MIN), "w_to": str(self.now), "w_tf": "1h"}
            res = await c.get(f"{BASE}/api/orderflow/stream", params=q)
            tick = json.loads(next(line[5:] for line in res.text.splitlines() if line.startswith("data:")))
            self.assertEqual(tick["walls"]["cluster_buckets"], 5)
            self.assertLessEqual(len([w for w in tick["walls"]["walls"] if w["side"] == "BID"]), 3)
            same = await c.get(f"{BASE}/api/orderflow/stream", params={**q, "after_walls": ""})
            self.assertNotIn("event: tick", same.text, "bang khong doi thi khong day")

        self.viewer_session(main)

    def viewer_session(self, coro_fn):
        """Tai khoan view-only duoc goi API tuong (nhu moi API order flow)."""
        async def logged_in(c):
            self.assertEqual((await c.get(f"{BASE}/api/orderflow/walls", params={"symbol": SYM})).status_code, 401)
            await self.login(c, "guest", td.VIEWER_PASS)
            return await coro_fn(c)

        return self.session(logged_in)


class WallsToolTest(td.Base):
    def setUp(self):
        super().setUp()
        reset_orderflow()
        self.addCleanup(reset_orderflow)
        self.now = int(time.time() * 1000)
        seed(self.now, minutes=40)

    def test_default_is_live_and_unchanged(self):
        out = server.get_liquidity_walls(SYM)
        self.assertEqual(out["source"], "live")
        self.assertEqual([w["price"] for w in out["walls"]], [66900.0])
        self.assertNotIn("score", out["walls"][0])

    def test_history_with_tr_since(self):
        seed_walls(self.now, hours=6)
        since = str(self.now - 6 * 60 * MIN)
        out = server.get_liquidity_walls(SYM, from_time=since, tf="15m", max_per_side=5)
        self.assertEqual(out["source"], "history")
        self.assertEqual(out["cluster_buckets"], 2)
        self.assertEqual(out["statuses"], ["ACTIVE", "PULLED", "CONSUMED"])
        self.assertLessEqual(len(out["walls"]), 10)
        for key in ("ended_at", "price_at_end", "touches", "traded_at_level", "had_gap", "score"):
            self.assertIn(key, out["walls"][0])
        every = server.get_liquidity_walls(SYM, from_time=since, include_inactive=True, statuses="")
        self.assertEqual(every["statuses"], list(logic.WALL_STATUSES))
        with self.assertRaises(ValueError):
            server.get_liquidity_walls(SYM, from_time=since, tf="2h")

    def test_admin_rebuild_job_and_config(self):
        seed_walls(self.now, hours=1)
        with mock.patch("subprocess.Popen") as popen:
            popen.return_value = mock.Mock(pid=7, poll=mock.Mock(return_value=None))
            status, body = server._of_admin_action({"action": "rebuild_walls", "symbol": SYM,
                                                    "from_time": "2026-11-20 08:00", "to_time": "2026-11-20 10:00"})
        self.assertEqual(status, 200, body)
        job = server._of_store().job(body["job_id"])
        self.assertEqual((job["kind"], job["pid"]), ("rebuild_walls", 7))
        self.assertIn("orderflow_walls.py", " ".join(popen.call_args[0][0]))
        status, body = server._of_admin_action({"action": "rebuild_walls", "symbol": SYM, "from_time": "2026-11-20 10:00",
                                                "to_time": "2026-11-20 08:00"})
        self.assertEqual(status, 400)
        view = server._of_admin_view()
        cfg = view["config"]
        btc = next(s for s in cfg["symbols"] if s["symbol"] == SYM)
        btc["walls_cluster_by_tf"] = "5m:1, 15m:3, 1h:6, 4h:10, 1d:20"
        cfg["walls"]["display_defaults"]["max_per_side"] = 4
        status, body = server._of_admin_action({"action": "save", "config": cfg})
        self.assertEqual(status, 200, body)
        self.assertEqual(server.OF_CONFIG.symbol(SYM)["walls_cluster_by_tf"]["15m"], 3)
        self.assertEqual(server._of_cfg()["walls"]["display_defaults"]["max_per_side"], 4)
        row = next(r for r in server._of_status_view()["rows"] if r["symbol"] == SYM)
        self.assertIn("active_bid", row["walls"])


class BrowserSmokeTest(unittest.TestCase):
    """orderflow.js / bang nhan dashboard.js chay bang node voi DOM gia (khong co node thi bo qua)."""

    def test_node_smoke(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("khong co node")
        script = Path(__file__).resolve().parent / "check_liq_walls_ui.js"
        out = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("check_liq_walls_ui: OK", out.stdout)

    def test_pages_have_preset_bar(self):
        boot = {"base": BASE, "csrf": "x", "username": "u", "symbols": [SYM]}
        from collections import defaultdict
        assets = defaultdict(str)
        for page in (server.dashboard_ui.app_page(boot, assets), server.dashboard_ui.full_page(boot, assets)):
            self.assertIn('id="ofPresets"', page)


if __name__ == "__main__":
    unittest.main()
