# TM - #LIQ-WALLS - Tường thanh khoản
"""Dot tuong thanh khoan: khoi tao wall tracker tu config, dung lai lich su (rebuild_walls) va truy van vung tuong.

- Collector live va rebuild dung CHUNG orderflow_logic.WallTracker (dieu kien + quy tac ket thuc cua detect_walls),
  id dot tuong la GUID tat dinh nen hai ben ghi de len nhau, khong nhan doi.
- rebuild_walls(symbol, from, to): chay tracker offline tren ob_snapshots + trade_footprint da luu, xoa roi ghi lai cac
  dot co first_seen trong khoang (tru dot collector dang theo doi). Chay lai bao nhieu lan so dong van vay.
- query(): doc liquidity_walls, gop vung theo khung chart, loc, xep hang - API /api/orderflow/walls, SSE va MCP
  get_liquidity_walls(from_time=...) dung chung.

Server goi: python orderflow_walls.py --job <id> (process rieng nhu backfill).
Tay:       python orderflow_walls.py --symbol BTCUSDT --from "2026-11-20 00:00" --to "2026-11-21 00:00" [--compare]
           (--from / --to: ISO UTC, 'YYYY-MM-DD HH:MM' UTC hoac epoch ms; --compare = khong ghi, so voi dong da luu)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

import orderflow_config
import orderflow_logic as logic
import orderflow_store

UTC = timezone.utc
MINUTE_MS = 60_000
REBUILD_WARMUP_MS = 30 * MINUTE_MS     # chay truoc moc dau de trang thai tracker dung luc vao khoang
REBUILD_TAIL_MS = 15 * MINUTE_MS       # chay qua moc cuoi de xep trang thai cac dot ket thuc ngay sau khoang
REBUILD_CHUNK_MS = 30 * MINUTE_MS
REBUILD_MAX_DAYS = 15                  # heatmap chi giu heatmap_days (mac dinh 14)
DEFAULT_STATUSES = ("ACTIVE", "PULLED", "CONSUMED")


def now_ms() -> int:
    return int(time.time() * 1000)


def make_tracker(sym: dict[str, Any], walls_cfg: dict[str, Any]) -> logic.WallTracker:
    return logic.WallTracker(
        sym["symbol"], bucket_size=sym["bucket_size"], wall_k=sym["wall_k"], range_pct=sym["depth_range_pct"],
        min_store_min=float(walls_cfg["min_store_persist_min"]),
        gap_tolerance_ms=int(walls_cfg["gap_tolerance_sec"]) * 1000,
        interval_ms=int(sym["snapshot_interval_sec"]) * 1000, res_ms=int(sym["footprint_res_sec"]) * 1000)


def snap_dict(row: Any) -> dict[str, Any]:
    return {"ts": row["ts"], "mid": row["mid"], "bucket_size": row["bucket_size"], "base_price": row["base_price"],
            "n_buckets": row["n_buckets"], "bids": orderflow_store.unpack(row["bids"]),
            "asks": orderflow_store.unpack(row["asks"])}


def parse_moment(text: Any) -> int:
    """epoch ms, ISO, hoac 'YYYY-MM-DD HH:MM' / 'YYYY-MM-DD' theo UTC."""
    value = str(text or "").strip()
    if not value:
        raise ValueError("thieu moc thoi gian")
    if value.isdigit():
        number = int(value)
        return number * 1000 if number < 10_000_000_000 else number
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return int(datetime.strptime(value, fmt).replace(tzinfo=UTC).timestamp() * 1000)
        except ValueError:
            pass
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"khong doc duoc moc thoi gian {text!r}") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return int(moment.timestamp() * 1000)


# ---------------------------------------------------------------- dung lai lich su

def replay(store: orderflow_store.OrderflowStore, sym: dict[str, Any], walls_cfg: dict[str, Any], start: int,
           end: int, *, settle_before: int | None = None, progress: Callable[[float], None] | None = None
           ) -> list[dict[str, Any]]:
    """Chay tracker tren snapshot + footprint da luu trong [start, end). Footprint o co ts <= snapshot duoc dua vao
    truoc snapshot do (nhu collector drain truoc khi xet). settle_before: chay tiep qua `end` toi khi moi dot co
    first_seen < settle_before da ket thuc (hoac het du lieu), de trang thai cuoi dung nhu live.
    Tra moi dong tracker sinh ra (ban cuoi cua tung id)."""
    tracker = make_tracker(sym, walls_cfg)
    res = int(sym["footprint_res_sec"])
    rows: dict[str, dict[str, Any]] = {}
    total = max(1, end - start)
    limit = now_ms() + 1

    def unsettled() -> bool:
        if settle_before is None:
            return False
        return any(w.stored and w.first_seen < settle_before for w in tracker.walls.values()) or             any(w.first_seen < settle_before for w in tracker.pending)

    with closing(store.conn()) as conn:
        cursor = start
        while cursor < end or (cursor < limit and unsettled()):
            stop = min(end if cursor < end else limit, cursor + REBUILD_CHUNK_MS)
            fp = [(r[0], r[1], r[2], r[3]) for r in conn.execute(
                "SELECT ts, price_bucket, buy_vol, sell_vol FROM trade_footprint WHERE symbol = ? AND res_sec = ? "
                "AND ts >= ? AND ts < ? ORDER BY ts", (sym["symbol"], res, cursor - res * 1000, stop))]
            k = 0
            for row in conn.execute("SELECT * FROM ob_snapshots WHERE symbol = ? AND ts >= ? AND ts < ? ORDER BY ts",
                                    (sym["symbol"], cursor, stop)):
                ts = row["ts"]
                j = k
                while j < len(fp) and fp[j][0] <= ts:
                    j += 1
                if j > k:
                    tracker.on_footprint(fp[k:j])
                    k = j
                tracker.on_snapshot(snap_dict(row))
                for item in tracker.take_changes():
                    rows[item["id"]] = item
            if k < len(fp):
                tracker.on_footprint(fp[k:])
            cursor = stop
            if progress:
                progress((cursor - start) / total)
    for item in tracker.close_all():
        rows[item["id"]] = item
    # Dot con mo o cuoi du lieu: con moi thi collector dang giu; cu hon gap_tolerance thi ket thuc UNKNOWN
    last = tracker.last_ts
    tolerance = int(walls_cfg["gap_tolerance_sec"]) * 1000
    for wall in tracker.walls.values():
        if wall.stored:
            rows[wall.id] = tracker._row(wall)
    if last is not None and now_ms() - last > tolerance:
        for item in rows.values():
            if item["status"] == "ACTIVE":
                item.update(status="UNKNOWN", ended_at=item["last_seen"])
    return list(rows.values())


def rebuild(config: orderflow_config.OrderflowConfig, symbol: str, start: int, end: int, *,
            job_id: str | None = None, compare: bool = False) -> dict[str, Any]:
    cfg = config.get()
    sym = config.symbol(symbol)
    if sym is None:
        raise ValueError(f"{symbol} chua khai trong order flow")
    if end <= start:
        raise ValueError("to phai sau from")
    if end - start > REBUILD_MAX_DAYS * orderflow_store.DAY_MS:
        raise ValueError(f"toi da {REBUILD_MAX_DAYS} ngay moi lan (heatmap chi giu {cfg['retention']['heatmap_days']} ngay)")
    store = orderflow_store.OrderflowStore(cfg["paths"]["db"])
    walls_cfg = cfg["walls"]
    report = (lambda frac: store.update_job(job_id, progress=round(min(0.99, frac), 4),
                                            message=f"dang dung lai {round(frac * 100)}%")) if job_id else None
    began = time.perf_counter()
    computed = replay(store, sym, walls_cfg, start - REBUILD_WARMUP_MS, min(end + REBUILD_TAIL_MS, now_ms() + 1),
                      settle_before=end, progress=report)
    keep = [r for r in computed if start <= int(r["first_seen"]) < end]
    summary: dict[str, Any] = {"symbol": sym["symbol"], "from": start, "to": end, "walls": len(keep),
                               "by_status": {}, "elapsed_sec": round(time.perf_counter() - began, 1)}
    for row in keep:
        summary["by_status"][row["status"]] = summary["by_status"].get(row["status"], 0) + 1
    live_since = now_ms() - int(walls_cfg["gap_tolerance_sec"]) * 1000
    if compare:
        stored = [r for r in store.walls(sym["symbol"], start, end + REBUILD_TAIL_MS)
                  if start <= int(r["first_seen"]) < end]
        summary["compare"] = compare_rows(stored, keep)
        return summary
    with closing(store.conn()) as conn, conn:
        summary["deleted"] = orderflow_store.OrderflowStore.delete_walls(conn, sym["symbol"], start, end, live_since)
        # Dot collector dang giu (ACTIVE moi cap nhat) khong ghi de: tracker live van dang cap nhat no
        live = {r[0] for r in conn.execute("SELECT id FROM liquidity_walls WHERE symbol = ? AND status = 'ACTIVE' "
                                           "AND last_seen >= ?", (sym["symbol"], live_since))}
        summary["written"] = orderflow_store.OrderflowStore.upsert_walls(conn, [r for r in keep if r["id"] not in live])
    return summary


def compare_rows(stored: list[dict[str, Any]], rebuilt: list[dict[str, Any]], first_seen_tol_ms: int = MINUTE_MS
                 ) -> dict[str, Any]:
    """Nghiem thu 3: cung tap (side, price, status), lech first_seen <= 1 phut."""
    def by_key(rows: Iterable[dict[str, Any]]) -> dict[tuple, list[dict[str, Any]]]:
        out: dict[tuple, list[dict[str, Any]]] = {}
        for row in rows:
            out.setdefault((row["side"], round(float(row["price"]), 8), row["status"]), []).append(row)
        return out

    a, b = by_key(stored), by_key(rebuilt)
    matched, drift, only_stored, only_rebuilt = 0, [], [], []
    for key in set(a) | set(b):
        left = sorted(a.get(key, []), key=lambda r: r["first_seen"])
        right = sorted(b.get(key, []), key=lambda r: r["first_seen"])
        for row in left:
            best = min(right, key=lambda r: abs(r["first_seen"] - row["first_seen"]), default=None)
            if best is not None and abs(best["first_seen"] - row["first_seen"]) <= first_seen_tol_ms:
                matched += 1
                right.remove(best)
                if best["first_seen"] != row["first_seen"]:
                    drift.append(abs(best["first_seen"] - row["first_seen"]))
            else:
                only_stored.append({k: row[k] for k in ("side", "price", "status", "first_seen")})
        only_rebuilt.extend({k: r[k] for k in ("side", "price", "status", "first_seen")} for r in right)
    return {"stored": len(stored), "rebuilt": len(rebuilt), "matched": matched,
            "max_first_seen_drift_ms": max(drift, default=0), "only_stored": only_stored[:20],
            "only_rebuilt": only_rebuilt[:20], "same": not only_stored and not only_rebuilt}


def run_job(config: orderflow_config.OrderflowConfig, job_id: str) -> dict[str, Any]:
    cfg = config.get()
    store = orderflow_store.OrderflowStore(cfg["paths"]["db"])
    job = store.job(job_id)
    if job is None:
        raise ValueError(f"khong co job {job_id}")
    store.update_job(job_id, status="running", pid=os.getpid(), message="bat dau dung lai lich su tuong")
    try:
        out = rebuild(config, job["symbol"], parse_moment(job["from_date"]), parse_moment(job["to_date"]), job_id=job_id)
    except Exception as exc:
        store.update_job(job_id, status="failed", finished_at=now_ms(), message=f"{type(exc).__name__}: {exc}"[:500])
        raise
    store.update_job(job_id, status="done", progress=1.0, finished_at=now_ms(), result=json.dumps(out),
                     message=f"xong: {out['walls']} dot tuong {out['by_status']}, {out['elapsed_sec']} giay")
    return out


# ---------------------------------------------------------------- truy van vung tuong (API, SSE, MCP)

def query(store: orderflow_store.OrderflowStore, sym: dict[str, Any], walls_cfg: dict[str, Any], *, start: int,
          end: int, tf: str = "", cluster: int | None = None, min_ratio: float | None = None,
          min_persist_min: float | None = None, max_per_side: int | None = None,
          statuses: Iterable[str] | None = None, max_distance_pct: float | None = None,
          price_min: float | None = None, price_max: float | None = None, mid: float | None = None,
          now: int | None = None) -> dict[str, Any]:
    """Dot tuong giao [start, end) -> loc tung dot (status, ratio, ton tai, vung gia) -> gop vung theo khung ->
    xep hang (ACTIVE trong max_distance_pct truoc, theo score) -> max_per_side moi phia."""
    now = now or now_ms()
    display = walls_cfg["display_defaults"]
    wanted = [s.strip().upper() for s in (statuses if statuses is not None else DEFAULT_STATUSES) if s and s.strip()]
    bad = [s for s in wanted if s not in logic.WALL_STATUSES]
    if bad:
        raise ValueError(f"statuses khong hop le {bad}, chi {list(logic.WALL_STATUSES)}")
    if tf and tf not in orderflow_config.WALL_TFS:
        raise ValueError(f"tf phai la mot trong {list(orderflow_config.WALL_TFS)}")
    buckets = int(cluster) if cluster is not None else (int(sym["walls_cluster_by_tf"].get(tf, 0)) if tf else 0)
    if buckets < 0:
        raise ValueError("cluster phai >= 0")
    ratio = float(sym["wall_k"]) if min_ratio is None else float(min_ratio)
    persist = float(display["min_persist_min"]) if min_persist_min is None else float(min_persist_min)
    limit = int(display["max_per_side"]) if max_per_side is None else int(max_per_side)
    distance = float(display["max_distance_pct"]) if max_distance_pct is None else float(max_distance_pct)
    rows = store.walls(sym["symbol"], start, end, statuses=wanted, now=now)
    picked = []
    for row in rows:
        alive_to = row["ended_at"] if row["ended_at"] is not None else (now if row["status"] == "ACTIVE"
                                                                         else row["last_seen"])
        if (alive_to - row["first_seen"]) / MINUTE_MS + 1e-9 < persist:
            continue
        if float(row["ratio_max"] or 0) + 1e-9 < ratio:
            continue
        if price_min is not None and float(row["price"]) + float(row["bucket_size"]) < price_min:
            continue
        if price_max is not None and float(row["price"]) > price_max:
            continue
        picked.append(row)
    zones = logic.cluster_walls(picked, cluster_buckets=buckets, now=now,
                                ref_persist_min=float(walls_cfg["score"]["ref_persist_min"]))
    ranked = logic.rank_walls(zones, mid=mid, max_per_side=limit, max_distance_pct=distance)
    size = float(sym["bucket_size"])
    for zone in ranked:
        for key in ("price", "price_low", "price_high", "price_at_end"):
            if zone.get(key) is not None:
                zone[key] = logic.round_price(zone[key], size)
        zone["had_gap"] = bool(zone["had_gap"])
        for key in ("qty_max", "qty_avg", "qty_last", "traded_at_level"):
            zone[key] = round(float(zone[key] or 0), 4)
        zone["ratio_max"] = round(float(zone["ratio_max"] or 0), 2)
        zone.pop("bucket_size", None)
        zone.pop("last_seen", None)
    return {"symbol": sym["symbol"], "from": start, "to": end, "tf": tf or None, "cluster_buckets": buckets,
            "min_ratio": ratio, "min_persist_min": persist, "max_per_side": limit, "statuses": wanted,
            "max_distance_pct": distance, "mid": mid, "matched": len(picked), "walls": ranked}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BAMCP: dung lai lich su dot tuong thanh khoan tu snapshot da luu")
    parser.add_argument("--config", default=os.environ.get("BAMCP_CONFIG") or str(Path(__file__).parent / "config.yaml"))
    parser.add_argument("--job")
    parser.add_argument("--symbol")
    parser.add_argument("--from", dest="from_time")
    parser.add_argument("--to", dest="to_time")
    parser.add_argument("--compare", action="store_true", help="khong ghi, chi so voi dong da luu (nghiem thu 3)")
    args = parser.parse_args(argv)
    config = orderflow_config.OrderflowConfig(args.config)
    try:
        if args.job:
            out = run_job(config, args.job)
        else:
            if not (args.symbol and args.from_time and args.to_time):
                parser.error("can --job hoac --symbol --from --to")
            out = rebuild(config, args.symbol.upper(), parse_moment(args.from_time), parse_moment(args.to_time),
                          compare=args.compare)
    except Exception:
        traceback.print_exc()
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
