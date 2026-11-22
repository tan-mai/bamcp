# TM - #BOOKMAP - Order flow Bookmap
"""Logic thuan cua order flow: dong bo so lenh, gom bucket, footprint, bong bong, volume profile, CVD,
heatmap, tuong thanh khoan va hap thu. Khong I/O, khong mang - test chay bang du lieu gia lap.

Quy uoc: gia bucket = floor(price / bucket_size) * bucket_size (bien duoi cua bucket). Thoi gian epoch ms UTC.
Lenh khop: (agg_id, ts, price, qty, is_buyer_maker); is_buyer_maker = True la BAN chu dong.
"""
from __future__ import annotations

import math
import uuid  # TM - #LIQ-WALLS - id dot tuong tat dinh
from collections import defaultdict
from typing import Any, Iterable, Iterator

EPS = 1e-9


def bucket_index(price: float, size: float) -> int:
    return int(math.floor(price / size + EPS))


def bucket_of(price: float, size: float) -> float:
    return round(bucket_index(price, size) * size, 10)


def round_price(price: float | None, size: float) -> float | None:
    """Lam tron gia hien thi theo so le cua bucket_size (10 -> 0 le, 0.5 -> 1 le, 0.01 -> 2 le)."""
    if price is None:
        return None
    decimals = max(0, -int(math.floor(math.log10(size) + EPS))) if size < 1 else 0
    if size < 1 and abs(round(size * 10 ** decimals) - size * 10 ** decimals) > EPS:
        decimals += 1
    return round(float(price), decimals)


# ---------------------------------------------------------------- so lenh cuc bo

class BookSync:
    """Dong bo so lenh theo dung thuat toan Binance.

    futures: bo event u < lastUpdateId; event dau phai U <= lastUpdateId <= u; moi event sau pu == u truoc.
    spot:    event dau phai U <= lastUpdateId + 1 <= u; moi event sau U == u truoc + 1.
    on_event / on_snapshot tra "buffered" | "ok" | "resync"; "resync" thi nguoi goi ghi gap, reset() roi lay snapshot moi.
    """

    MAX_BUFFER = 20_000

    def __init__(self, market: str = "futures"):
        self.market = market
        self.reset()

    def reset(self) -> None:
        self.bids: dict[float, float] = {}
        self.asks: dict[float, float] = {}
        self.buffer: list[dict[str, Any]] = []
        self.last_update_id: int | None = None
        self.last_u: int | None = None
        self.loaded = False        # da nap snapshot
        self.synced = False        # da ap event dau tien hop le
        self.last_event_ts: int | None = None
        self.reason = ""

    def on_event(self, ev: dict[str, Any]) -> str:
        if not self.loaded:
            self.buffer.append(ev)
            if len(self.buffer) > self.MAX_BUFFER:
                del self.buffer[: len(self.buffer) - self.MAX_BUFFER]
            return "buffered"
        return self._process(ev)

    def on_snapshot(self, last_update_id: int, bids: Iterable[Iterable[Any]], asks: Iterable[Iterable[Any]]) -> str:
        self.bids = {float(p): float(q) for p, q in bids if float(q) > 0}
        self.asks = {float(p): float(q) for p, q in asks if float(q) > 0}
        self.last_update_id = int(last_update_id)
        self.loaded = True
        self.synced = False
        self.last_u = None
        pending, self.buffer = self.buffer, []
        for ev in pending:
            status = self._process(ev)
            if status == "resync":
                return status
        return "ok"

    def _process(self, ev: dict[str, Any]) -> str:
        first_id, final_id = int(ev["U"]), int(ev["u"])
        lid = self.last_update_id
        if not self.synced:
            if self.market == "futures":
                if final_id < lid:
                    return "ok"   # cu hon snapshot: bo
                if not (first_id <= lid <= final_id):
                    self.reason = f"event dau U={first_id} u={final_id} khong phu lastUpdateId={lid}"
                    return "resync"
            else:
                if final_id <= lid:
                    return "ok"
                if not (first_id <= lid + 1 <= final_id):
                    self.reason = f"event dau U={first_id} u={final_id} khong phu lastUpdateId+1={lid + 1}"
                    return "resync"
            self.synced = True
        else:
            if self.market == "futures":
                prev = ev.get("pu")
                if prev is None or int(prev) != self.last_u:
                    self.reason = f"pu={prev} khac u truoc={self.last_u}"
                    return "resync"
            elif first_id != (self.last_u or 0) + 1:
                self.reason = f"U={first_id} khac u truoc + 1 = {(self.last_u or 0) + 1}"
                return "resync"
        self._apply(self.bids, ev.get("b") or [])
        self._apply(self.asks, ev.get("a") or [])
        self.last_u = final_id
        if ev.get("E") is not None:
            self.last_event_ts = int(ev["E"])
        return "ok"

    @staticmethod
    def _apply(side: dict[float, float], levels: Iterable[Iterable[Any]]) -> None:
        for price, qty in levels:
            p, q = float(price), float(qty)
            if q == 0:
                side.pop(p, None)   # xoa muc khong ton tai la binh thuong
            else:
                side[p] = q

    def best(self) -> tuple[float | None, float | None]:
        bid = max(self.bids) if self.bids else None
        ask = min(self.asks) if self.asks else None
        return bid, ask

    def levels(self) -> int:
        return len(self.bids) + len(self.asks)

    def prune(self, mid: float, range_pct: float) -> int:
        """Cat muc ngoai mid +- range_pct (collector goi voi depth_range_pct x 1.5)."""
        low, high = mid * (1 - range_pct), mid * (1 + range_pct)
        drop_b = [p for p in self.bids if p < low or p > high]
        drop_a = [p for p in self.asks if p < low or p > high]
        for p in drop_b:
            del self.bids[p]
        for p in drop_a:
            del self.asks[p]
        return len(drop_b) + len(drop_a)


def bucketize(bids: dict[float, float], asks: dict[float, float], *, mid: float, range_pct: float,
              bucket_size: float) -> dict[str, Any]:
    """Snapshot heatmap: hai mang float lien tiep tu base_price (bucket thap nhat), n_buckets phan tu."""
    low, high = mid * (1 - range_pct), mid * (1 + range_pct)
    base_idx = bucket_index(low, bucket_size)
    n = bucket_index(high, bucket_size) - base_idx + 1
    out_b, out_a = [0.0] * n, [0.0] * n
    for side, out in ((bids, out_b), (asks, out_a)):
        for price, qty in side.items():
            if low <= price <= high:
                i = bucket_index(price, bucket_size) - base_idx
                if 0 <= i < n:
                    out[i] += qty
    return {"base_price": round(base_idx * bucket_size, 10), "bucket_size": bucket_size, "n_buckets": n,
            "bids": out_b, "asks": out_a}


class SnapshotAgg:
    """Gop snapshot theo cua so res_sec (canh theo epoch): trung binh tung bucket tren hop cac dai gia, kem n_snapshots.
    add() tra cac cua so vua dong; close_all() dong cua so dang mo."""

    def __init__(self, res_sec: int):
        self.res_sec = res_sec
        self.res_ms = res_sec * 1000
        self.win: dict[str, Any] | None = None

    def add(self, snap: dict[str, Any]) -> list[dict[str, Any]]:
        np = _np()
        start = snap["ts"] - snap["ts"] % self.res_ms
        size = snap["bucket_size"]
        out = []
        if self.win is not None and (self.win["ts"] != start or abs(self.win["size"] - size) > EPS):
            out.append(self._close())
        b = np.asarray(snap["bids"], dtype=np.float64)
        a = np.asarray(snap["asks"], dtype=np.float64)
        lo = bucket_index(snap["base_price"] + size / 2, size)
        hi = lo + len(b)
        if self.win is None:
            self.win = {"ts": start, "size": size, "n": 0, "lo": lo, "b": np.zeros(len(b)), "a": np.zeros(len(b)),
                        "mid": 0.0, "bb": 0.0, "ba": 0.0}
        w = self.win
        w_hi = w["lo"] + len(w["b"])
        if lo < w["lo"] or hi > w_hi:                 # gia troi ra ngoai dai dang gop: noi rong mang
            new_lo, new_hi = min(lo, w["lo"]), max(hi, w_hi)
            pad = (w["lo"] - new_lo, new_hi - w_hi)
            w["b"], w["a"], w["lo"] = np.pad(w["b"], pad), np.pad(w["a"], pad), new_lo
        off = lo - w["lo"]
        w["b"][off: off + len(b)] += b
        w["a"][off: off + len(a)] += a
        w["n"] += 1
        w["mid"] += snap["mid"]
        w["bb"] += snap["best_bid"]
        w["ba"] += snap["best_ask"]
        return out

    def close_all(self) -> list[dict[str, Any]]:
        return [self._close()] if self.win is not None else []

    def _close(self) -> dict[str, Any]:
        w, self.win = self.win, None
        n = w["n"]
        return {"res_sec": self.res_sec, "ts": w["ts"], "n_snapshots": n, "mid": w["mid"] / n,
                "best_bid": w["bb"] / n, "best_ask": w["ba"] / n, "bucket_size": w["size"],
                "base_price": round(w["lo"] * w["size"], 10), "n_buckets": len(w["b"]),
                "bids": (w["b"] / n).tolist(), "asks": (w["a"] / n).tolist()}


# ---------------------------------------------------------------- lenh khop

class Footprint:
    """Cong buy/sell vol va so lenh theo (ts_floor(res), price_bucket). drain() tra phan moi tu lan truoc."""

    def __init__(self) -> None:
        self.cells: dict[tuple[int, int, float], list[float]] = {}

    def add(self, ts: int, price: float, qty: float, sell: bool, res_sec: int, bucket_size: float) -> None:
        res_ms = res_sec * 1000
        key = (res_sec, (ts // res_ms) * res_ms, bucket_of(price, bucket_size))
        cell = self.cells.get(key)
        if cell is None:
            cell = self.cells[key] = [0.0, 0.0, 0, 0]
        if sell:
            cell[1] += qty
            cell[3] += 1
        else:
            cell[0] += qty
            cell[2] += 1

    def drain(self) -> dict[int, list[tuple[int, float, float, float, int, int]]]:
        out: dict[int, list[tuple[int, float, float, float, int, int]]] = defaultdict(list)
        for (res, ts, pb), (bv, sv, bc, sc) in self.cells.items():
            out[res].append((ts, pb, bv, sv, int(bc), int(sc)))
        self.cells = {}
        return out


class BubbleMerger:
    """Gop cac aggTrade CUNG PHIA lien tiep trong bubble_merge_ms (tinh tu lenh dau nhom) thanh mot lenh.
    Gia la VWAP cua nhom. add() / flush() tra cac nhom da dong (chua loc min_qty)."""

    def __init__(self, merge_ms: int):
        self.merge_ms = merge_ms
        self.group: dict[str, Any] | None = None

    def add(self, agg_id: int, ts: int, price: float, qty: float, sell: bool) -> list[dict[str, Any]]:
        side = "SELL" if sell else "BUY"
        g = self.group
        if g is not None and g["side"] == side and ts - g["ts"] <= self.merge_ms:
            g["qty"] += qty
            g["notional"] += price * qty
            g["n_trades"] += 1
            g["last_agg_id"] = agg_id
            return []
        out = [self._close()] if g is not None else []
        self.group = {"ts": ts, "side": side, "qty": qty, "notional": price * qty, "n_trades": 1,
                      "first_agg_id": agg_id, "last_agg_id": agg_id}
        return out

    def flush(self, now_ms: int | None = None) -> list[dict[str, Any]]:
        """Dong nhom dang mo neu da qua cua so (now_ms) hoac dong han (now_ms=None)."""
        if self.group is None:
            return []
        if now_ms is not None and now_ms - self.group["ts"] <= self.merge_ms:
            return []
        return [self._close()]

    def _close(self) -> dict[str, Any]:
        g, self.group = self.group, None
        qty = g.pop("qty")
        notional = g.pop("notional")
        return {**g, "qty": qty, "price": notional / qty if qty else 0.0}


def big_trades_from(trades: Iterable[tuple[int, int, float, float, bool]], merge_ms: int,
                    min_qty: float) -> list[dict[str, Any]]:
    """Ban offline cua BubbleMerger cho backfill va test."""
    merger = BubbleMerger(merge_ms)
    out: list[dict[str, Any]] = []
    for agg_id, ts, price, qty, sell in trades:
        out.extend(g for g in merger.add(agg_id, ts, price, qty, sell) if g["qty"] >= min_qty)
    out.extend(g for g in merger.flush() if g["qty"] >= min_qty)
    return out


# ---------------------------------------------------------------- volume profile

def rebucket_profile(rows: Iterable[tuple[float, float, float]], bucket: float) -> list[dict[str, float]]:
    agg: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for price, buy, sell in rows:
        cell = agg[bucket_index(price, bucket)]
        cell[0] += buy
        cell[1] += sell
    return [{"price": round(i * bucket, 10), "buy": v[0], "sell": v[1], "total": v[0] + v[1]}
            for i, v in sorted(agg.items())]


def value_area(rows: list[dict[str, float]], bucket: float, pct: float = 0.7) -> dict[str, float | None]:
    """POC = bucket co tong khoi luong lon nhat (bang nhau lay bucket thap hon). Value area: bat dau tu POC,
    moi buoc mo rong sang phia co bucket ke tiep lon hon (bang nhau thi len tren) toi khi >= pct tong.
    Tra poc = giua bucket POC, vah = bien tren bucket cao nhat, val = bien duoi bucket thap nhat cua vung."""
    if not rows:
        return {"poc": None, "vah": None, "val": None}
    # Lap day cac bucket trong (khong co lenh) de mo rong vung theo dung thu tu gia
    first, last = bucket_index(rows[0]["price"], bucket), bucket_index(rows[-1]["price"], bucket)
    vols = [0.0] * (last - first + 1)
    for r in rows:
        vols[bucket_index(r["price"], bucket) - first] += r["total"]
    total = sum(vols)
    poc = max(range(len(vols)), key=lambda i: (vols[i], -i))
    lo = hi = poc
    acc = vols[poc]
    target = pct * total
    while acc < target - EPS and (lo > 0 or hi < len(vols) - 1):
        up = vols[hi + 1] if hi + 1 < len(vols) else -1.0
        down = vols[lo - 1] if lo > 0 else -1.0
        if up >= down:
            hi += 1
            acc += up
        else:
            lo -= 1
            acc += down
    return {"poc": round((first + poc) * bucket + bucket / 2, 10), "vah": round((first + hi + 1) * bucket, 10),
            "val": round((first + lo) * bucket, 10)}


def volume_nodes(rows: list[dict[str, float]], top: int = 3) -> dict[str, list[dict[str, float]]]:
    """HVN = dinh cuc bo cua profile (lam muot 3 bucket), LVN = day cuc bo nam giua hai dinh."""
    if len(rows) < 3:
        return {"hvn": [], "lvn": []}
    totals = [r["total"] for r in rows]
    smooth = [sum(totals[max(0, i - 1): i + 2]) / len(totals[max(0, i - 1): i + 2]) for i in range(len(totals))]
    peaks = [i for i in range(1, len(smooth) - 1) if smooth[i] >= smooth[i - 1] and smooth[i] > smooth[i + 1]]
    troughs = [i for i in range(1, len(smooth) - 1) if smooth[i] <= smooth[i - 1] and smooth[i] < smooth[i + 1]]
    if peaks:
        troughs = [i for i in troughs if peaks[0] < i < peaks[-1]]
    hvn = sorted(peaks, key=lambda i: -smooth[i])[:top]
    lvn = sorted(troughs, key=lambda i: smooth[i])[:top]
    pick = lambda i: {"price": rows[i]["price"], "volume": round(rows[i]["total"], 6)}  # noqa: E731
    return {"hvn": [pick(i) for i in hvn], "lvn": [pick(i) for i in lvn]}


# ---------------------------------------------------------------- CVD

def cvd_points(rows: list[tuple[int, float, float, float, float]], *, base: float = 0.0,
               day_anchor: bool = False, day_base: dict[int, float] | None = None) -> list[dict[str, float]]:
    """rows (t, buy, sell, high_bucket, low_bucket) -> [{t, buy, sell, delta, cvd}]. day_anchor: ve 0 dau moi ngay
    UTC; day_base[day_start] la delta tu dau ngay toi moc from (chi ngay dau tien can)."""
    out, cvd, day = [], base, None
    for t, buy, sell, *_ in rows:
        if day_anchor:
            d = t - t % 86_400_000
            if d != day:
                cvd = (day_base or {}).get(d, 0.0) if day is None else 0.0
                day = d
        delta = buy - sell
        cvd += delta
        out.append({"t": t, "buy": buy, "sell": sell, "delta": delta, "cvd": cvd})
    return out


def divergence(points: list[dict[str, float]], highs: list[float], lows: list[float]) -> dict[str, Any]:
    """Phan ky don gian: doan cuoi (1/4 chuoi) gia tao dinh / day moi so voi phan truoc ma CVD khong xac nhan."""
    n = len(points)
    if n < 8:
        return {"type": None, "note": "chuoi qua ngan de xet phan ky (can >= 8 diem)"}
    k = max(2, n // 4)
    cvd = [p["cvd"] for p in points]
    old_h, new_h = max(highs[:-k]), max(highs[-k:])
    old_l, new_l = min(lows[:-k]), min(lows[-k:])
    old_c_h, new_c_h = max(cvd[:-k]), max(cvd[-k:])
    old_c_l, new_c_l = min(cvd[:-k]), min(cvd[-k:])
    if new_h > old_h and new_c_h <= old_c_h:
        return {"type": "bearish", "note": f"gia tao dinh moi ({new_h:g} > {old_h:g}) trong {k} diem cuoi nhung CVD "
                f"khong vuot dinh cu ({new_c_h:.4g} <= {old_c_h:.4g}): luc mua chu dong yeu di"}
    if new_l < old_l and new_c_l >= old_c_l:
        return {"type": "bullish", "note": f"gia tao day moi ({new_l:g} < {old_l:g}) trong {k} diem cuoi nhung CVD "
                f"khong thung day cu ({new_c_l:.4g} >= {old_c_l:.4g}): luc ban chu dong yeu di"}
    return {"type": None, "note": "khong thay phan ky: CVD di cung chieu dinh / day cua gia"}


# ---------------------------------------------------------------- heatmap (numpy)

def _np():
    import numpy  # noqa: PLC0415 - chi server can numpy, collector khong
    return numpy


def heatmap_grid(snaps: Iterable[tuple], *, start: int, end: int, step: int, price_min: float, price_max: float,
                 bucket_size: float, max_rows: int, unpack) -> dict[str, Any]:
    """Downsample snapshot thanh luoi n_cols x n_rows. Moi cot = trung binh cac snapshot trong buoc;
    qua max_rows bucket thi gop k bucket thanh mot (cong so luong). snaps: (ts, base_price, size, n, bids, asks,
    best_bid, best_ask[, weight]); weight = so snapshot ma dong do dai dien (dong gop san 10s / 60s / 300s), mac dinh 1.
    Snapshot co bucket_size khac (doi config) bi bo qua."""
    np = _np()
    n_cols = max(1, int(math.ceil((end - start) / step)))
    raw_rows = bucket_index(price_max, bucket_size) - bucket_index(price_min, bucket_size) + 1
    k = max(1, int(math.ceil(raw_rows / max_rows)))
    out_size = round(bucket_size * k, 10)
    grid_base_idx = bucket_index(price_min, out_size) * k        # theo don vi bucket goc, chia het cho k
    n_rows = (bucket_index(price_max, bucket_size) - grid_base_idx) // k + 1
    acc_b = np.zeros((n_cols, n_rows), dtype=np.float64)
    acc_a = np.zeros((n_cols, n_rows), dtype=np.float64)
    counts = np.zeros(n_cols, dtype=np.int64)
    bbo = np.zeros((n_cols, 2), dtype=np.float64)
    for row in snaps:
        ts, base, size, n, bids, asks, best_bid, best_ask = row[:8]
        weight = row[8] if len(row) > 8 else 1
        if abs(size - bucket_size) > EPS * max(1.0, bucket_size):
            continue
        col = int((ts - start) // step)
        if col < 0 or col >= n_cols:
            continue
        counts[col] += weight
        bbo[col, 0] += best_bid * weight
        bbo[col, 1] += best_ask * weight
        off = bucket_index(base, bucket_size) - grid_base_idx   # bucket goc dau tien cua snapshot trong luoi
        lo, hi = max(0, -off), min(n, n_rows * k - off)          # phan cua snapshot nam trong luoi
        if hi <= lo:
            continue
        b = np.frombuffer(unpack(bids), dtype=np.float32)[lo:hi]
        a = np.frombuffer(unpack(asks), dtype=np.float32)[lo:hi]
        if weight != 1:
            b = b * weight
            a = a * weight
        if k == 1:
            acc_b[col, off + lo: off + hi] += b
            acc_a[col, off + lo: off + hi] += a
        else:
            rows = (np.arange(lo, hi, dtype=np.int64) + off) // k
            acc_b[col] += np.bincount(rows, weights=b, minlength=n_rows)[:n_rows]
            acc_a[col] += np.bincount(rows, weights=a, minlength=n_rows)[:n_rows]
    div = np.maximum(counts, 1)[:, None]
    bids_out = (acc_b / div).astype(np.float32).ravel()
    asks_out = (acc_a / div).astype(np.float32).ravel()
    # Cat 16 bit thap cua mantissa (con ~3 chu so co nghia): mau heatmap khong can hon, payload nen gon hon nhieu
    for arr in (bids_out, asks_out):
        view = arr.view(np.uint32)
        view &= np.uint32(0xFFFF0000)
    filled = counts > 0
    bbo_out = [[round(float(bbo[i, 0] / counts[i]), 10), round(float(bbo[i, 1] / counts[i]), 10)]
               if filled[i] else None for i in range(n_cols)]
    return {"t": [start + i * step for i in range(n_cols)], "step": step, "base_price": round(grid_base_idx * bucket_size, 10),
            "bucket_size": out_size, "n_rows": n_rows, "n_cols": n_cols, "filled": [bool(x) for x in filled],
            "counts": [int(x) for x in counts], "bids": bids_out, "asks": asks_out, "bbo": bbo_out}


# ---------------------------------------------------------------- tuong thanh khoan, hap thu

def _snap_matrix(snaps: list[dict[str, Any]], bucket_size: float):
    """Dua snapshot ve chung mot luoi gia. Tra (ts, mid, base_idx, B, A) voi B/A[t, j] = qty tai bucket base_idx + j."""
    np = _np()
    snaps = [s for s in snaps if abs(s["bucket_size"] - bucket_size) <= EPS * max(1.0, bucket_size)]
    if not snaps:
        return None
    lows = [bucket_index(s["base_price"], bucket_size) for s in snaps]
    highs = [lo + s["n_buckets"] for lo, s in zip(lows, snaps)]
    base, top = min(lows), max(highs)
    B = np.zeros((len(snaps), top - base), dtype=np.float64)
    A = np.zeros_like(B)
    for t, (lo, s) in enumerate(zip(lows, snaps)):
        off = lo - base
        B[t, off: off + s["n_buckets"]] = np.asarray(s["bids"], dtype=np.float64)
        A[t, off: off + s["n_buckets"]] = np.asarray(s["asks"], dtype=np.float64)
    ts = np.array([s["ts"] for s in snaps], dtype=np.int64)
    mid = np.array([s["mid"] for s in snaps], dtype=np.float64)
    return ts, mid, base, B, A


def _runs(index: Any, max_missing: int) -> list[tuple[int, int]]:
    """Chia day chi so tang dan thanh cac doan, cho phep dut toi da max_missing snapshot."""
    out, s0, prev = [], None, None
    for i in index:
        i = int(i)
        if s0 is None:
            s0 = prev = i
        elif i - prev > max_missing + 1:
            out.append((s0, prev))
            s0 = prev = i
        else:
            prev = i
    if s0 is not None:
        out.append((s0, prev))
    return out


def _traded(fp_by_bucket: dict[int, list[tuple[int, float, float]]], j: int, t0: int, t1: int, side: str,
            res_ms: int) -> float:
    """Khoi luong khop vao bucket j trong [t0, t1]: tuong bid bi ban chu dong an (sell_vol), tuong ask bi mua an."""
    total = 0.0
    for ts, buy, sell in fp_by_bucket.get(j, ()):
        if ts + res_ms > t0 and ts <= t1:
            total += sell if side == "BID" else buy
    return total


# TM - #LIQ-WALLS - Tường thanh khoản: dieu kien tuong va quy tac ket thuc tach ra dung chung cho detect_walls (theo
# cua so, get_liquidity_walls) va WallTracker (tang dan, collector + rebuild_walls). Khong co thuat toan thu hai.
WALL_RULES: dict[str, float] = {"max_missing": 2, "pull_window_ms": 30_000, "pull_drop": 0.7, "near_pct": 0.003,
                                "pull_traded_max": 0.3, "consumed_traded_min": 0.5}


def wall_median(qty: Any, in_range: Any) -> float | None:
    """Median qty > 0 cua cac bucket cung phia trong range o MOT snapshot; duoi 3 muc thi khong xet tuong."""
    np = _np()
    vals = qty[in_range & (qty > 0)]
    return float(np.median(vals)) if vals.size >= 3 else None


def wall_end_status(*, price: float, side: str, q_before: float, t_last: int,
                    after: list[tuple[int, float, float]], traded: Any,
                    pull_window_ms: float = 30_000, pull_drop: float = 0.7, near_pct: float = 0.003,
                    pull_traded_max: float = 0.3, consumed_traded_min: float = 0.5) -> dict[str, Any]:
    """Trang thai khi tuong ngung thoa dieu kien (snapshot cuoi thoa = t_last). after = (ts, qty tai bucket, mid) cua
    cac snapshot SAU t_last theo thu tu (it nhat mot). traded(t0, t1) = khoi luong khop vao bucket o phia an tuong.
    PULLED: giam >= pull_drop trong pull_window khi gia cach <= near_pct ma khop < pull_traded_max luong giam.
    CONSUMED: khop >= consumed_traded_min luong giam. Con lai FADED."""
    win = [x for x in after if t_last < x[0] <= t_last + pull_window_ms]
    q_fast = min(x[1] for x in win) if win else q_before
    fast = q_before > 0 and (q_before - q_fast) >= pull_drop * q_before
    t_end = int(win[-1][0]) if win else int(after[0][0])
    if not fast:
        later = [x for x in after if t_last < x[0] <= t_last + 5 * pull_window_ms]
        q_after = min(x[1] for x in later) if later else q_before
        t_end = int(later[-1][0]) if later else t_end
    else:
        q_after = q_fast
    decrease = max(0.0, q_before - q_after)
    done = traded(t_last, t_end)
    mid_after = float((win[0] if win else after[0])[2])
    near = abs(mid_after - price) / price <= near_pct
    if decrease > 0 and done >= consumed_traded_min * decrease:
        status = "CONSUMED"
    elif fast and near and done < pull_traded_max * decrease:
        status = "PULLED"
    else:
        status = "FADED"
    return {"status": status, "ended_at": int(t_last), "qty_before_drop": round(q_before, 6),
            "qty_after_drop": round(q_after, 6), "traded_at_level": round(done, 6), "mid_after": mid_after,
            "t_end": t_end}


def detect_walls(snaps: list[dict[str, Any]], fp_rows: Iterable[tuple[int, float, float, float]], *,
                 bucket_size: float, wall_k: float, min_persist_min: float, range_pct: float,
                 include_inactive: bool = False, res_ms: int = 5000, max_missing: int = 2,
                 pull_window_ms: int = 30_000, pull_drop: float = 0.7, near_pct: float = 0.003,
                 pull_traded_max: float = 0.3, consumed_traded_min: float = 0.5) -> list[dict[str, Any]]:
    """Muc 9.1: tuong = bucket qty >= wall_k x median(qty cac bucket cung phia trong range), ton tai lien tuc
    >= min_persist_min phut (dut toi da 2 snapshot). Trang thai ACTIVE / PULLED / CONSUMED / FADED.
    fp_rows: (ts, price_bucket, buy_vol, sell_vol) footprint res nho."""
    np = _np()
    built = _snap_matrix(snaps, bucket_size)
    if built is None:
        return []
    ts, mid, base, B, A = built
    T, N = B.shape
    prices = (np.arange(N) + base) * bucket_size
    in_range = np.abs(prices[None, :] - mid[:, None]) <= (range_pct * mid)[:, None]
    fp: dict[int, list[tuple[int, float, float]]] = defaultdict(list)
    for t, pb, buy, sell in fp_rows:
        fp[bucket_index(pb, bucket_size) - base].append((int(t), float(buy), float(sell)))
    last_mid = float(mid[-1])
    out: list[dict[str, Any]] = []
    for side, M in (("BID", B), ("ASK", A)):
        thr = np.full(T, np.inf)
        for t in range(T):
            # TM - #LIQ-WALLS - Tường thanh khoản: cung ham dieu kien voi WallTracker
            med = wall_median(M[t], in_range[t])
            if med is not None:
                thr[t] = wall_k * med
        mask = (M >= thr[:, None]) & in_range & (M > 0)
        for j in np.nonzero(mask.any(axis=0))[0]:
            for i0, i1 in _runs(np.nonzero(mask[:, j])[0], max_missing):
                persisted = (ts[i1] - ts[i0]) / 60000.0
                if persisted + EPS < min_persist_min:
                    continue
                price = float(prices[j])
                active = i1 >= T - 1 - max_missing
                status, detail = "ACTIVE", {}
                if not active:
                    # TM - #LIQ-WALLS - Tường thanh khoản: quy tac ket thuc dung chung voi WallTracker
                    stop = max(int(np.searchsorted(ts, ts[i1] + 5 * pull_window_ms, side="right")), i1 + 2)
                    end = wall_end_status(
                        price=price, side=side, q_before=float(M[max(i0, i1 - 2): i1 + 1, j].mean()),
                        t_last=int(ts[i1]),
                        after=[(int(ts[k]), float(M[k, j]), float(mid[k])) for k in range(i1 + 1, min(T, stop))],
                        traded=lambda t0, t1, j=j, side=side: _traded(fp, int(j), t0, t1, side, res_ms),
                        pull_window_ms=pull_window_ms, pull_drop=pull_drop, near_pct=near_pct,
                        pull_traded_max=pull_traded_max, consumed_traded_min=consumed_traded_min)
                    status = end["status"]
                    detail = {k: end[k] for k in ("ended_at", "qty_before_drop", "qty_after_drop", "traded_at_level")}
                    if not include_inactive:
                        continue
                if abs(price - last_mid) / last_mid > range_pct:
                    continue
                out.append({"price": price, "side": side, "qty_now": round(float(M[T - 1, j]), 6),
                            "qty_avg": round(float(M[i0: i1 + 1, j].mean()), 6), "first_seen": int(ts[i0]),
                            "persisted_min": round(persisted, 1),
                            "distance_pct": round((price - last_mid) / last_mid * 100, 3), "status": status, **detail})
    order = {"ACTIVE": 0, "PULLED": 1, "CONSUMED": 2, "FADED": 3}
    out.sort(key=lambda w: (order[w["status"]], -w["qty_avg"]))
    return out


# ---------------------------------------------------------------- dot tuong: theo doi tang dan + gop vung
# TM - #LIQ-WALLS - Tường thanh khoản

WALL_ID_NS = uuid.UUID("6f1d3c52-8a47-4c1e-9b0a-1c2d3e4f5a6b")
WALL_STATUSES = ("ACTIVE", "PULLED", "CONSUMED", "FADED", "UNKNOWN")


def wall_id(symbol: str, side: str, bucket: int, first_seen: int) -> str:
    """GUID tat dinh: tracker live va rebuild_walls tinh ra cung id cho cung mot dot tuong, nen ghi de len nhau
    thay vi nhan doi, va rebuild chay lai bao nhieu lan so dong van vay."""
    return str(uuid.uuid5(WALL_ID_NS, f"{symbol}|{side}|{int(bucket)}|{int(first_seen)}"))


class _Wall:
    __slots__ = ("id", "side", "j", "price", "first_seen", "last_seen", "misses", "miss_q", "tail", "qty_first",
                 "qty_max", "qty_max_ts", "qty_last", "qty_sum", "qty_n", "ratio_max", "median_ref", "traded",
                 "touches", "near", "had_gap", "stored", "after", "end", "dirty", "pfp")

    def __init__(self, side: str, j: int, price: float, ts: int, qty: float, median: float):
        self.id: str | None = None
        self.side, self.j, self.price = side, j, price
        self.first_seen = self.last_seen = ts
        self.misses, self.miss_q, self.tail = 0, [], [qty]
        self.qty_first = self.qty_max = self.qty_last = qty
        self.qty_max_ts = ts
        self.qty_sum, self.qty_n = qty, 1
        self.ratio_max, self.median_ref = qty / median, median
        self.traded, self.touches, self.near, self.had_gap = 0.0, 0, False, False
        self.stored, self.after, self.end, self.dirty = False, [], None, True
        self.pfp: list[tuple[int, float]] = []     # footprint nhan trong luc cho xep trang thai


class WallTracker:
    """Theo doi tung dot tuong theo tung snapshot so lenh da gom bucket. Collector live va rebuild_walls (offline tren
    ob_snapshots + trade_footprint) dung CHUNG lop nay, nen cung du lieu thi ra cung ket qua.

    Dieu kien tuong (wall_median) va quy tac ket thuc (wall_end_status) la cua detect_walls. Mot bucket thoa dieu kien
    la ung vien, cho dut toi da max_missing snapshot. Ung vien ton tai >= min_store_min phut thanh dot tuong (dong
    ACTIVE). Het thoa dieu kien thi doi du snapshot sau do (cua so rut / an) va footprint roi moi xep PULLED / CONSUMED /
    FADED. Lo trong chuoi snapshot (mat ket noi, resync, restart) <= gap_tolerance_ms: dot tuong noi tiep, had_gap = 1;
    dai hon: dot dang mo ket thuc UNKNOWN tai dau lo. Thoi gian epoch ms UTC.
    """

    def __init__(self, symbol: str, *, bucket_size: float, wall_k: float, range_pct: float,
                 min_store_min: float = 10.0, gap_tolerance_ms: int = 90_000, interval_ms: int = 2000,
                 res_ms: int = 5000, fp_lag_ms: int = 5000, rules: dict[str, float] | None = None):
        self.symbol = symbol
        self.size, self.wall_k, self.range_pct = float(bucket_size), float(wall_k), float(range_pct)
        self.min_store_ms = float(min_store_min) * 60_000
        self.gap_tolerance_ms = int(gap_tolerance_ms)
        # Lo lon hon 3 chu ky snapshot (khong phai tre vong lap) moi tinh la gap
        self.interval_ms = max(1, int(interval_ms))
        self.hole_ms = max(3 * self.interval_ms, 6000)
        self.res_ms, self.fp_lag_ms = int(res_ms), int(fp_lag_ms)
        self.rules = {**WALL_RULES, **(rules or {})}
        self.walls: dict[tuple[str, int], _Wall] = {}
        self.pending: list[_Wall] = []
        self.fp: dict[int, list[tuple[int, float, float]]] = defaultdict(list)
        self.last_ts: int | None = None
        self.last_mid: float | None = None
        self.changed: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------ dau vao
    def on_footprint(self, rows: Iterable[tuple]) -> None:
        """(ts o footprint, price_bucket, buy_vol, sell_vol, ...): dong moi drain cua collector hoac dong DB."""
        for row in rows:
            ts, pb, buy, sell = int(row[0]), float(row[1]), float(row[2]), float(row[3])
            j = bucket_index(pb, self.size)
            self.fp[j].append((ts, buy, sell))
            for side in ("BID", "ASK"):
                wall = self.walls.get((side, j))
                if wall is not None and ts + self.res_ms > wall.first_seen:
                    wall.traded += sell if side == "BID" else buy
                    wall.dirty = True
            for wall in self.pending:
                if wall.j == j:
                    wall.pfp.append((ts, sell if wall.side == "BID" else buy))

    def _traded(self, j: int, t0: int, t1: int, side: str) -> float:
        return _traded({j: self.fp.get(j, [])}, j, t0, t1, side, self.res_ms)

    def on_snapshot(self, snap: dict[str, Any]) -> None:
        np = _np()
        ts, mid = int(snap["ts"]), float(snap["mid"])
        if abs(float(snap["bucket_size"]) - self.size) > EPS * max(1.0, self.size):
            return
        if self.last_ts is not None and ts - self.last_ts > self.gap_tolerance_ms:
            self._break(self.last_ts)
        elif self.last_ts is not None and ts - self.last_ts > self.hole_ms:
            for wall in self.walls.values():
                wall.had_gap = wall.dirty = True
        b0 = bucket_index(float(snap["base_price"]), self.size)
        n = int(snap["n_buckets"])
        prices = (np.arange(n) + b0) * self.size
        in_range = np.abs(prices - mid) <= self.range_pct * mid
        mid_j = bucket_index(mid, self.size)
        seen: set[tuple[str, int]] = set()
        for side, raw in (("BID", snap["bids"]), ("ASK", snap["asks"])):
            qty = np.asarray(raw, dtype=np.float64)
            med = wall_median(qty, in_range)
            if med is not None:
                hits = np.nonzero((qty >= self.wall_k * med) & in_range & (qty > 0))[0]
                for i in hits:
                    j = b0 + int(i)
                    key = (side, j)
                    seen.add(key)
                    q = float(qty[i])
                    wall = self.walls.get(key)
                    if wall is None:
                        wall = self.walls[key] = _Wall(side, j, float(prices[i]), ts, q, med)
                        self._backfill_traded(wall)
                    else:
                        wall.qty_sum += sum(x[1] for x in wall.miss_q) + q
                        wall.qty_n += len(wall.miss_q) + 1
                        wall.tail = (wall.tail + [x[1] for x in wall.miss_q] + [q])[-3:]
                        wall.misses, wall.miss_q, wall.last_seen = 0, [], ts
                        if q > wall.qty_max:
                            wall.qty_max, wall.qty_max_ts = q, ts
                        if q / med > wall.ratio_max:
                            wall.ratio_max, wall.median_ref = q / med, med
                    wall.qty_last = q
                    wall.dirty = True
            for key, wall in list(self.walls.items()):
                if key[0] != side or key in seen:
                    continue
                q = float(qty[wall.j - b0]) if 0 <= wall.j - b0 < n else 0.0
                wall.qty_last = q
                wall.misses += 1
                if wall.misses > self.rules["max_missing"]:
                    del self.walls[key]
                    if wall.stored:
                        # Giong detect_walls: moi snapshot SAU lan thoa cuoi (ke ca cac lan dut) la mau sau ket thuc
                        wall.after = wall.miss_q + [(ts, q, mid)]
                        self.pending.append(wall)
                else:
                    wall.miss_q.append((ts, q, mid))
            for wall in self.pending:
                if wall.side == side and wall.after[-1][0] != ts:
                    wall.after.append((ts, float(qty[wall.j - b0]) if 0 <= wall.j - b0 < n else 0.0, mid))
        for wall in self.walls.values():
            near = abs(mid_j - wall.j) <= 1
            if near and not wall.near:
                wall.touches += 1
            wall.near = near
            if not wall.stored and wall.last_seen - wall.first_seen >= self.min_store_ms - EPS:
                wall.stored = True
                wall.id = wall_id(self.symbol, wall.side, wall.j, wall.first_seen)
        self.last_ts, self.last_mid = ts, mid
        self._settle(ts)
        self._prune_fp(ts)

    def _backfill_traded(self, wall: _Wall) -> None:
        """Ung vien moi: cong phan footprint da nhan cua o chua first_seen (live: o dang chay da drain mot phan)."""
        for ts, buy, sell in self.fp.get(wall.j, ()):
            if ts + self.res_ms > wall.first_seen:
                wall.traded += sell if wall.side == "BID" else buy

    # ------------------------------------------------------------ ket thuc dot
    def _settle(self, now: int) -> None:
        """Dot da het thoa dieu kien: du cua so sau (va footprint toi t_end da du) thi xep trang thai."""
        keep = []
        pw = self.rules["pull_window_ms"]
        for wall in self.pending:
            after = wall.after
            span = after[-1][0] - wall.last_seen
            if span <= pw or (span <= 5 * pw and not self._fast(wall)):
                keep.append(wall)
                continue
            end = self._end_status(wall)
            if now < end["t_end"] + self.res_ms + self.fp_lag_ms:
                keep.append(wall)
                continue
            self._finish(wall, end)
        self.pending = keep

    def _fast(self, wall: _Wall) -> bool:
        pw = self.rules["pull_window_ms"]
        q_before = self._q_before(wall)
        win = [q for t, q, _ in wall.after if t <= wall.last_seen + pw]
        return bool(win) and q_before > 0 and (q_before - min(win)) >= self.rules["pull_drop"] * q_before

    @staticmethod
    def _q_before(wall: _Wall) -> float:
        np = _np()
        return float(np.asarray(wall.tail, dtype=np.float64).mean())

    def _end_status(self, wall: _Wall) -> dict[str, Any]:
        r = self.rules
        return wall_end_status(
            price=wall.price, side=wall.side, q_before=self._q_before(wall), t_last=wall.last_seen, after=wall.after,
            traded=lambda t0, t1: self._traded(wall.j, t0, t1, wall.side), pull_window_ms=r["pull_window_ms"],
            pull_drop=r["pull_drop"], near_pct=r["near_pct"], pull_traded_max=r["pull_traded_max"],
            consumed_traded_min=r["consumed_traded_min"])

    def _finish(self, wall: _Wall, end: dict[str, Any] | None) -> None:
        if end is None:
            wall.end = {"status": "UNKNOWN", "ended_at": wall.last_seen, "qty_before_drop": None,
                        "qty_after_drop": None, "price_at_end": self.last_mid}
        else:
            wall.end = {"status": end["status"], "ended_at": end["ended_at"], "qty_before_drop": end["qty_before_drop"],
                        "qty_after_drop": end["qty_after_drop"], "price_at_end": end["mid_after"]}
            # Khop tai muc trong ca doi tuong: luc dung + toi het cua so ket thuc
            wall.traded += sum(v for t, v in wall.pfp if t <= end["t_end"])
        wall.dirty = True
        self.changed[wall.id] = self._row(wall)

    def _break(self, gap_start: int) -> None:
        """Lo dai hon gap_tolerance: dot dang mo ket thuc UNKNOWN tai dau lo; dot dang cho xep trang thai thi xep
        bang phan du lieu da co (khong co snapshot nao sau thi UNKNOWN)."""
        for wall in self.pending:
            self._finish(wall, self._end_status(wall) if wall.after else None)
        self.pending = []
        for wall in self.walls.values():
            if wall.stored:
                wall.last_seen = min(wall.last_seen, gap_start)
                wall.end = {"status": "UNKNOWN", "ended_at": gap_start, "qty_before_drop": None, "qty_after_drop": None,
                            "price_at_end": self.last_mid}
                self.changed[wall.id] = self._row(wall)
        self.walls = {}

    def _prune_fp(self, now: int) -> None:
        if now % 60_000 > 2500:          # moi phut mot lan la du
            return
        horizon = now - 15 * 60_000
        for j in list(self.fp):
            rows = [r for r in self.fp[j] if r[0] >= horizon]
            if rows:
                self.fp[j] = rows
            else:
                del self.fp[j]

    # ------------------------------------------------------------ dau ra
    def _row(self, wall: _Wall) -> dict[str, Any]:
        end = wall.end or {}
        return {"id": wall.id, "symbol": self.symbol, "side": wall.side, "price": wall.price, "bucket": wall.j,
                "bucket_size": self.size, "first_seen": wall.first_seen, "last_seen": wall.last_seen,
                "ended_at": end.get("ended_at"), "status": end.get("status", "ACTIVE"),
                "qty_first": round(wall.qty_first, 6), "qty_max": round(wall.qty_max, 6), "qty_max_ts": wall.qty_max_ts,
                "qty_last": round(wall.qty_last, 6), "qty_avg": round(wall.qty_sum / wall.qty_n, 6),
                "ratio_max": round(wall.ratio_max, 4), "median_ref": round(wall.median_ref, 6),
                "traded_at_level": round(wall.traded, 6), "touches": wall.touches,
                "qty_before_drop": end.get("qty_before_drop"), "qty_after_drop": end.get("qty_after_drop"),
                "price_at_end": end.get("price_at_end"), "had_gap": int(wall.had_gap)}

    def take_changes(self) -> list[dict[str, Any]]:
        """Dong can ghi tu lan goi truoc: dot moi / da ket thuc, va dot ACTIVE co thay doi (cap nhat dinh ky)."""
        for wall in self.walls.values():
            if wall.stored and wall.dirty:
                self.changed[wall.id] = self._row(wall)
            wall.dirty = False
        out, self.changed = list(self.changed.values()), {}
        return out

    def close_all(self) -> list[dict[str, Any]]:
        """Het du lieu (cuoi khoang rebuild, collector dung): xep dot dang cho bang du lieu da co. Dot ACTIVE giu
        nguyen - collector khoi dong lai noi tiep (hoac dong UNKNOWN neu da qua gap_tolerance)."""
        for wall in self.pending:
            self._finish(wall, self._end_status(wall))
        self.pending = []
        return self.take_changes()

    def stop(self) -> list[dict[str, Any]]:
        """Ngung theo doi (tat cap, doi bucket_size): moi dot dang mo / dang cho ket thuc tai snapshot cuoi."""
        if self.last_ts is not None:
            self._break(self.last_ts)
        return self.take_changes()

    def resume(self, row: dict[str, Any]) -> None:
        """Collector khoi dong lai trong gap_tolerance: noi tiep dot ACTIVE da luu (had_gap = 1)."""
        j = int(row.get("bucket") if row.get("bucket") is not None else bucket_index(float(row["price"]), self.size))
        wall = _Wall(row["side"], j, float(row["price"]), int(row["first_seen"]), float(row["qty_last"] or 0),
                     float(row["median_ref"] or 1.0))
        wall.id, wall.stored, wall.had_gap = row["id"], True, True
        wall.last_seen = int(row["last_seen"])
        wall.qty_first, wall.qty_max = float(row["qty_first"] or 0), float(row["qty_max"] or 0)
        wall.qty_max_ts = int(row["qty_max_ts"] or row["first_seen"])
        n = max(1, round((wall.last_seen - wall.first_seen) / self.interval_ms) + 1)
        wall.qty_sum, wall.qty_n = float(row["qty_avg"] or 0) * n, n
        wall.ratio_max = float(row["ratio_max"] or 0)
        wall.traded, wall.touches = float(row["traded_at_level"] or 0), int(row["touches"] or 0)
        self.walls[(wall.side, j)] = wall
        self.last_ts = max(self.last_ts or 0, wall.last_seen)

    def active_counts(self) -> dict[str, int]:
        out = {"BID": 0, "ASK": 0}
        for wall in self.walls.values():
            if wall.stored:
                out[wall.side] += 1
        return out


def wall_score(ratio_max: float, persisted_min: float, ref_persist_min: float = 15.0) -> float:
    """Diem xep hang: ratio_max x log2(1 + persisted_min / ref). Tuong lon va ben len dau."""
    return float(ratio_max or 0) * math.log2(1 + max(0.0, persisted_min) / max(1e-9, ref_persist_min))


def _concurrent_max(members: list[dict[str, Any]], key: str, now: int) -> float:
    """Tong lon nhat cua `key` qua cac thanh phan cung ton tai tai mot thoi diem (theo thoi gian chong nhau)."""
    points = sorted({int(m["first_seen"]) for m in members})
    best = 0.0
    for t in points:
        total = sum(float(m.get(key) or 0) for m in members
                    if int(m["first_seen"]) <= t <= int(m.get("ended_at") or now))
        best = max(best, total)
    return best


def cluster_walls(walls: list[dict[str, Any]], *, cluster_buckets: int, now: int,
                  ref_persist_min: float = 15.0) -> list[dict[str, Any]]:
    """Gop dot tuong CUNG PHIA thanh vung khi gia cach nhau <= cluster_buckets x bucket_size va thoi gian chong nhau.
    cluster_buckets <= 0: moi dot la mot vung. Vung: price_low / price_high, price = trung binh co trong so qty_avg,
    qty_max / qty_avg / qty_last = tong cac thanh phan cung ton tai, first_seen som nhat, ended_at muon nhat (null neu
    con thanh phan ACTIVE), status cua thanh phan qty_max lon nhat, members = so dot goc."""
    out: list[dict[str, Any]] = []
    for side in ("BID", "ASK"):
        rows = sorted((w for w in walls if w["side"] == side), key=lambda w: (float(w["price"]), int(w["first_seen"])))
        parent = list(range(len(rows)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        if cluster_buckets > 0:
            for a in range(len(rows)):
                wa = rows[a]
                reach = cluster_buckets * float(wa["bucket_size"]) + EPS
                a0, a1 = int(wa["first_seen"]), int(wa.get("ended_at") or now)
                for b in range(a + 1, len(rows)):
                    wb = rows[b]
                    if float(wb["price"]) - float(wa["price"]) > reach:
                        break
                    if int(wb["first_seen"]) <= a1 and a0 <= int(wb.get("ended_at") or now):
                        parent[find(b)] = find(a)
        groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for i, row in enumerate(rows):
            groups[find(i)].append(row)
        for members in groups.values():
            top = max(members, key=lambda m: (float(m["qty_max"] or 0), -int(m["first_seen"])))
            weights = [float(m["qty_avg"] or 0) for m in members]
            total = sum(weights)
            price = (sum(float(m["price"]) * w for m, w in zip(members, weights)) / total if total > 0
                     else float(top["price"]))
            alive = any(m["status"] == "ACTIVE" for m in members)
            first = min(int(m["first_seen"]) for m in members)
            ended = None if alive else max(int(m.get("ended_at") or m["last_seen"]) for m in members)
            persisted = ((ended if ended is not None else now) - first) / 60_000
            ratio = max(float(m["ratio_max"] or 0) for m in members)
            out.append({
                "id": top["id"], "side": side, "price": price,
                "price_low": min(float(m["price"]) for m in members), "price_high": max(float(m["price"]) for m in members),
                "bucket_size": float(top["bucket_size"]), "first_seen": first, "last_seen": max(int(m["last_seen"]) for m in members),
                "ended_at": ended, "status": top["status"],
                "qty_max": _concurrent_max(members, "qty_max", now), "qty_avg": _concurrent_max(members, "qty_avg", now),
                "qty_last": sum(float(m["qty_last"] or 0) for m in members if m["status"] == "ACTIVE") if alive
                else float(top["qty_last"] or 0),
                "ratio_max": ratio, "persisted_min": round(persisted, 1),
                "traded_at_level": sum(float(m["traded_at_level"] or 0) for m in members),
                "touches": max(int(m["touches"] or 0) for m in members), "had_gap": any(m["had_gap"] for m in members),
                "members": len(members), "price_at_end": top.get("price_at_end"),
                "score": round(wall_score(ratio, persisted, ref_persist_min), 2)})
    return out


def rank_walls(zones: list[dict[str, Any]], *, mid: float | None, max_per_side: int = 0,
               max_distance_pct: float | None = None) -> list[dict[str, Any]]:
    """ACTIVE (trong max_distance_pct quanh gia hien tai) truoc, theo score giam dan, cung diem thi gan gia hon truoc;
    sau do cac trang thai con lai theo score. Moi phia lay max_per_side vung (0 = het)."""
    out: list[dict[str, Any]] = []
    for side in ("BID", "ASK"):
        rows = []
        for zone in zones:
            if zone["side"] != side:
                continue
            dist = round((zone["price"] - mid) / mid * 100, 3) if mid else None
            if (zone["status"] == "ACTIVE" and max_distance_pct is not None and dist is not None
                    and abs(dist) > max_distance_pct):
                continue
            rows.append({**zone, "distance_pct": dist})
        rows.sort(key=lambda z: (z["status"] != "ACTIVE", -z["score"], abs(z["distance_pct"] or 0)))
        out.extend(rows[:max_per_side] if max_per_side > 0 else rows)
    return out


def detect_absorption(fp_rows: Iterable[tuple[int, float, float, float]], snaps: list[dict[str, Any]], *,
                      bucket_size: float, min_qty: float, start: int, end: int, data_end: int,
                      window_ms: int = 60_000, step_ms: int = 5000, max_displacement: int = 2,
                      keep_ratio: float = 0.5, outcome_ms: int = 900_000) -> list[dict[str, Any]]:
    """Muc 9.2: cua so truot 60s. BULLISH_ABSORPTION: ban chu dong tai vung +-1 bucket >= min_qty, gia thap nhat
    khong xuong qua 2 bucket duoi vung, bid tai vung cuoi cua so >= 50% dau cua so (hoac duoc nap lai).
    BEARISH_ABSORPTION doi xung voi mua chu dong / ask / gia cao nhat."""
    built = _snap_matrix(snaps, bucket_size)
    if built is None:
        raise ValueError("chua co du lieu so lenh (heatmap) trong khoang nay")
    ts_s, _mid, base, B, A = built
    import bisect
    snap_ts = [int(x) for x in ts_s]
    cells: dict[int, list[tuple[int, float, float]]] = defaultdict(list)
    times: list[int] = []
    for t, pb, buy, sell in fp_rows:
        t = int(t)
        cells[t].append((bucket_index(pb, bucket_size), float(buy), float(sell)))
    times = sorted(cells)

    def book(at: int, M, j0: int, j1: int) -> float | None:
        i = bisect.bisect_right(snap_ts, at) - 1
        if i < 0:
            return None
        lo, hi = max(0, j0 - base), min(M.shape[1], j1 - base + 1)
        return float(M[i, lo:hi].sum()) if hi > lo else 0.0

    found: list[dict[str, Any]] = []
    for w0 in range(start - start % step_ms, end, step_ms):
        w1 = w0 + window_ms
        lo_i, hi_i = bisect.bisect_left(times, w0), bisect.bisect_left(times, w1)
        if lo_i == hi_i:
            continue
        sells: dict[int, float] = defaultdict(float)
        buys: dict[int, float] = defaultdict(float)
        lo_j, hi_j = None, None
        for t in times[lo_i:hi_i]:
            for j, buy, sell in cells[t]:
                sells[j] += sell
                buys[j] += buy
                lo_j = j if lo_j is None else min(lo_j, j)
                hi_j = j if hi_j is None else max(hi_j, j)
        for label, agg, M in (("BULLISH_ABSORPTION", sells, B), ("BEARISH_ABSORPTION", buys, A)):
            if not agg:
                continue
            zone = {j: agg.get(j - 1, 0.0) + agg.get(j, 0.0) + agg.get(j + 1, 0.0) for j in agg}
            j = max(zone, key=lambda k: (zone[k], -k))
            qty = zone[j]
            if qty < min_qty:
                continue
            if label == "BULLISH_ABSORPTION":
                displacement = max(0, (j - 1) - lo_j)
            else:
                displacement = max(0, hi_j - (j + 1))
            if displacement > max_displacement:
                continue
            before, after = book(w0, M, j - 1, j + 1), book(w1, M, j - 1, j + 1)
            if before is None or after is None or max(before, after) <= 0 or after < keep_ratio * before:
                continue
            found.append({"ts": w1, "j": j, "side_label": label, "aggressor_qty": qty,
                          "price_displacement_buckets": displacement, "wall_qty_before": before,
                          "wall_qty_after": after})
    # Cua so chong nhau tai cung vung (+-1 bucket) la mot su kien: giu cua so manh nhat
    events: list[dict[str, Any]] = []
    for ev in sorted(found, key=lambda e: (e["side_label"], e["ts"])):
        prev = events[-1] if events else None
        if (prev and prev["side_label"] == ev["side_label"] and abs(prev["j"] - ev["j"]) <= 1
                and ev["ts"] - prev["_last"] <= window_ms):
            prev["_last"] = ev["ts"]
            if ev["aggressor_qty"] > prev["aggressor_qty"]:
                ev["_last"] = ev["ts"]
                events[-1] = ev
            continue
        ev["_last"] = ev["ts"]
        events.append(ev)
    out = []
    for ev in sorted(events, key=lambda e: e["ts"]):
        price = round(ev["j"] * bucket_size, 10)
        outcome = None
        if ev["ts"] + outcome_ms <= data_end:
            after = [j for t in times[bisect.bisect_right(times, ev["ts"]): bisect.bisect_right(times, ev["ts"] + outcome_ms)]
                     for j, _b, _s in cells[t]]
            if after:
                high = (max(after) + 1) * bucket_size
                low = min(after) * bucket_size
                center = price + bucket_size / 2
                up, down = high - center, center - low
                fav, adv = (up, down) if ev["side_label"] == "BULLISH_ABSORPTION" else (down, up)
                outcome = {"max_favorable": round(max(0.0, fav), 10), "max_adverse": round(max(0.0, adv), 10)}
        out.append({"ts": ev["ts"], "price": price, "side_label": ev["side_label"],
                    "aggressor_qty": round(ev["aggressor_qty"], 6),
                    "price_displacement_buckets": ev["price_displacement_buckets"],
                    "wall_qty_before": round(ev["wall_qty_before"], 6), "wall_qty_after": round(ev["wall_qty_after"], 6),
                    "outcome_15m": outcome})
    return out


def imbalance(snap: dict[str, Any], pct: float) -> dict[str, float] | None:
    """(bid - ask) / (bid + ask) trong +-pct quanh mid cua mot snapshot da gom bucket."""
    mid, size, base = snap["mid"], snap["bucket_size"], snap["base_price"]
    low, high = mid * (1 - pct), mid * (1 + pct)
    bid = ask = 0.0
    for i, (b, a) in enumerate(zip(snap["bids"], snap["asks"])):
        price = base + i * size
        if price + size > low and price <= high:
            bid += b
            ask += a
    if bid + ask <= 0:
        return None
    return {"bid_qty": round(bid, 6), "ask_qty": round(ask, 6), "imbalance": round((bid - ask) / (bid + ask), 4)}


def iter_chunks(items: list[Any], size: int) -> Iterator[list[Any]]:
    for i in range(0, len(items), size):
        yield items[i: i + size]
