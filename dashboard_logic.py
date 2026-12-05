# TM - #DASHBOARD - Setup dashboard
"""Logic thuan cua setup dashboard: kiem tra kich ban, thong ke volume, muc HTF,
auto_outcome, thong ke review. Khong dong vao DB hay mang de test duoc doc lap.
"""
from __future__ import annotations

import math
from typing import Any, Callable
from urllib.parse import unquote

import entry_logic

SCENARIO_KINDS = ("main", "alt")
SCENARIO_STATUSES = ("active", "played_out", "failed", "cancelled")
OUTCOMES = ("tp_hit", "sl_hit", "be", "manual_exit", "not_triggered", "missed", "invalidated",
            # TM - #TREND-ZONE - da khop gia dinh nhung 72h chua cham SL/TP
            "open_timeout")
# Ket qua cua lenh da dong. Cac ket qua con lai la khong co lenh, khong tinh win rate.
CLOSED_OUTCOMES = ("tp_hit", "sl_hit", "be", "manual_exit")
GROUP_BY = ("trigger_type", "direction", "symbol",
            # TM - #WYCKOFF-TR - Wyckoff phases and events on locked TR
            "phase", "event_ref_type", "expects", "schematic",
            # TM - #TR-BRANCH - Nhanh kich ban TR
            "branch", "entry_event",
            # TM - #TREND-ZONE - cong HTF, setup nguoc HTF, chia tang
            "htf_bias", "counter_htf", "ladder", "tier")
# TM - #TREND-ZONE - Tang khi cach cham auto_outcome doi: review luu voi version cu duoc tinh lai
REVIEW_VERSION = 2
REVIEW_HORIZON_MS = 72 * 3_600_000
# Setup khong tinh vao touch_rate (huy tay / thay ke hoach, loai vi nguoc nhanh TR)
TOUCH_EXCLUDED = ("CANCELLED", "PRUNED")
# Nhom khong co gia tri (setup luu truoc khi co TR, hoac khong khai) gom vao day
NO_GROUP = "chua_co"
MARKER_EVENTS = ("IN_ZONE", "TRIGGERED", "MISSED", "INVALIDATED", "EXPIRED")
VOL_PERIOD = 20
MAX_BARS = 500
MAX_OFFSET_BARS = 1000
START_PRICE_TOLERANCE = 0.02
PLAN_KEYS = ("bias", "setups", "scenarios", "tr")


def _positive(value: Any, name: str) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} phai la so, nhan duoc {value!r}") from None
    if not math.isfinite(out) or out <= 0:
        raise ValueError(f"{name} phai > 0")
    return out


def _point_time(raw: Any, parse_time: Callable[[Any], int | None],
                anchor: Callable[[str], tuple[int, int]]) -> tuple[int, dict[str, Any] | None]:
    """Tra ve (epoch ms, offset goc). Offset {bars, tf} tinh tu nen da dong cuoi luc luu."""
    if isinstance(raw, dict):
        tf = str(raw.get("tf") or "").strip().lower()
        try:
            bars = int(raw.get("bars"))
        except (TypeError, ValueError):
            raise ValueError(f"offset can {{bars, tf}}, nhan duoc {raw!r}") from None
        if abs(bars) > MAX_OFFSET_BARS:
            raise ValueError(f"offset toi da {MAX_OFFSET_BARS} nen, nhan duoc {bars}")
        last_open, span = anchor(tf)
        return last_open + bars * span, {"bars": bars, "tf": tf}
    try:
        moment = parse_time(raw)
    except ValueError:
        moment = None
    if moment is None:
        raise ValueError(f"thoi gian cua diem khong hop le: {raw!r}")
    return int(moment), None


def clean_points(raw: Any, parse_time: Callable[[Any], int | None],
                 anchor: Callable[[str], tuple[int, int]]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) < 2:
        raise ValueError("kich ban can it nhat 2 diem")
    points: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("moi diem phai la object {t, price, note?}")
        moment, offset = _point_time(item.get("t"), parse_time, anchor)
        point: dict[str, Any] = {"t": moment, "price": _positive(item.get("price"), "price")}
        if offset:
            point["offset"] = offset
        if str(item.get("note") or "").strip():
            point["note"] = str(item["note"]).strip()
        if points and moment <= points[-1]["t"]:
            raise ValueError("cac diem phai theo thoi gian tang dan")
        points.append(point)
    return points


def validate_scenario(raw: Any, *, parse_time: Callable[[Any], int | None],
                      anchor: Callable[[str], tuple[int, int]],
                      setup_exists: Callable[[str], bool]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("moi kich ban phai la object")
    kind = str(raw.get("kind") or "main").strip().lower()
    if kind not in SCENARIO_KINDS:
        raise ValueError(f"kind phai la mot trong {list(SCENARIO_KINDS)}")
    label = str(raw.get("label") or "").strip()
    if not label:
        raise ValueError("thieu label")
    codes = raw.get("setup_codes") or []
    if not isinstance(codes, list):
        raise ValueError("setup_codes phai la list")
    codes = [str(c).strip().upper() for c in codes if str(c).strip()]
    missing = [c for c in codes if not setup_exists(c)]
    if missing:
        raise ValueError(f"setup_codes khong ton tai: {missing}")
    return {"kind": kind, "label": label, "setup_codes": codes,
            "points": clean_points(raw.get("points"), parse_time, anchor),
            "condition": str(raw.get("condition") or "").strip() or None}


def start_warning(label: str, points: list[dict[str, Any]], last_close: float | None) -> str | None:
    """Diem dau xa gia dong cuoi: chi canh bao, khong tu choi."""
    if not last_close:
        return None
    gap = abs(float(points[0]["price"]) - last_close) / last_close
    if gap <= START_PRICE_TOLERANCE:
        return None
    return (f"{label}: diem dau {points[0]['price']:.10g} cach gia dong cuoi {last_close:.10g} "
            f"{gap * 100:.2f}% (> {START_PRICE_TOLERANCE * 100:g}%)")


def volume_stats(closed: list[dict[str, Any]], count: int, mult: float, *,
                 period: int = VOL_PERIOD) -> tuple[list[float | None], list[int]]:
    """SMA volume cua `period` nen TRUOC moi nen (cung cach tinh voi check_trigger) cho `count`
    nen cuoi, kem danh sach open_time cua nen co vol >= mult x SMA. Chi xet nen da dong.
    """
    averages: list[float | None] = []
    spikes: list[int] = []
    for index in range(max(0, len(closed) - count), len(closed)):
        window = closed[max(0, index - period):index]
        if len(window) < period:
            averages.append(None)
            continue
        average = sum(float(b["volume"]) for b in window) / period
        averages.append(round(average, 4))
        if average > 0 and float(closed[index]["volume"]) >= float(mult) * average:
            spikes.append(int(closed[index]["open_time"]))
    return averages, spikes


def forming_from_lower(bars: list[dict[str, Any]], open_time: int) -> dict[str, Any] | None:
    """Ghep nen dang chay tu nen M5 da dong, dung khi kho nen khong luu nen chua dong."""
    rows = [b for b in bars if int(b["open_time"]) >= open_time]
    if not rows:
        return None
    return {"open_time": open_time, "open": float(rows[0]["open"]),
            "high": max(float(b["high"]) for b in rows), "low": min(float(b["low"]) for b in rows),
            "close": float(rows[-1]["close"]), "volume": sum(float(b["volume"]) for b in rows)}


def htf_levels(swings: dict[str, dict[str, list[dict[str, Any]]]], price: float | None,
               per_side: int = 2) -> list[dict[str, Any]]:
    """Swing W/D gan gia nhat, moi khung `per_side` muc phia tren va phia duoi gia."""
    if price is None:
        return []
    out: list[dict[str, Any]] = []
    for tf, block in swings.items():
        rows = [{"tf": tf, "kind": kind, "price": float(row["price"]), "time": row.get("time")}
                for kind, key in (("high", "swing_highs"), ("low", "swing_lows"))
                for row in block.get(key) or []]
        above = sorted({r["price"]: r for r in rows if r["price"] >= price}.values(),
                       key=lambda r: r["price"])[:per_side]
        below = sorted({r["price"]: r for r in rows if r["price"] < price}.values(),
                       key=lambda r: -r["price"])[:per_side]
        out.extend(above + below)
    return out


def origin_plan(snapshots: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Ke hoach goc: moi phan (bias, setups, scenarios, TR) lay ban DAU TIEN co noi dung.

    Quy trinh chuan la save_bias -> save_setups -> save_scenarios nen revision 1 thuong chi co
    bias. Ghep lai moi la ke hoach luc sang, ma revise ve sau khong lam doi duoc.
    """
    plan: dict[str, Any] = {}
    used: list[int] = []
    for snap in sorted(snapshots, key=lambda s: s["revision"]):
        payload = snap.get("payload") or {}
        taken = False
        for key in PLAN_KEYS:
            if key not in plan and payload.get(key):
                plan[key] = payload[key]
                taken = True
        if taken:
            used.append(int(snap["revision"]))
    if not used:
        return None
    return {**{k: plan.get(k) for k in PLAN_KEYS}, "revisions_used": used}


def trigger_window(setup: dict[str, Any], events: list[dict[str, Any]]
                   ) -> tuple[int, int | None] | None:
    """Khoang nen xet TP/SL: (nen chi tinh SAU moc nay theo close_time, moc cuoi hoac None).

    Lay TRIGGERED dau tien da qua confirm; TRIGGERED ma confirm hong thi bo qua.
    Lenh khop tu log_trade ma chua trigger thi tinh tu luc khop. None = chua co gi de xet.
    """
    start = None
    for event in events:
        name = event["event"]
        if name == "TRIGGERED":
            start = event.get("candle_open_time")
        elif name == "TRIGGER_FAILED":
            start = None
        elif name == "CONFIRMED" and start is not None:
            break
    final = next((e for e in reversed(events) if e.get("to_status") in entry_logic.TERMINAL), None)
    if setup["status"] == "FILLED":
        if start is None:
            start = int(final["at"]) if final else None
            return None if start is None else (start, None)
        return int(start), None
    if start is None:
        return None
    return int(start), int(final["at"]) if final else None


def auto_outcome(setup: dict[str, Any], events: list[dict[str, Any]],
                 bars: list[dict[str, Any]]) -> str | None:
    """Ket qua he thong tinh tu nen M5 khi setup da ket thuc. None = chua ket luan duoc.
    TM - #TREND-ZONE: xem auto_review."""
    return auto_review(setup, events, bars)[0]


# TM - #TREND-ZONE - Cham diem dung (sua sai lech audit 01/11-05/12)
def _touches(bar: dict[str, Any], price: float, long: bool, *, against: bool) -> bool:
    """against=True: gia di nguoc lenh toi price (long: low <= price); False: di thuan (long: high >= price)."""
    high, low = float(bar["high"]), float(bar["low"])
    if against:
        return low <= price if long else high >= price
    return high >= price if long else low <= price


def assumed_fill(setup: dict[str, Any], events: list[dict[str, Any]], bars: list[dict[str, Any]],
                 after: int, until: int | None) -> dict[str, Any] | None:
    """Khop gia dinh sau trigger, truoc moc ket thuc: ENTRY_VALID (khop o gia dong nen do, xet SL/TP tu nen sau)
    hoac nen sau nen trigger cham entry (khop trong nen do, xet SL/TP tu chinh nen do - bao thu).
    Nen trigger dong vuot max_chase ma gia khong quay lai entry -> None (missed)."""
    long = setup["direction"] == "long"
    entry = float(setup["entry"])
    valid = next((e for e in events if e["event"] == "ENTRY_VALID" and e.get("candle_open_time") is not None
                  and int(e["candle_open_time"]) >= after), None)
    touch = None
    for bar in bars:
        opened = int(bar["open_time"])
        if opened <= after:
            continue
        if until is not None and int(bar["close_time"]) > until:
            break
        if valid is not None and opened > int(valid["candle_open_time"]):
            break
        if _touches(bar, entry, long, against=True):
            touch = bar
            break
    if touch is not None:
        return {"t": int(touch["open_time"]), "price": entry, "source": "touch", "inclusive": True}
    if valid is not None:
        return {"t": int(valid["candle_open_time"]), "price": float(valid.get("price") or entry),
                "source": "entry_valid", "inclusive": False}
    return None


def simulate_exit(setup: dict[str, Any], bars: list[dict[str, Any]], start: int, inclusive: bool,
                  horizon_ms: int) -> str | None:
    """Tu moc khop chay tren nen M5 toi khi cham stop / target, toi da horizon_ms. Cung nen cham ca hai ->
    sl_hit (bao thu). Het horizon chua cham -> open_timeout; nen chua phu toi horizon -> None (tinh lai sau)."""
    long = setup["direction"] == "long"
    stop, target = float(setup["stop"]), float(setup["target"])
    end = start + horizon_ms
    for bar in bars:
        opened = int(bar["open_time"])
        if opened < start or (opened == start and not inclusive):
            continue
        if opened >= end:
            return "open_timeout"
        if _touches(bar, stop, long, against=True):
            return "sl_hit"
        if _touches(bar, target, long, against=False):
            return "tp_hit"
    if bars and int(bars[-1]["close_time"]) >= end - 1:
        return "open_timeout"
    return None


def target_within(setup: dict[str, Any], after: int, bars: list[dict[str, Any]], horizon_ms: int) -> bool | None:
    """Gia cham target trong horizon_ms sau nen trigger (ke ca sau khi da cham SL). None = nen chua du."""
    long = setup["direction"] == "long"
    target = float(setup["target"])
    end = after + horizon_ms
    for bar in bars:
        opened = int(bar["open_time"])
        if opened <= after:
            continue
        if opened >= end:
            return False
        if _touches(bar, target, long, against=False):
            return True
    if bars and int(bars[-1]["close_time"]) >= end - 1:
        return False
    return None


def auto_review(setup: dict[str, Any], events: list[dict[str, Any]], bars: list[dict[str, Any]],
                horizon_ms: int = REVIEW_HORIZON_MS) -> tuple[str | None, dict[str, Any]]:
    """(auto_outcome, meta) cua setup da ket thuc. None = chua ket luan duoc (tinh lai lan sau).

    - Chua trigger: invalidated (INVALIDATED) / not_triggered.
    - Trigger nhung chua tung co gia khop entry truoc khi ket thuc -> missed, KHONG tinh tp_hit du gia cham target.
    - Da khop (FILLED that, hoac khop gia dinh) -> chay tiep tren nen M5 toi khi cham stop / target, ke ca
      sau khi INVALIDATED / EXPIRED, toi da horizon_ms: sl_hit / tp_hit / open_timeout.
    meta: triggered, trigger_t, fill {t, price, source}, target_72h (gia cham target trong horizon sau trigger).
    """
    status = setup["status"]
    if status not in entry_logic.TERMINAL:
        return None, {}
    window = trigger_window(setup, events)
    if window is None:
        return ("invalidated" if status == "INVALIDATED" else "not_triggered"), {"triggered": False}
    after, until = window
    rows = sorted(bars, key=lambda b: int(b["open_time"]))
    meta: dict[str, Any] = {"triggered": True, "trigger_t": int(after),
                            "target_72h": target_within(setup, after, rows, horizon_ms)}
    if status == "FILLED":
        fill = {"t": int(after), "price": None, "source": "filled", "inclusive": False}
    else:
        fill = assumed_fill(setup, events, rows, after, until)
    if fill is None:
        return "missed", meta
    meta["fill"] = {k: fill[k] for k in ("t", "price", "source")}
    return simulate_exit(setup, rows, fill["t"], fill["inclusive"], horizon_ms), meta


def scenario_status_for(outcome: str | None) -> str | None:
    """Ket qua review keo theo trang thai kich ban gan voi setup. Con lai giu nguyen."""
    return {"tp_hit": "played_out", "sl_hit": "failed", "invalidated": "failed"}.get(outcome or "")


def _stat_row(key: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    triggered = sum(1 for r in rows if r.get("triggered"))
    closed = [r for r in rows if r.get("outcome") in CLOSED_OUTCOMES]
    # Thoat tay hoac hoa von ma R duong van la thang; tp_hit thi luon la thang
    wins = sum(1 for r in closed if r["outcome"] == "tp_hit"
               or (r["outcome"] in ("be", "manual_exit") and float(r.get("r_multiple") or 0) > 0))
    rs = [float(r["r_multiple"]) for r in rows if r.get("r_multiple") is not None]
    outcomes: dict[str, int] = {}
    for row in rows:
        name = row.get("outcome") or "chua_co"
        outcomes[name] = outcomes.get(name, 0) + 1
    # TM - #TREND-ZONE - touch_rate (bo CANCELLED, PRUNED), avg_dist_atr_h4, direction_accuracy
    touch_base = [r for r in rows if r.get("status") not in TOUCH_EXCLUDED]
    touched = sum(1 for r in touch_base if r.get("touched"))
    dists = [float(r["dist_atr_h4"]) for r in rows if r.get("dist_atr_h4") is not None]
    judged = [r for r in rows if r.get("triggered") and r.get("target_72h") is not None]
    hit = sum(1 for r in judged if r["target_72h"])
    return {
        "key": key, "setups": len(rows), "triggered": triggered,
        "trigger_rate": round(triggered / len(rows) * 100, 1) if rows else None,
        "closed": len(closed), "wins": wins,
        "win_rate": round(wins / len(closed) * 100, 1) if closed else None,
        "avg_r": round(sum(rs) / len(rs), 2) if rs else None, "r_count": len(rs),
        "outcomes": outcomes,
        "touched": touched, "touch_base": len(touch_base),
        "touch_rate": round(touched / len(touch_base) * 100, 1) if touch_base else None,
        "avg_dist_atr_h4": round(sum(dists) / len(dists), 2) if dists else None, "dist_count": len(dists),
        "direction_hits": hit, "direction_base": len(judged),
        "direction_accuracy": round(hit / len(judged) * 100, 1) if judged else None,
    }


def group_keys(group_by: str) -> list[str]:
    """Mot khoa, hoac nhieu khoa cach dau phay de nhom cheo (vd 'direction,event_ref_type,phase')."""
    keys = [k.strip() for k in str(group_by or "").split(",") if k.strip()]
    bad = [k for k in keys if k not in GROUP_BY]
    if not keys or bad or len(set(keys)) != len(keys):
        raise ValueError(f"group_by phai la mot hoac nhieu khoa (cach dau phay) trong {list(GROUP_BY)}")
    return keys


def review_stats(rows: list[dict[str, Any]], group_by: str) -> dict[str, Any]:
    keys = group_keys(group_by)
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        # TM - #WYCKOFF-TR - Wyckoff phases and events on locked TR: nhom cheo noi bang " / "
        key = " / ".join(NO_GROUP if row.get(k) in (None, "") else str(row[k]) for k in keys)
        groups.setdefault(key, []).append(row)
    # TM - #TREND-ZONE - Luon kem nhom theo counter_htf (true/false) de so setup nguoc HTF voi cung chieu
    counter: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        counter.setdefault(NO_GROUP if row.get("counter_htf") in (None, "") else str(row["counter_htf"]),
                           []).append(row)
    return {"total": _stat_row("total", rows),
            "groups": [_stat_row(key, groups[key]) for key in sorted(groups)],
            "counter_htf": [_stat_row(key, counter[key]) for key in sorted(counter)]}


def link_positions(groups: list[dict[str, Any]], setups: list[dict[str, Any]],
                   events: dict[str, list[dict[str, Any]]],
                   explicit: dict[str, list[str]]) -> dict[str, str]:
    """Gan vi the tren san voi setup: {position_id: code}.

    Uu tien lenh da luu trong review (exchange_fill_ids), roi den event FILLED: vi the watcher
    da khop (so moc mo vi the) hoac log_trade (vi the mo gan luc ghi nhat ky nhat, trong 1 gio).
    Khong khop duoc thi de trong: trang review danh dau la lenh khong gan setup.
    """
    links: dict[str, str] = {}
    by_code = {s["code"]: s for s in setups}
    for code, ids in explicit.items():
        for group in groups:
            if set(ids) & set(group.get("order_ids") or []):
                links[group["position_id"]] = code
    for setup in setups:
        if setup["status"] != "FILLED" or setup["code"] in links.values():
            continue
        event = next((e for e in reversed(events.get(setup["id"]) or []) if e["event"] == "FILLED"), None)
        if event is None:
            continue
        position = (event.get("details") or {}).get("position") or {}
        target = int(position.get("opened_ms") or event["at"])
        tolerance = 120_000 if position.get("opened_ms") else 3_600_000
        best = None
        for group in groups:
            if group["position_id"] in links or group.get("side") != by_code[setup["code"]]["direction"]:
                continue
            opened = group.get("opened_ms")
            if opened is None or abs(int(opened) - target) > tolerance:
                continue
            if best is None or abs(int(opened) - target) < abs(int(best["opened_ms"]) - target):
                best = group
        if best is not None:
            links[best["position_id"]] = setup["code"]
    return links


def safe_next(value: Any, base: str) -> str:
    """Chi nhan duong dan tuong doi nam trong base. Sai thi ve trang chinh (chong open redirect)."""
    text = str(value or "")
    if not text.startswith(base):
        return base
    rest = text[len(base):]
    if rest and rest[0] not in "/?#":
        return base
    path = unquote(rest.split("?", 1)[0].split("#", 1)[0])
    if "\\" in text or ".." in path or "//" in path or any(ord(c) < 32 for c in unquote(text)):
        return base
    if path.rstrip("/") in ("/login", "/logout"):
        return base
    return text
