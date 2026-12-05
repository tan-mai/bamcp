# TM - #TREND-ZONE - Lọc xu hướng & vùng entry động
"""Logic thuan cua #TREND-ZONE. Khong doc DB, khong goi mang: server / watcher truyen nen, setup, TR va
cau hinh vao. Test goi thang cac ham o day.

- structure: xu huong theo chuoi dinh / day (2 swing high + 2 swing low gan nhat), KHONG theo vi tri gia
  trong range (close_position_pct).
- atr: ATR Wilder tren nen DA DONG.
- htf_gate / gate_setup: cong HTF cua save_setups.
- zone_metrics: do rong vung, entry -> stop, khoang cach gia -> vung theo ATR (chi canh bao).
- clean_ladder / ladder_conflicts / ladder_stop_cause: chia tang entry.
- child_raw / pullback_bar: setup LPSY / LPS con khi SOW / SOS trigger.
- confirmed_pivots / tr_break / swing_outside / plan_stale: su kien can phan tich lai.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any

import entry_logic

ATR_PERIOD = 14
ATR_BARS = 300                       # so nen da dong dung de tinh ATR (Wilder can du nen de hoi tu)
HOUR_MS = 3_600_000
TRENDS = ("up", "down", "range")
TREND_OF = {"long": "up", "short": "down"}
DIRECTION_OF = {"up": "long", "down": "short"}
OPPOSITE = {"long": "short", "short": "long"}
PATTERN = {"up": "HH+HL", "down": "LH+LL", "range": "mixed"}
# Setup nguoc cong HTF chi duoc nhan khi TR lien ket co event pha D confirmed: (event can co, entry_event duoc nhan)
GATE_EXCEPTIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "long": (("SOS", "JAC"), ("LPS", "BU")),
    "short": (("SOW",), ("LPSY",)),
}
# Breakout khong bi canh bao "vung xa gia": vao theo xung luc, gia chua can quay ve vung
FAR_ZONE_EXEMPT = ("SOW", "SOS", "JAC")
# trigger breakout -> entry_event cua setup con
BREAKOUT_CHILD = {"sow": "LPSY", "sos": "LPS"}
LADDER_TIERS = (1, 2, 3)
LADDER_ID_MAX = 60
_LADDER_ID = re.compile(r"^[A-Za-z0-9_.:-]+$")
# Trang thai sau trigger: tang ladder cham stop o day thi coi nhu lenh da dung lo
POST_TRIGGER = ("TRIGGERED", "CONFIRMED", "ENTRY_VALID", "MISSED", "BLOCKED")
LADDER_WAITING = ("WAITING", "IN_ZONE")
REPLAN_CODES = ("NEW_H1_SWING", "TR_BREAK", "PLAN_STALE", "SETUP_DONE")
DONE_STATUSES = ("FILLED", "INVALIDATED", "MISSED")
TR_REBUILD = {"timeframe": "1h", "min_bars": 48, "m15_hours": 24}

DEFAULTS: dict[str, dict[str, Any]] = {
    "htf_gate": {"enabled": True, "counter_cap_pct": 30.0},
    "checks": {"zone_min_atr_h1": 0.5, "stop_min_atr_m15": 1.0, "dist_max_atr_h4": 2.0},
    "breakout": {"max_chase_atr_m15": 1.0, "first_pct": 50.0, "child_enabled": True,
                 "child_stop_atr_m15": 0.25, "child_hours": 24.0},
    "setup": {"expiry_hours": 24.0},
    "replan": {"enabled": True, "pivot_bars": 3, "tr_break_atr_h4": 1.0, "stale_dist_atr_h4": 2.0,
               "swing_lookback_hours": 24, "webhook_url": "", "webhook_cooldown_min": 120,
               "webhook_max_per_day": 4},
    "review": {"horizon_hours": 72.0},
}
# (khoi, khoa) -> (kieu, min, max). 0 o cac nguong ATR = tat kiem tra do.
FIELDS: dict[tuple[str, str], tuple[str, float | None, float | None]] = {
    ("htf_gate", "enabled"): ("bool", None, None),
    ("htf_gate", "counter_cap_pct"): ("num", 1, 100),
    ("checks", "zone_min_atr_h1"): ("num", 0, 10),
    ("checks", "stop_min_atr_m15"): ("num", 0, 10),
    ("checks", "dist_max_atr_h4"): ("num", 0, 50),
    ("breakout", "max_chase_atr_m15"): ("num", 0.05, 10),
    ("breakout", "first_pct"): ("num", 1, 100),
    ("breakout", "child_enabled"): ("bool", None, None),
    ("breakout", "child_stop_atr_m15"): ("num", 0, 5),
    ("breakout", "child_hours"): ("num", 1, 168),
    ("setup", "expiry_hours"): ("num", 1, 168),
    ("replan", "enabled"): ("bool", None, None),
    ("replan", "pivot_bars"): ("int", 1, 10),
    ("replan", "tr_break_atr_h4"): ("num", 0.1, 10),
    ("replan", "stale_dist_atr_h4"): ("num", 0.1, 50),
    ("replan", "swing_lookback_hours"): ("int", 1, 168),
    ("replan", "webhook_url"): ("url", None, None),
    ("replan", "webhook_cooldown_min"): ("int", 0, 1440),
    ("replan", "webhook_max_per_day"): ("int", 0, 48),
    ("review", "horizon_hours"): ("num", 1, 720),
}


# ---------------------------------------------------------------- cau hinh

def _field(section: str, key: str, value: Any) -> Any:
    kind, low, high = FIELDS[(section, key)]
    name = f"{section}.{key}"
    if kind == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on", "co")
        return bool(value)
    if kind == "url":
        text = str(value or "").strip()
        if text and not text.lower().startswith(("https://", "http://")):
            raise ValueError(f"{name} phai bat dau bang https:// (bo trong = tat)")
        return text
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} phai la so, nhan duoc {value!r}") from None
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError(f"{name} phai tu {low:g} den {high:g}")
    if kind == "int":
        if number != int(number):
            raise ValueError(f"{name} phai la so nguyen")
        return int(number)
    return number


def merge_cfg(raw: Any) -> dict[str, dict[str, Any]]:
    """Mac dinh + gia tri da luu. Gia tri hong thi giu mac dinh (khong lam hong watcher)."""
    out = copy.deepcopy(DEFAULTS)
    for section, block in (raw or {}).items() if isinstance(raw, dict) else ():
        if section not in out or not isinstance(block, dict):
            continue
        for key, value in block.items():
            if (section, key) not in FIELDS or value is None:
                continue
            try:
                out[section][key] = _field(section, key, value)
            except ValueError:
                continue
    return out


def clean_cfg(payload: Any) -> dict[str, dict[str, Any]]:
    """Khoi trend_zone tu trang admin: {khoi: {khoa: gia tri}}. Sai la tu choi ca lan luu."""
    if not isinstance(payload, dict):
        raise ValueError("trend_zone phai la object {khoi: {khoa: gia tri}}")
    out = copy.deepcopy(DEFAULTS)
    errors = []
    for section, block in payload.items():
        if section not in DEFAULTS or not isinstance(block, dict):
            errors.append(f"khoi khong ho tro: {section!r}")
            continue
        for key, value in block.items():
            if (section, key) not in FIELDS:
                errors.append(f"khoa khong ho tro: {section}.{key}")
                continue
            if value is None:          # o de trong tren trang admin = mac dinh
                continue
            try:
                out[section][key] = _field(section, key, value)
            except ValueError as exc:
                errors.append(str(exc))
    if errors:
        raise ValueError("; ".join(errors))
    return out


# ---------------------------------------------------------------- so lieu

def sig(value: float | None, digits: int = 6) -> float | None:
    """Lam tron theo chu so co nghia: dung cho ca BTC (800.123) lan cap gia nho (0.00123)."""
    if value is None or not math.isfinite(float(value)):
        return None
    return float(f"{float(value):.{digits}g}")


def atr(bars: list[dict[str, Any]], period: int = ATR_PERIOD) -> float | None:
    """ATR Wilder: TR = max(H-L, |H-C_truoc|, |L-C_truoc|); ATR dau = trung binh `period` TR dau,
    sau do ATR = (ATR_truoc x (period-1) + TR) / period. Chi truyen nen DA DONG. Thieu nen -> None."""
    if len(bars) < period + 1:
        return None
    ranges = []
    prev = float(bars[0]["close"])
    for bar in bars[1:]:
        high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
        ranges.append(max(high - low, abs(high - prev), abs(low - prev)))
        prev = close
    value = sum(ranges[:period]) / period
    for item in ranges[period:]:
        value = (value * (period - 1) + item) / period
    return value


def zone_distance(zone_low: float, zone_high: float, price: float | None) -> float | None:
    """Khoang cach tu gia toi canh gan nhat cua vung; trong vung = 0."""
    if price is None:
        return None
    low, high, price = float(zone_low), float(zone_high), float(price)
    if low <= price <= high:
        return 0.0
    return low - price if price < low else price - high


# ---------------------------------------------------------------- cau truc dinh / day

def structure(highs: list[float], lows: list[float]) -> dict[str, Any]:
    """So 2 swing high va 2 swing low gan nhat (theo thu tu thoi gian, cu truoc moi sau).

    Dinh thap dan VA day thap dan -> down (LH+LL); cao dan ca hai -> up (HH+HL); con lai -> range (mixed).
    Thieu 2 dinh hoac 2 day thi trend = None: khong doan.
    """
    last_highs = [float(x) for x in highs][-2:]
    last_lows = [float(x) for x in lows][-2:]
    out: dict[str, Any] = {"trend": None, "last_highs": last_highs, "last_lows": last_lows, "rule": "chua_du_swing"}
    if len(last_highs) < 2 or len(last_lows) < 2:
        return out
    if last_highs[1] < last_highs[0] and last_lows[1] < last_lows[0]:
        trend = "down"
    elif last_highs[1] > last_highs[0] and last_lows[1] > last_lows[0]:
        trend = "up"
    else:
        trend = "range"
    return {**out, "trend": trend, "rule": PATTERN[trend]}


def _frame_text(key: str, label: str, trend: str, structures: dict[str, Any]) -> str:
    """'D down (LH 62206.9→61479)': khung D kem cap dinh (giam) / cap day (tang) lam bang chung."""
    text = f"{label} {trend}"
    block = structures.get(key) or {}
    if key == "d" and trend in ("up", "down"):
        pair = block.get("last_highs") if trend == "down" else block.get("last_lows")
        # Chi ghi cap swing khi no dung la LH (down) / HL (up): trend 1d co the lay tu Gann khac cap fractal
        if pair and len(pair) == 2 and ((pair[1] < pair[0]) if trend == "down" else (pair[1] > pair[0])):
            name = "LH" if trend == "down" else "HL"
            text += f" ({name} {entry_logic.fmt_price(pair[0])}→{entry_logic.fmt_price(pair[1])})"
    return text


def htf_gate(trends: dict[str, Any], structures: dict[str, Any] | None = None) -> dict[str, str]:
    """Cong HTF tu huong W / D / H4: short khi (W down va D down) hoac (D down va H4 down); long doi xung;
    con lai neutral. gate_reason vd 'D down (LH 62206.9→61479) + H4 down'."""
    structures = structures or {}
    labels = {key: label for key, _, label in entry_logic.HTF_FRAMES}
    for bias, trend in (("short", "down"), ("long", "up")):
        pairs = [pair for pair in (("w", "d"), ("d", "h4")) if all(trends.get(k) == trend for k in pair)]
        if pairs:
            frames = [k for k in ("w", "d", "h4") if any(k in pair for pair in pairs)]
            return {"bias": bias,
                    "gate_reason": " + ".join(_frame_text(k, labels[k], trend, structures) for k in frames)}
    seen = " · ".join(f"{labels[k]} {trends.get(k) or '?'}" for k in ("w", "d", "h4"))
    return {"bias": "neutral", "gate_reason": f"{seen}: chưa có W+D hoặc D+H4 cùng hướng"}


def gate_setup(direction: str, branch: str | None, entry_event: str | None, htf: dict[str, Any],
               tr: dict[str, Any] | None, cfg: dict[str, Any]) -> dict[str, Any]:
    """Cong HTF cua mot setup. Tra {"reject": ly do} hoac {"counter_htf", "capital_cap_pct", "warnings"}.

    - htf.bias nguoc huong setup: tu choi 'ngược HTF', TRU KHI TR lien ket co SOS/JAC (long) hoac SOW (short)
      confirmed - khi do nhan nhung counter_htf=true, capital_cap_pct=counter_cap_pct va chi nhan
      entry_event LPS/BU (long) hoac LPSY (short).
    - branch=range chi nhan khi D range; D co xu huong thi range-setup cung chieu D duoc nhan (coi nhu
      LPS / LPSY), nguoc chieu D bi tu choi.
    """
    out: dict[str, Any] = {"counter_htf": False, "capital_cap_pct": None, "warnings": []}
    if not cfg.get("enabled", True):
        return out
    bias = htf.get("bias")
    if bias in DIRECTION_OF.values() and direction == OPPOSITE[bias]:
        events, entries = GATE_EXCEPTIONS[direction]
        head = f"ngược HTF: htf.bias={bias} ({htf.get('gate_reason') or '—'})"
        hits = [e for e in (tr or {}).get("events") or []
                if e.get("status") == "confirmed" and e.get("type") in events]
        if not hits:
            return {"reject": f"{head} - setup {direction} chi nhan khi TR lien ket co {'/'.join(events)} "
                              "confirmed"}
        ref = max(hits, key=lambda e: int(e.get("t") or 0)).get("ref") or hits[-1].get("type")
        if entry_event not in entries:
            return {"reject": f"{head} - TR co {ref} confirmed nhung setup nguoc HTF chi nhan entry_event "
                              f"{'/'.join(entries)}, nhan duoc {entry_event}"}
        cap = float(cfg.get("counter_cap_pct") or DEFAULTS["htf_gate"]["counter_cap_pct"])
        out.update(counter_htf=True, capital_cap_pct=cap)
        out["warnings"].append(f"nguoc HTF ({bias}) - nhan vi TR co {ref} confirmed; von toi da {cap:g}% han muc")
    if branch == "range" and htf.get("d") in DIRECTION_OF:
        d_trend = htf["d"]
        if direction != DIRECTION_OF[d_trend]:
            return {"reject": f"ngược HTF: branch=range {direction} nguoc chieu D {d_trend} - D co xu huong thi "
                              "chi nhan range-setup cung chieu D"}
        out["warnings"].append(f"branch=range trong D {d_trend}: cung chieu D, coi nhu "
                               f"{'LPS' if d_trend == 'up' else 'LPSY'}")
    return out


# ---------------------------------------------------------------- kiem tra vung theo ATR

def zone_metrics(clean: dict[str, Any], price: float | None, atrs: dict[str, float | None],
                 cfg: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """So luu vao setup luc tao (atr_h4/h1/m15, dist_atr_h4, dist_pct) va canh bao. Khong tu choi."""
    atr_h4, atr_h1, atr_m15 = atrs.get("4h"), atrs.get("1h"), atrs.get("15m")
    out: dict[str, Any] = {"atr_h4": sig(atr_h4), "atr_h1": sig(atr_h1), "atr_m15": sig(atr_m15),
                           "dist_atr_h4": None, "dist_pct": None}
    warnings: list[str] = []
    fmt = entry_logic.fmt_price
    width = float(clean["zone_high"]) - float(clean["zone_low"])
    k = float(cfg.get("zone_min_atr_h1") or 0)
    if k > 0 and atr_h1 and width < k * atr_h1:
        warnings.append(f"vung rong {fmt(width)} < {k:g} x ATR(H1) {fmt(atr_h1)} - vung qua hep")
    risk = abs(float(clean["entry"]) - float(clean["stop"]))
    k = float(cfg.get("stop_min_atr_m15") or 0)
    if k > 0 and atr_m15 and risk < k * atr_m15:
        warnings.append(f"entry→stop {fmt(risk)} < {k:g} x ATR(M15) {fmt(atr_m15)} - SL de bi quet")
    dist = zone_distance(clean["zone_low"], clean["zone_high"], price)
    if dist is not None and price:
        out["dist_pct"] = round(dist / float(price) * 100, 3)
        if atr_h4:
            out["dist_atr_h4"] = round(dist / atr_h4, 3)
            k = float(cfg.get("dist_max_atr_h4") or 0)
            if k > 0 and dist > k * atr_h4 and clean.get("entry_event") not in FAR_ZONE_EXEMPT:
                warnings.append(f"gia hien tai {fmt(price)} cach vung {fmt(dist)} = {dist / atr_h4:.2f} x ATR(H4) "
                                f"> {k:g} - vung xa, it kha nang cham")
    return out, warnings


# ---------------------------------------------------------------- chia tang entry

def clean_ladder(raw: dict[str, Any]) -> dict[str, Any]:
    """ladder_id + tier (1 nong, 2 giua, 3 sau) + capital_pct (% han muc cua tang)."""
    text = str(raw.get("ladder_id") or "").strip()
    tier = raw.get("tier")
    out: dict[str, Any] = {"ladder_id": None, "tier": None, "capital_pct": None}
    if text:
        if len(text) > LADDER_ID_MAX or not _LADDER_ID.match(text):
            raise ValueError(f"ladder_id chi gom chu, so, - _ . : va toi da {LADDER_ID_MAX} ky tu")
        try:
            number = int(tier)
        except (TypeError, ValueError):
            raise ValueError(f"setup co ladder_id phai khai tier ({'/'.join(map(str, LADDER_TIERS))})") from None
        if number not in LADDER_TIERS or str(tier).strip() not in (str(number), f"{number}.0"):
            raise ValueError(f"tier phai la {'/'.join(map(str, LADDER_TIERS))}, nhan duoc {tier!r}")
        out.update(ladder_id=text.upper(), tier=number)
    elif tier not in (None, ""):
        raise ValueError("tier chi dung kem ladder_id")
    cap = raw.get("capital_pct")
    if cap not in (None, ""):
        try:
            value = float(cap)
        except (TypeError, ValueError):
            raise ValueError(f"capital_pct phai la so, nhan duoc {cap!r}") from None
        if not math.isfinite(value) or not 0 < value <= 100:
            raise ValueError("capital_pct phai > 0 va <= 100")
        out["capital_pct"] = value
    return out


def ladder_conflicts(items: list[tuple[int, dict[str, Any]]], existing: list[dict[str, Any]]
                     ) -> tuple[dict[int, str], dict[str, int], list[str]]:
    """Cac tang cung ladder_id phai cung huong, stop, target, invalidate_level va khong trung tier.

    items: [(index, clean)] cua lan goi; existing: setup CHUA KET THUC cua cap da co ladder_id.
    Tra ({index: loi}, {ladder_id: so tang}, canh bao).
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for setup in existing:
        if setup.get("ladder_id"):
            groups.setdefault(setup["ladder_id"], []).append(setup)
    errors: dict[int, str] = {}
    for index, clean in items:
        lid = clean.get("ladder_id")
        if not lid:
            continue
        members = groups.setdefault(lid, [])
        if members:
            ref = members[0]
            if ref["direction"] != clean["direction"]:
                errors[index] = f"ladder {lid}: huong {clean['direction']} khac tang {ref.get('tier')} ({ref['direction']})"
            for key in ("stop", "target", "invalidate_level"):
                if index not in errors and not math.isclose(float(ref[key]), float(clean[key]), rel_tol=1e-9):
                    errors[index] = (f"ladder {lid}: {key} {entry_logic.fmt_price(clean[key])} khac tang {ref.get('tier')} "
                                     f"({entry_logic.fmt_price(ref[key])}) - cac tang phai cung stop, target, "
                                     "invalidate_level")
            if index not in errors and any(m.get("tier") == clean["tier"] for m in members):
                errors[index] = f"ladder {lid}: tang {clean['tier']} da co"
        if index not in errors:
            members.append(clean)
    warnings = []
    for lid, members in groups.items():
        total = sum(float(m.get("capital_pct") or 0) for m in members)
        if total > 100 + 1e-9:
            warnings.append(f"ladder {lid}: tong capital_pct {total:g}% > 100%")
    return errors, {lid: len(members) for lid, members in groups.items()}, warnings


def ladder_suffix(tier: int, count: int) -> str:
    return f" · T{tier}/{count}"


def ladder_stop_cause(members: list[dict[str, Any]], bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Tang da cham stop hoac invalidate_level -> {code, tier, reason}. None = ladder con nguyen.

    - Tang INVALIDATED (dong qua invalidate_level, hoac cham stop sau trigger) - tru tang bi huy day chuyen.
    - Tang FILLED ma nen sau luc khop cham stop chung.
    """
    for member in sorted(members, key=lambda m: m.get("tier") or 0):
        state = member.get("state") or {}
        if member["status"] == "INVALIDATED" and not state.get("ladder_stop"):
            return {"code": member["code"], "tier": member.get("tier"),
                    "reason": "cham stop" if state.get("invalidated_by") == "stop" else "dong qua invalidate_level"}
        if member["status"] == "FILLED":
            since = int(member.get("updated_at") or 0)
            stop, long = float(member["stop"]), member["direction"] == "long"
            for bar in bars:
                if int(bar["open_time"]) < since:
                    continue
                if (float(bar["low"]) <= stop) if long else (float(bar["high"]) >= stop):
                    return {"code": member["code"], "tier": member.get("tier"), "reason": "cham stop sau khi khop",
                            "candle_open_time": int(bar["open_time"])}
    return None


# ---------------------------------------------------------------- setup con sau SOW / SOS

def child_raw(parent: dict[str, Any], bar: dict[str, Any], atr_m15: float | None,
              cfg: dict[str, Any]) -> dict[str, Any]:
    """Setup LPSY (SOW) / LPS (SOS) con, dang raw de di qua entry_logic.validate.

    SOW: vung [close + 0.5 x than, open] cua nen trigger, entry = canh duoi (50% than), stop = high + k x
    ATR(M15), invalidate = high nen trigger. SOS doi xung. target = target cua cha. Het han sau child_hours.
    """
    kind = parent["trigger_type"]
    if kind not in BREAKOUT_CHILD:
        raise ValueError(f"trigger_type {kind} khong sinh setup con")
    o, h, low, c = (float(bar[k]) for k in ("open", "high", "low", "close"))
    body = abs(o - c)
    buffer = float(cfg.get("child_stop_atr_m15") or 0) * float(atr_m15 or 0)
    if kind == "sow":
        if not o > c:
            raise ValueError("nen trigger SOW khong co than giam - khong dung duoc vung LPSY")
        zone_low, zone_high, entry = c + 0.5 * body, o, c + 0.5 * body
        stop, invalidate = h + buffer, h
    else:
        if not c > o:
            raise ValueError("nen trigger SOS khong co than tang - khong dung duoc vung LPS")
        zone_low, zone_high, entry = o, c - 0.5 * body, c - 0.5 * body
        stop, invalidate = low - buffer, low
    entry_event = BREAKOUT_CHILD[kind]
    parent_ref = parent.get("event_ref") or ""
    ref = parent_ref if parent_ref.split("#")[0] == kind.upper() else (
        parent.get("entry_event") if parent.get("entry_event") == kind.upper() else kind.upper())
    expires = int(bar["close_time"]) + int(float(cfg.get("child_hours") or 24) * HOUR_MS)
    return {
        "direction": parent["direction"], "zone_low": zone_low, "zone_high": zone_high, "entry": entry,
        "stop": stop, "target": float(parent["target"]), "invalidate_level": invalidate,
        "trigger_type": "retest", "m15_filter": bool(parent.get("m15_filter")), "expires_at": expires,
        "bias_date": parent["bias_date"], "branch": parent.get("branch"), "entry_event": entry_event,
        "ref_event": ref, "tr_high": parent.get("tr_high"), "tr_low": parent.get("tr_low"),
        "tr_since": parent.get("tr_since"),
        "note": f"Setup con cua {parent['code']}: {kind.upper()} trigger, cho {entry_event} hoi ve 50% than nen trigger",
    }


def pullback_bar(direction: str, after_ms: int, h1_bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Nen H1 hoi dau tien DA DONG mo sau moc after_ms: short (SOW) -> nen tang, long (SOS) -> nen giam."""
    for bar in h1_bars:
        if int(bar["open_time"]) <= after_ms:
            continue
        o, c = float(bar["open"]), float(bar["close"])
        if (c > o) if direction == "short" else (c < o):
            return bar
    return None


def tightened_zone(setup: dict[str, Any], bar: dict[str, Any]) -> tuple[float, float] | None:
    """SOW: dinh nen H1 hoi lam zone_high khi thap hon; SOS: day nen H1 hoi lam zone_low khi cao hon."""
    low, high = float(setup["zone_low"]), float(setup["zone_high"])
    if setup["direction"] == "short":
        top = float(bar["high"])
        return (low, top) if low < top < high else None
    bottom = float(bar["low"])
    return (bottom, high) if low < bottom < high else None


# ---------------------------------------------------------------- su kien can phan tich lai

def confirmed_pivots(bars: list[dict[str, Any]], n: int = 3) -> list[dict[str, Any]]:
    """Dinh / day cao / thap nhat trong n nen moi ben (nen da dong). Chi xac nhan khi nen thu n sau no
    da dong: confirmed_at = close_time nen do."""
    out = []
    for i in range(n, len(bars) - n):
        window = bars[i - n:i + n + 1]
        bar = bars[i]
        confirmed = int(bars[i + n].get("close_time") or 0)
        if float(bar["high"]) == max(float(b["high"]) for b in window):
            out.append({"kind": "high", "t": int(bar["open_time"]), "price": float(bar["high"]),
                        "confirmed_at": confirmed})
        if float(bar["low"]) == min(float(b["low"]) for b in window):
            out.append({"kind": "low", "t": int(bar["open_time"]), "price": float(bar["low"]),
                        "confirmed_at": confirmed})
    return out


def tr_break(tr: dict[str, Any], h1_bars: list[dict[str, Any]], atr_h4: float | None, mult: float,
             since_ms: int) -> dict[str, Any] | None:
    """Nen H1 da dong dau tien (mo tu since_ms) dong ngoai TR khoa qua mult x ATR(H4)."""
    if not atr_h4:
        return None
    high, low = float(tr["tr_high"]), float(tr["tr_low"])
    for bar in h1_bars:
        if int(bar["open_time"]) < since_ms:
            continue
        close = float(bar["close"])
        side = "up" if close > high + mult * atr_h4 else "down" if close < low - mult * atr_h4 else None
        if side:
            edge = high if side == "up" else low
            return {"side": side, "t": int(bar["open_time"]), "close": close, "edge": edge,
                    "atr_h4": sig(atr_h4), "distance_atr": round(abs(close - edge) / atr_h4, 2)}
    return None


def swing_outside(tr: dict[str, Any], pivots: list[dict[str, Any]], side: str,
                  since_ms: int) -> dict[str, Any] | None:
    """Swing H1 moi (xac nhan tu since_ms) nam ngoai TR ve phia pha vo."""
    high, low = float(tr["tr_high"]), float(tr["tr_low"])
    for pivot in pivots:
        if pivot["t"] < since_ms:
            continue
        if (pivot["price"] > high) if side == "up" else (pivot["price"] < low):
            return pivot
    return None


def plan_stale(active: list[dict[str, Any]], price: float | None, atr_h4: float | None,
               mult: float) -> str | None:
    """Khong con setup active, hoac moi setup active cach gia > mult x ATR(H4) (tinh voi gia hien tai)."""
    if not active:
        return "khong con setup active"
    if price is None or not atr_h4:
        return None
    dists = [zone_distance(s["zone_low"], s["zone_high"], price) / atr_h4 for s in active]
    if all(d > mult for d in dists):
        return f"moi setup active cach gia > {mult:g} x ATR(H4) (gan nhat {min(dists):.2f})"
    return None
