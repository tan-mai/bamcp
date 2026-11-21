# TM - #BAMCP-PERF - Giam token va thoi gian cho quy trinh phan tich hang ngay
"""Logic thuan cho ticket #BAMCP-PERF: khong doc DB, khong goi mang, khong import server.

- R1: lam tron so thuc theo ten khoa + JSON gon.
- R2: chon phan tra ve cua get_chart_data, cot vr thay mang vol_avg.
- R3: rut gon ghi chu (notes = full | short | none).
- R4: cat nen theo moc thoi gian.
- R5: ban gon cho get_rules / get_today_status / tuong thanh khoan / sq9 / time windows.
- R7: gioi han do dai note khi ghi.
- R8: tong hop so do tool_metrics.

Moi ham tra ve doi tuong MOI, khong sua dau vao: du lieu chart nam trong cache dung chung voi dashboard.
"""
from __future__ import annotations

import json
import math
from typing import Any, Callable, Iterable

# ---------------------------------------------------------------- R1: JSON gon + lam tron

RATIO_DIGITS = 2
VOLUME_DIGITS = 3
VOL_AVG_DIGITS = 1
MIN_SIGNIFICANT = 2          # so nho (vd buffer_pct 0.005) giu toi thieu 2 chu so co nghia, khong thanh 0.0

_RATIO_EXACT = frozenset({"imbalance", "score", "vr"})
_RATIO_SUFFIX = ("_ratio", "_pct")
_RATIO_PREFIX = ("dist_",)
_VOLUME_EXACT = frozenset({"volume", "vol", "v", "qty", "buy", "sell", "delta", "cvd", "cvd_end"})
_VOLUME_SUFFIX = ("_volume", "_vol", "_qty")
_VOLUME_PREFIX = ("qty_", "volume_")


def digits_for(key: str) -> int | None:
    """So chu so thap phan cua mot khoa; None = giu nguyen (gia giu dung tick, thoi gian, dem...)."""
    name = str(key).lower()
    if name == "vol_avg":
        return VOL_AVG_DIGITS
    if name in _RATIO_EXACT or name.endswith(_RATIO_SUFFIX) or name.startswith(_RATIO_PREFIX):
        return RATIO_DIGITS
    if name in _VOLUME_EXACT or name.endswith(_VOLUME_SUFFIX) or name.startswith(_VOLUME_PREFIX):
        return VOLUME_DIGITS
    return None


def round_number(value: float, digits: int) -> float:
    """round(value, digits), nhung khong lam mat het chu so co nghia cua so nho."""
    if not math.isfinite(value) or value == 0:
        return value
    magnitude = math.floor(math.log10(abs(value)))
    return round(value, max(digits, MIN_SIGNIFICANT - 1 - magnitude))


def _round_value(value: Any, digits: int | None) -> Any:
    if digits is None:
        return round_payload(value)
    if isinstance(value, float):
        return round_number(value, digits)
    if isinstance(value, list):
        return [_round_value(item, digits) if isinstance(item, (float, list)) else round_payload(item)
                for item in value]
    return round_payload(value)


def _round_rows(columns: list[Any], rows: Any) -> Any:
    """Mang nen [[t, o, h, l, c, v, ...]]: lam tron theo ten cot (v = volume, vr = ti le)."""
    if not isinstance(rows, list):
        return round_payload(rows)
    rules = [digits_for(str(c)) if c not in ("o", "h", "l", "c", "t") else None for c in columns]
    out = []
    for row in rows:
        if not isinstance(row, list):
            out.append(round_payload(row))
            continue
        out.append([round_number(cell, rules[i]) if i < len(rules) and rules[i] is not None
                    and isinstance(cell, float) else cell for i, cell in enumerate(row)])
    return out


def round_payload(obj: Any) -> Any:
    """Lam tron so thuc luc xuat: ti le 2 chu so, volume/qty 3, vol_avg 1, gia giu nguyen."""
    if isinstance(obj, dict):
        columns = obj.get("candle_columns")
        out = {}
        for key, value in obj.items():
            if key == "candles" and isinstance(columns, list):
                out[key] = _round_rows(columns, value)
            else:
                out[key] = _round_value(value, digits_for(key))
        return out
    if isinstance(obj, list):
        return [round_payload(item) for item in obj]
    return obj


def dumps(obj: Any, compact: bool = True) -> str:
    if compact:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)


def reformat_text(text: str, *, compact: bool, round_floats: bool) -> str:
    """Text content cua mot response tool: la JSON thi lam tron + viet lai gon; khong phai JSON thi giu."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return text
    if round_floats:
        data = round_payload(data)
    return dumps(data, compact)


# ---------------------------------------------------------------- R2: chon phan tra ve cua chart

CHART_ALWAYS = ("symbol", "timeframe", "date", "dashboard_url", "freshness",
                # chi co khi goi kem from_time / notes khac full
                "range", "notes_truncated")
CHART_PARTS: dict[str, tuple[str, ...]] = {
    "candles": ("time_zone", "day_start_ms", "candle_columns", "candles", "vol_avg", "vol_spike",
                "vol_spike_mult", "last_m5"),
    "plan": ("bias", "setups", "scenarios", "plan"),
    "tr": ("tr",),
    "markers": ("markers",),
    "htf_levels": ("htf_levels",),
    "positions": ("positions",),
    "prob_history": ("prob_history",),
    "freshness": ("freshness",),
}
VOL_MODES = ("array", "ratio", "none")
NOTE_MODES = ("full", "short", "none")


def parse_parts(text: Any, allowed: Iterable[str], name: str) -> set[str] | None:
    """'all' / bo trong = None (lay het). Khac thi tap con, sai ten la bao loi kem danh sach hop le."""
    allowed = list(allowed)
    raw = str(text if text is not None else "").strip().lower()
    if raw in ("", "all"):
        return None
    parts = {p.strip() for p in raw.split(",") if p.strip()}
    unknown = sorted(parts - set(allowed))
    if unknown:
        raise ValueError(f"{name} khong hop le: {unknown}. Cho phep: all hoac {allowed}")
    return parts


def choice(value: Any, allowed: tuple[str, ...], name: str) -> str:
    text = str(value or "").strip().lower()
    if text not in allowed:
        raise ValueError(f"{name} phai la mot trong {list(allowed)}, nhan duoc {value!r}")
    return text


def select_parts(data: dict[str, Any], parts: set[str] | None) -> dict[str, Any]:
    if parts is None:
        return dict(data)
    keep = set(CHART_ALWAYS)
    for part in parts:
        keep.update(CHART_PARTS[part])
    return {k: v for k, v in data.items() if k in keep}


def vol_ratio(volume: Any, average: Any) -> float | None:
    try:
        return round(float(volume) / float(average), 2) if average else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def apply_vol(data: dict[str, Any], mode: str) -> dict[str, Any]:
    """array = nhu cu. ratio = bo vol_avg, them cot vr (vol / SMA20 20 nen truoc). none = bo vol_avg,
    vol_spike. Khac array thi is_closed la 1/0."""
    if mode == "array" or "candles" not in data:
        return data
    out = dict(data)
    columns = list(data.get("candle_columns") or [])
    closed_at = columns.index("is_closed") if "is_closed" in columns else None
    averages = data.get("vol_avg") or []
    rows = []
    for index, row in enumerate(data["candles"]):
        row = list(row)
        if closed_at is not None and closed_at < len(row):
            row[closed_at] = 1 if row[closed_at] else 0
        if mode == "ratio":
            average = averages[index] if index < len(averages) else None
            row.append(vol_ratio(row[5] if len(row) > 5 else None, average))
        rows.append(row)
    out["candles"] = rows
    out.pop("vol_avg", None)
    if mode == "ratio":
        out["candle_columns"] = columns + ["vr"]
    else:
        out["candle_columns"] = columns
        out.pop("vol_spike", None)
        out.pop("vol_spike_mult", None)
    return out


# ---------------------------------------------------------------- R4: cat nen theo moc thoi gian

def bars_needed(from_ms: int, end_ms: int, span_ms: int) -> int:
    """So nen tu nen chua moc from_ms toi nen chua end_ms."""
    if span_ms <= 0:
        return 1
    return max(1, (max(0, int(end_ms) - int(from_ms)) // span_ms) + 1)


def slice_from(data: dict[str, Any], from_ms: int, span_ms: int, truncated: bool) -> dict[str, Any]:
    """Giu nen chua hoac sau moc from_ms (nen dem phia truoc chi de tinh SMA20, khong tra)."""
    out = dict(data)
    rows = data.get("candles") or []
    keep = [i for i, row in enumerate(rows) if int(row[0]) + span_ms > int(from_ms)]
    out["candles"] = [rows[i] for i in keep]
    if isinstance(data.get("vol_avg"), list):
        averages = data["vol_avg"]
        out["vol_avg"] = [averages[i] for i in keep if i < len(averages)]
    first = out["candles"][0][0] if out["candles"] else None
    if isinstance(data.get("vol_spike"), list):
        out["vol_spike"] = [t for t in data["vol_spike"] if first is not None and t >= first]
    out["range"] = {"from_t": first, "to_t": out["candles"][-1][0] if out["candles"] else None,
                    "count": len(out["candles"]), "truncated": bool(truncated)}
    return out


# ---------------------------------------------------------------- R3: ghi chu rut gon

class NoteCutter:
    """Cat / bo ghi chu theo notes = full | short | none, dem so chuoi bi cat."""

    def __init__(self, mode: str, short_chars: int, recent_after_ms: int,
                 parse_ts: Callable[[Any], int | None] | None = None) -> None:
        self.mode = mode
        self.short_chars = max(1, int(short_chars))
        self.recent_after_ms = int(recent_after_ms)
        self.parse_ts = parse_ts
        self.count = 0

    def stamp(self, obj: dict[str, Any], *keys: str) -> int | None:
        for key in keys:
            value = obj.get(key)
            if value in (None, ""):
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return int(value)
            if self.parse_ts is not None:
                try:
                    parsed = self.parse_ts(value)
                except (TypeError, ValueError):
                    parsed = None
                if parsed is not None:
                    return int(parsed)
        return None

    def recent(self, at: int | None) -> bool:
        return at is not None and at >= self.recent_after_ms

    def cut(self, obj: dict[str, Any], key: str, at: int | None) -> dict[str, Any]:
        """Ban sao cua obj voi obj[key] da cat (short) hoac bo (none)."""
        value = obj.get(key)
        if self.mode == "full" or key not in obj:
            return obj
        if self.mode == "none":
            out = {k: v for k, v in obj.items() if k != key}
            if isinstance(value, str) and value:
                self.count += 1
            return out
        if not isinstance(value, str) or len(value) <= self.short_chars or self.recent(at):
            return obj
        self.count += 1
        return {**obj, key: value[:self.short_chars] + "…"}

    def tr(self, tr: Any) -> Any:
        """tr.note, tr.events[].note, tr.phases[].note, tr.prob_evidence[].note. Phase / evidence khong co
        updated_at rieng thi theo updated_at cua TR."""
        if self.mode == "full" or not isinstance(tr, dict):
            return tr
        tr_at = self.stamp(tr, "updated_at", "created_at")
        out = self.cut(tr, "note", tr_at)
        if isinstance(tr.get("events"), list):
            out = {**out, "events": [self.cut(e, "note", self.stamp(e, "updated_at", "created_at") or tr_at)
                                     if isinstance(e, dict) else e for e in tr["events"]]}
        for key in ("phases", "prob_evidence"):
            if isinstance(tr.get(key), list):
                out = {**out, key: [self.cut(item, "note", self.stamp(item, "updated_at") or tr_at)
                                    if isinstance(item, dict) else item for item in tr[key]]}
        return out

    def setups(self, setups: Any) -> Any:
        """Note cua setup khong doi sau khi tao: moc la luc tao (created_ms / created_at)."""
        if self.mode == "full" or not isinstance(setups, list):
            return setups
        return [self.cut(s, "note", self.stamp(s, "created_ms", "created_at")) if isinstance(s, dict) else s
                for s in setups]

    def scenarios(self, scenarios: Any) -> Any:
        if self.mode == "full" or not isinstance(scenarios, list):
            return scenarios
        out = []
        for item in scenarios:
            if not isinstance(item, dict):
                out.append(item)
                continue
            at = self.stamp(item, "updated_at", "created_at")
            row = self.cut(item, "condition", at)
            if isinstance(item.get("points"), list):
                row = {**row, "points": [self.cut(p, "note", at) if isinstance(p, dict) else p
                                         for p in item["points"]]}
            out.append(row)
        return out

    def payload(self, data: dict[str, Any]) -> dict[str, Any]:
        """Ap cho moi khoi tr / setups / scenarios co trong data (data o goc response)."""
        if self.mode == "full":
            return data
        out = dict(data)
        if "tr" in out:
            out["tr"] = self.tr(out["tr"])
        if "setups" in out:
            out["setups"] = self.setups(out["setups"])
        if "scenarios" in out:
            out["scenarios"] = self.scenarios(out["scenarios"])
        return out


# ---------------------------------------------------------------- R5: ban gon cho tool phu

def rules_compact(full: dict[str, Any]) -> dict[str, Any]:
    return {"symbol": full.get("symbol"), "rules": full.get("rules"), "min_rr": full.get("min_rr"),
            "orb_resolved": {"values": (full.get("orb_resolved") or {}).get("values")}}


def today_compact(full: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in full.items() if k not in ("rules", "rules_scope")}
    if isinstance(out.get("orb_status"), dict):
        out["orb_status"] = {k: v for k, v in out["orb_status"].items() if k not in ("rules", "sources")}
    if isinstance(out.get("exchange"), dict):
        out["exchange"] = {k: v for k, v in out["exchange"].items() if k not in ("orders", "fills")}
    notify = out.get("notifications")
    if isinstance(notify, dict) and "totals" in notify:
        out["notifications"] = {
            "totals": notify["totals"],
            "failed": {sym: row.get("failed", 0) for sym, row in (notify.get("by_symbol") or {}).items()
                       if row.get("failed")}}
    return out


def walls_filter(walls: list[dict[str, Any]], inactive_limit: int) -> list[dict[str, Any]]:
    """Tuong ACTIVE giu het; tuong khong ACTIVE chi lay N cai gan gia nhat, bo ban FADED trung
    price + side voi mot tuong ACTIVE."""
    if inactive_limit <= 0:
        return walls
    active = [w for w in walls if w.get("status") == "ACTIVE"]
    seen = {(w.get("price"), w.get("side")) for w in active}
    others = [w for w in walls if w.get("status") != "ACTIVE"
              and not (w.get("status") == "FADED" and (w.get("price"), w.get("side")) in seen)]
    others.sort(key=lambda w: abs(float(w.get("distance_pct") or 0)))
    return active + others[:inactive_limit]


def sq9_compact(full: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in full.items() if k not in ("anchors_used", "warnings")}
    if isinstance(out.get("zones"), list):
        out["zones"] = [{k: v for k, v in z.items() if k != "sources"} if isinstance(z, dict) else z
                        for z in out["zones"]]
    out["warnings_count"] = len(full.get("warnings") or [])
    return out


SQ9_PACK_KEYS = ("ref_price", "nearest_above", "nearest_below", "strongest_above", "strongest_below", "note")
WINDOW_KEYS = ("from", "to", "peak", "score", "hit_count")


def windows_compact(full: dict[str, Any], hits: int = 2) -> dict[str, Any]:
    out = dict(full)
    out["windows"] = [{**{k: w.get(k) for k in WINDOW_KEYS}, "hits": list(w.get("hits") or [])[:hits]}
                      for w in full.get("windows") or []]
    return out


def coverage_brief(cov: Any) -> Any:
    if not isinstance(cov, dict):
        return cov
    return {k: cov.get(k) for k in ("has_gap", "gap_count", "data_from")}


# ---------------------------------------------------------------- R7: gioi han do dai note khi ghi

NOTE_LIMIT_KINDS = ("event", "phase", "tr", "evidence", "setup", "scenario_condition")
NOTE_LIMIT_MODES = ("warn", "truncate", "off")


class NoteLimiter:
    """warn = luu du, them canh bao; truncate = cat roi luu, kem canh bao; off = khong kiem tra."""

    def __init__(self, limits: dict[str, Any], mode: str) -> None:
        self.limits = {k: int(v) for k, v in (limits or {}).items() if v not in (None, "")}
        self.mode = mode if mode in NOTE_LIMIT_MODES else "warn"
        self.warnings: list[str] = []

    def text(self, value: Any, kind: str, label: str, field: str = "note") -> Any:
        limit = self.limits.get(kind)
        if self.mode == "off" or not limit or not isinstance(value, str):
            return value
        size = len(value.strip())
        if size <= limit:
            return value
        if self.mode == "truncate":
            self.warnings.append(f"{field} {label} dài {size} > {limit} ký tự (đã cắt còn {limit})")
            return value.strip()[:limit]
        self.warnings.append(f"{field} {label} dài {size} > {limit} ký tự")
        return value

    def items(self, rows: Any, kind: str, label: Callable[[int, dict[str, Any]], str],
              field: str = "note") -> Any:
        if self.mode == "off" or not isinstance(rows, list):
            return rows
        out = []
        for index, row in enumerate(rows):
            if isinstance(row, dict) and isinstance(row.get(field), str):
                value = self.text(row[field], kind, label(index, row), field)
                if value is not row[field]:
                    row = {**row, field: value}
            out.append(row)
        return out

    def tr(self, tr: Any, prefix: str = "") -> Any:
        """TR cua save_scenarios: note, events[].note, phases[].note, prob_evidence[].note."""
        if self.mode == "off" or not isinstance(tr, dict):
            return tr
        out = dict(tr)
        if "note" in out:
            out["note"] = self.text(out["note"], "tr", f"{prefix}TR")
        if "events" in out:
            out["events"] = self.items(out["events"], "event", lambda i, e: prefix + event_label(i, e))
        if "phases" in out:
            out["phases"] = self.items(out["phases"], "phase", lambda i, p: f"{prefix}pha {p.get('phase') or i}")
        if "prob_evidence" in out:
            out["prob_evidence"] = self.items(out["prob_evidence"], "evidence",
                                              lambda i, e: f"{prefix}prob_evidence[{i}] {e.get('factor') or ''}".strip())
        return out


def event_label(index: int, raw: dict[str, Any], pool: str = "events") -> str:
    ref = raw.get("ref") or raw.get("id")
    if ref:
        return str(ref)
    kind = str(raw.get("type") or "").strip().upper()
    return f"{kind} ({pool}[{index}])" if kind else f"{pool}[{index}]"


# ---------------------------------------------------------------- R8: tong hop tool_metrics

def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil(pct / 100 * len(ordered)) - 1))
    return ordered[rank]


def _stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ms = [float(r["elapsed_ms"]) for r in rows]
    chars = sum(int(r["response_chars"] or 0) for r in rows)
    return {"calls": len(rows), "response_chars": chars,
            "avg_chars": round(chars / len(rows)) if rows else 0,
            "avg_ms": round(sum(ms) / len(ms), 1) if ms else None,
            "p95_ms": round(percentile(ms, 95), 1) if ms else None,
            "errors": sum(1 for r in rows if r.get("error"))}


def metrics_summary(rows: list[dict[str, Any]], session_gap_ms: int,
                    stamp: Callable[[int], str], max_sessions: int = 30) -> dict[str, Any]:
    """Tong, theo tool, theo phien (cac loi goi cach nhau < session_gap_ms la mot phien)."""
    rows = sorted(rows, key=lambda r: int(r["ts"]))
    by_tool: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_tool.setdefault(row["tool"], []).append(row)
    tools = [{"tool": name, **_stats(items)} for name, items in by_tool.items()]
    tools.sort(key=lambda t: -t["response_chars"])

    sessions: list[list[dict[str, Any]]] = []
    for row in rows:
        if sessions and int(row["ts"]) - int(sessions[-1][-1]["ts"]) < session_gap_ms:
            sessions[-1].append(row)
        else:
            sessions.append([row])
    views = []
    for items in sessions[-max_sessions:]:
        counts: dict[str, int] = {}
        for row in items:
            counts[row["tool"]] = counts.get(row["tool"], 0) + 1
        start, end = int(items[0]["ts"]), int(items[-1]["ts"])
        views.append({"start": stamp(start), "end": stamp(end),
                      "minutes": round((end - start) / 60000, 1),
                      "symbols": sorted({r["symbol"] for r in items if r.get("symbol")}),
                      **_stats(items),
                      "elapsed_ms_total": round(sum(float(r["elapsed_ms"]) for r in items)),
                      "tools": dict(sorted(counts.items(), key=lambda kv: -kv[1]))})
    return {"total": _stats(rows), "by_tool": tools, "sessions_total": len(sessions),
            "sessions": list(reversed(views))}
