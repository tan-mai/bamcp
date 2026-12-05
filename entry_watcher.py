# TM - #ENTRY-ALERT - Entry setups & alerts
from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime, time as dtime, timezone
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

import entry_logic
import notifier
import trend_zone  # TM - #TREND-ZONE - Lọc xu hướng & vùng entry động

UTC = timezone.utc
SCAN_OFFSET_MS = 20_000
CANDLE_RETRIES = 3
CANDLE_RETRY_DELAY = 10.0
CATCH_UP = 12
REFRESH_TIMEOUT = 15.0
STALE_MS = 15 * 60_000
SYSTEM_EVERY_MS = 3_600_000
LOAD_BARS = 500
M15_BARS = 160      # TM - #TREND-ZONE - du nen de ATR Wilder M15 hoi tu
H1_BARS = 30


def _now_ms() -> int:
    return int(time.time() * 1000)


class EntryWatcher:
    def __init__(self, store, *, klines: Callable[[], Any], cfg: Callable[[], dict[str, Any]],
                 min_rr: Callable[[str], float],
                 check: Callable[[str, str, float, float, float], dict[str, Any]],
                 positions: Callable[[str], Awaitable[list[dict[str, Any]] | None]],
                 tz: ZoneInfo, span_ms: Callable[[str], int],
                 now_ms: Callable[[], int] | None = None,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 # TM - #NOTIFY-CHANNEL - Tách kênh thông báo theo cặp: moi tin di qua notifier.send
                 deliver: Callable[[notifier.Alert], Awaitable[str | None]] = notifier.dispatch,
                 refresh: Callable[[str, str], Awaitable[None]] | None = None,
                 link: Callable[[dict[str, Any]], str | None] | None = None,
                 unplanned: Callable[[], bool] | None = None,
                 # TM - #TREND-ZONE - cau hinh trend_zone, sinh setup con SOW/SOS, su kien phan tich lai
                 trend_cfg: Callable[[], dict[str, Any]] | None = None,
                 spawn_child: Callable[[dict[str, Any], dict[str, Any], float | None],
                                       dict[str, Any] | None] | None = None,
                 after_scan: Callable[[int], Awaitable[dict[str, Any]]] | None = None) -> None:
        self.store = store
        self.refresh = refresh
        self.trend_cfg = trend_cfg
        self.spawn_child = spawn_child
        self.after_scan = after_scan
        # TM - #OFF-PLAN - position_watcher dang chay thi no bao lenh ngoai ke hoach (chi tiet hon),
        # watcher setup khong gui UNPLANNED_POSITION nua de khong bao hai lan
        self.unplanned = unplanned
        # TM - #DASHBOARD - Setup dashboard: link dashboard kem trong tin push
        self.link = link
        self.klines = klines
        self.cfg = cfg
        self.min_rr = min_rr
        self.check = check
        self.positions = positions
        self.tz = tz
        self.span_ms = span_ms
        self.now_ms = now_ms or _now_ms
        self.sleep = sleep
        self.deliver = deliver
        self.running = False
        self.last_scan: dict[str, Any] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._tasks: set[asyncio.Task] = set()

    def watcher_cfg(self) -> dict[str, Any]:
        return self.cfg().get("watcher") or {}

    def display_tz(self) -> ZoneInfo:
        name = (self.cfg().get("notify") or {}).get("display_timezone")
        try:
            return ZoneInfo(str(name)) if name else self.tz
        except Exception:
            return self.tz

    def params_for(self, symbol: str, setup: dict[str, Any] | None = None) -> dict[str, Any]:
        w = self.watcher_cfg()
        return entry_logic.resolve_params(w.get("defaults") or {},
                                          (w.get("symbol_overrides") or {}).get(symbol.upper()),
                                          (setup or {}).get("trigger_params"))

    def trigger_tf(self) -> str:
        return str(self.watcher_cfg().get("trigger_tf") or "5m")

    # TM - #TREND-ZONE - Lọc xu hướng & vùng entry động
    def trend(self) -> dict[str, Any]:
        return self.trend_cfg() if self.trend_cfg else trend_zone.merge_cfg({})

    def next_wake(self, now: int) -> int:
        span = self.span_ms(self.trigger_tf())
        at = now // span * span + SCAN_OFFSET_MS
        return at if at > now else at + span

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def send_event(self, event_id: int, setup: dict[str, Any] | None = None) -> str | None:
        event = self.store.event(event_id)
        if event["setup_id"]:
            setup = setup or self.store.get(event["setup_id"])
            # TM - #TREND-ZONE - Tin cua tang ladder ghi "Tang x/n - con y tang cho"
            if setup.get("ladder_id"):
                members = self.store.ladder(setup["ladder_id"])
                setup = {**setup, "ladder_info": {
                    "n": len(members),
                    "waiting": sum(1 for m in members if m["id"] != setup["id"]
                                   and m["status"] not in entry_logic.TERMINAL)}}
            alert = notifier.setup_alert(setup, event, self.display_tz(),
                                         self.params_for(setup["symbol"], setup),
                                         link=self.link(setup) if self.link else None)
        else:
            alert = notifier.system_alert(event["event"], event["details"], self.display_tz())
        try:
            error = await self.deliver(alert)
        except Exception as exc:          # loi gui tin khong duoc lam dung watcher
            error = f"{type(exc).__name__}: {exc}"
        self.store.mark_notified(event_id, error)
        if error:
            print(f"BAMCP notify loi ({event['event']}): {error}", file=sys.stderr)
        return error

    def notify(self, event_id: int, setup: dict[str, Any] | None = None) -> None:
        self._spawn(self.send_event(event_id, setup))

    def notify_threadsafe(self, event_id: int) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(lambda: self.notify(event_id))
        except RuntimeError:
            pass

    def _closed(self, symbol: str, tf: str, now: int, limit: int) -> list[dict[str, Any]]:
        bars = self.klines().get_klines(symbol, tf, limit=limit)
        return [b for b in bars if int(b["close_time"]) <= now]

    def process_symbol(self, symbol: str, now: int) -> list[tuple[int, dict[str, Any]]]:
        setups = self.store.active(symbol)
        if not setups:
            return []
        # TM - #TREND-ZONE - Setup con: thu hep vung theo nen H1 hoi dau tien truoc khi xet nen moi
        if any(s.get("parent_code") and s["status"] == "WAITING" for s in setups):
            if self._adjust_children(symbol, setups, now):
                setups = self.store.active(symbol)
        tf = self.trigger_tf()
        bars = self._closed(symbol, tf, now, LOAD_BARS)
        # TM - #TREND-ZONE - SOW/SOS can ATR(M15) tai nen trigger
        breakout = any(s["trigger_type"] in entry_logic.BREAKOUT_TRIGGERS for s in setups)
        m15 = (self._closed(symbol, "15m", now, M15_BARS if breakout else 50)
               if breakout or any(s["m15_filter"] for s in setups) else [])
        trend_cfg = self.trend()
        atr_cache: dict[int, float | None] = {}

        def atr_at(bar: dict[str, Any]) -> float | None:
            key = int(bar["close_time"])
            if key not in atr_cache:
                rows = [b for b in m15 if int(b["close_time"]) <= key][-trend_zone.ATR_BARS:]
                atr_cache[key] = trend_zone.atr(rows)
            return atr_cache[key]

        day = datetime.fromtimestamp(now / 1000, self.tz).date().isoformat()
        out: list[tuple[int, dict[str, Any]]] = []
        for setup in setups:
            params = self.params_for(symbol, setup)
            is_breakout = setup["trigger_type"] in entry_logic.BREAKOUT_TRIGGERS
            status, state = setup["status"], dict(setup["state"])
            events: list[dict[str, Any]] = []
            if now > int(setup["expires_at"]):
                events.append({"event": "EXPIRED", "from_status": status, "to_status": "EXPIRED",
                               "price": state.get("last_price"), "candle_open_time": None,
                               "details": {"expires_at": int(setup["expires_at"])}, "notify": True})
                status = "EXPIRED"
            else:
                last = state.get("last_candle")
                pending = [b for b in bars
                           if (last is None or int(b["open_time"]) > int(last))
                           and int(b["close_time"]) >= int(setup["created_at"])][-CATCH_UP:]
                for bar in pending:
                    if self.store.has_candle(setup["id"], int(bar["open_time"])):
                        state["last_candle"] = int(bar["open_time"])
                        continue
                    history = [b for b in bars if int(b["open_time"]) < int(bar["open_time"])]
                    m15_close = next((float(b["close"]) for b in reversed(m15)
                                      if int(b["close_time"]) <= int(bar["close_time"])), None)
                    ctx = {
                        "params": params, "history": history, "m15_close": m15_close,
                        "min_rr": self.min_rr(symbol), "day": day,
                        "check": lambda price, s=setup: self.check(
                            symbol, s["direction"], price, float(s["stop"]), float(s["target"])),
                        # TM - #TREND-ZONE - max_chase SOW/SOS theo ATR(M15), chia von
                        "breakout": trend_cfg["breakout"],
                        "atr_m15": atr_at(bar) if is_breakout else None,
                    }
                    status, state, new = entry_logic.step({**setup, "status": status, "state": state},
                                                          bar, ctx)
                    events.extend(new)
                    if status in entry_logic.TERMINAL:
                        break
            # TM - #TREND-ZONE - SOW/SOS vua trigger trong lo nay: sinh setup LPSY/LPS con (mot lan moi setup)
            if is_breakout and not state.get("child_code"):
                child = self._child({**setup, "status": status, "state": state}, state, events, bars)
                if child:
                    events.append(child)
            if status == setup["status"] and state == setup["state"] and not events:
                continue
            ids = self.store.apply(setup, status, state, events, tf)
            final = {**setup, "status": status, "state": state}
            # TM - #ENTRY-HTF - Gui event can bao cuoi cung trong lo, khong chi event cuoi: nen
            # cham vung dau tien co the ket thuc bang event im lang (CONFIRMED, INSUFFICIENT_DATA)
            for event_id, event in zip(reversed(ids), reversed(events)):
                if event["notify"] and not event.get("separate"):
                    out.append((event_id, final))
                    break
            # TM - #TREND-ZONE - Tin rieng (CHILD_SETUP) luon gui, khong thay tin trang thai cua lo
            out.extend((event_id, final) for event_id, event in zip(ids, events)
                       if event.get("separate") and event["notify"])
        # TM - #TREND-ZONE - Mot tang cham stop / invalidate -> cac tang con cho cung ladder INVALIDATED
        out.extend(self._ladder_stops(setups, bars, tf))
        return out

    # TM - #TREND-ZONE - Lọc xu hướng & vùng entry động
    def _child(self, setup: dict[str, Any], state: dict[str, Any], events: list[dict[str, Any]],
               bars: list[dict[str, Any]]) -> dict[str, Any] | None:
        """TRIGGERED trong lo, sau do khong hong (TRIGGER_FAILED) / huy -> goi spawn_child. Tra event
        CHILD_SETUP (tin rieng) hoac None. Loi dung setup con (vd khong dat min_rr) cung bao ra."""
        if self.spawn_child is None:
            return None
        index = next((i for i in range(len(events) - 1, -1, -1) if events[i]["event"] == "TRIGGERED"), None)
        if index is None or any(e["event"] in ("TRIGGER_FAILED", "INVALIDATED", "EXPIRED")
                                for e in events[index:]):
            return None
        opened = events[index].get("candle_open_time")
        bar = next((b for b in bars if int(b["open_time"]) == int(opened or -1)), None)
        if bar is None:
            return None
        try:
            child = self.spawn_child(setup, bar, state.get("trigger_atr_m15"))
        except ValueError as exc:
            state["child_error"] = str(exc)
            details: dict[str, Any] = {"error": str(exc), "trigger_type": setup["trigger_type"]}
        else:
            if child is None:
                return None
            state["child_code"] = child["code"]
            state.pop("child_error", None)
            details = {"trigger_type": setup["trigger_type"], "child_code": child["code"],
                       "child_label": child.get("label"), "entry_event": child.get("entry_event"),
                       **{k: child.get(k) for k in ("zone_low", "zone_high", "entry", "stop", "target",
                                                    "expires_at", "capital_pct")}}
        return {"event": "CHILD_SETUP", "from_status": setup["status"], "to_status": setup["status"],
                "price": float(bar["close"]), "candle_open_time": int(bar["open_time"]), "details": details,
                "notify": True, "separate": True}

    def _ladder_stops(self, setups: list[dict[str, Any]], bars: list[dict[str, Any]],
                      tf: str) -> list[tuple[int, dict[str, Any]]]:
        out: list[tuple[int, dict[str, Any]]] = []
        price = float(bars[-1]["close"]) if bars else None
        for lid in sorted({s["ladder_id"] for s in setups if s.get("ladder_id")}):
            members = self.store.ladder(lid)
            waiting = [m for m in members if m["status"] in trend_zone.LADDER_WAITING]
            if not waiting:
                continue
            cause = trend_zone.ladder_stop_cause(members, bars)
            if cause is None:
                continue
            for member in waiting:
                state = {**member["state"], "ladder_stop": cause, "invalidated_by": "ladder_stop"}
                event = {"event": "INVALIDATED", "from_status": member["status"], "to_status": "INVALIDATED",
                         "price": price, "candle_open_time": None, "notify": True,
                         "details": {"reason": "ladder stop", "ladder_id": lid, "by_code": cause["code"],
                                     "by_tier": cause.get("tier"), "cause": cause["reason"]}}
                ids = self.store.apply(member, "INVALIDATED", state, [event], tf)
                out.append((ids[-1], {**member, "status": "INVALIDATED", "state": state}))
        return out

    def _adjust_children(self, symbol: str, setups: list[dict[str, Any]], now: int) -> bool:
        """Setup con LPSY/LPS: nen H1 hoi dau tien sau trigger da dong thi dung dinh (SOW) / day (SOS) cua no
        thu hep vung khi hep hon. Chi xet mot lan, chi khi setup con con WAITING."""
        kids = [s for s in setups if s.get("parent_code") and s["status"] == "WAITING"
                and not (s.get("state") or {}).get("zone_checked")]
        if not kids:
            return False
        h1 = self._closed(symbol, "1h", now, H1_BARS)
        changed = False
        for kid in kids:
            try:
                parent = self.store.get(kid["parent_code"])
            except ValueError:
                continue
            after = int((parent.get("state") or {}).get("triggered_at") or kid["created_at"])
            bar = trend_zone.pullback_bar(kid["direction"], after, h1)
            if bar is None:
                continue
            state = {**kid["state"], "zone_checked": int(bar["open_time"])}
            zone = trend_zone.tightened_zone(kid, bar)
            if zone is None:
                self.store.apply(kid, kid["status"], state, [])
                continue
            auto = kid.get("label") == entry_logic.setup_label(kid)
            label = entry_logic.setup_label({**kid, "zone_low": zone[0], "zone_high": zone[1]}) if auto else None
            self.store.set_zone(kid, zone[0], zone[1], label, state, {
                "reason": "nen H1 hoi dau tien sau trigger", "h1_open_time": int(bar["open_time"]),
                "from": [kid["zone_low"], kid["zone_high"]], "to": list(zone)})
            changed = True
        return changed

    async def match_positions(self, symbol: str) -> list[tuple[int, dict[str, Any] | None]]:
        fillable = [s for s in self.store.active(symbol) if s["status"] in entry_logic.FILLABLE
                    and s["state"].get("triggered_at")]
        if not fillable:
            return []
        try:
            rows = await self.positions(symbol)
        except Exception as exc:
            print(f"BAMCP watcher: khong doc duoc vi the {symbol} - {exc}", file=sys.stderr)
            return []
        out: list[tuple[int, dict[str, Any] | None]] = []
        first = min(int(s["state"]["triggered_at"]) for s in fillable)
        for pos in rows or []:
            opened = pos.get("opened_ms")
            if not opened or int(opened) <= first:
                continue
            key = f"{symbol}|{pos.get('side')}|{int(opened)}"
            if self.store.seen_position(key):
                continue
            cands = [s for s in fillable if s["direction"] == pos.get("side")
                     and int(opened) > int(s["state"]["triggered_at"])]
            position = {k: pos.get(k) for k in ("symbol", "side", "size", "entry_price", "opened_ms")}
            if cands:
                price = float(pos.get("entry_price") or 0)
                best = min(cands, key=lambda s: abs(float(s["entry"]) - price))
                event = {"event": "FILLED", "from_status": best["status"], "to_status": "FILLED",
                         "price": price, "candle_open_time": None,
                         "details": {"position": position, "position_key": key, "source": "okx"},
                         "notify": True}
                ids = self.store.apply(best, "FILLED", best["state"], [event])
                fillable.remove(best)
                out.append((ids[-1], {**best, "status": "FILLED"}))
            elif self.unplanned is None or self.unplanned():
                eid = self.store.system_event("UNPLANNED_POSITION",
                                              {"symbol": symbol, "position": position,
                                               "position_key": key},
                                              price=pos.get("entry_price"))
                out.append((eid, None))
        return out

    def _system(self, event: str, details: dict[str, Any], now: int) -> int | None:
        last = self.store.last_system_at(event)
        if last is not None and now - last < SYSTEM_EVERY_MS:
            return None
        return self.store.system_event(event, details, at=now)

    def system_checks(self, now: int) -> list[int]:
        w = self.watcher_cfg()
        symbols = [str(s).upper() for s in (w.get("watch_symbols") or [])]
        out: list[int] = []
        if not symbols:
            return out
        local = datetime.fromtimestamp(now / 1000, self.tz).date()
        try:
            hh, mm = (int(x) for x in str(w.get("plan_deadline_utc") or "00:30").split(":"))
            deadline = int(datetime.combine(local, dtime(hh, mm), UTC).timestamp() * 1000)
        except ValueError:
            deadline = None
        if deadline is not None and now >= deadline:
            missing = [s for s in symbols if not self.store.list(symbol=s, bias_date=local.isoformat())]
            if missing:
                eid = self._system("PLAN_MISSING", {"symbols": missing, "bias_date": local.isoformat(),
                                                    "deadline": f"{hh:02d}:{mm:02d} UTC"}, now)
                if eid:
                    out.append(eid)
        tf = self.trigger_tf()
        span = self.span_ms(tf)
        stale: dict[str, Any] = {}
        for sym in symbols:
            latest = self.klines().get_latest_open_time(sym, tf)
            if latest is None or int(latest) + span < now - STALE_MS:
                stale[sym] = {"last_open_time": latest,
                              "minutes": round((now - int(latest) - span) / 60000) if latest else None}
        if stale:
            eid = self._system("FETCHER_STALE", {"symbols": stale}, now)
            if eid:
                out.append(eid)
        return out

    # TM - #ENTRY-CLOSED - Lich keo nen chay ngay sat luc nen dong, Binance co the chua chot
    # gia dong/volume. Keo lai ngay truoc khi xet de khong bao tin hieu tu ban chup do.
    def _refresh_frames(self, setups: list[dict[str, Any]], tf: str,
                        closed_at: int) -> dict[str, set[str]]:
        frames: dict[str, set[str]] = {}
        if self.refresh is None:
            return frames
        m15_closed = closed_at % self.span_ms("15m") == 0
        for setup in setups:
            frames.setdefault(setup["symbol"], {tf})
            if setup["m15_filter"] and m15_closed:
                frames[setup["symbol"]].add("15m")
        return frames

    async def _refresh_symbol(self, symbol: str, frames: set[str]) -> bool:
        try:
            await asyncio.wait_for(asyncio.gather(*[self.refresh(symbol, f) for f in sorted(frames)]),
                                   REFRESH_TIMEOUT)
            return True
        except Exception as exc:
            print(f"BAMCP watcher: khong keo lai duoc nen {symbol} - {type(exc).__name__}: {exc}",
                  file=sys.stderr)
            return False

    async def scan(self, now: int | None = None) -> dict[str, Any]:
        now = int(now if now is not None else self.now_ms())
        tf = self.trigger_tf()
        span = self.span_ms(tf)
        expected = now // span * span - span
        w = self.watcher_cfg()
        active = self.store.active()
        symbols = sorted({s["symbol"] for s in active}
                         | {str(s).upper() for s in (w.get("watch_symbols") or [])})
        pending = list(symbols)
        processed: list[str] = []
        errors: dict[str, str] = {}
        sent: list[int] = []
        # Cap khong co setup dang chay thi khong can keo lai: khong co gi de xet tren nen do
        frames = self._refresh_frames(active, tf, expected + span)
        unrefreshed = set(frames)
        for attempt in range(CANDLE_RETRIES + 1):
            todo = [s for s in pending if s in unrefreshed]
            results = await asyncio.gather(*[self._refresh_symbol(s, frames[s]) for s in todo])
            unrefreshed -= {s for s, ok in zip(todo, results) if ok}
            ready = [s for s in pending if s not in unrefreshed
                     and (self.klines().get_latest_open_time(s, tf) or -1) >= expected]
            if attempt == CANDLE_RETRIES:
                ready = list(pending)
                # Het luot thu thi van xet tren du lieu dang co, nhung ghi lai de con biet
                errors.update({s: "xet tren nen chua keo lai duoc" for s in pending if s in unrefreshed})
            for sym in ready:
                try:
                    for eid, setup in self.process_symbol(sym, self.now_ms() if attempt else now):
                        self.notify(eid, setup)
                        sent.append(eid)
                    for eid, setup in await self.match_positions(sym):
                        self.notify(eid, setup)
                        sent.append(eid)
                except Exception as exc:
                    errors[sym] = f"{type(exc).__name__}: {exc}"
                    print(f"BAMCP watcher {sym} loi: {errors[sym]}", file=sys.stderr)
                processed.append(sym)
            pending = [s for s in pending if s not in ready]
            if not pending:
                break
            await self.sleep(CANDLE_RETRY_DELAY)
        try:
            for eid in self.system_checks(self.now_ms()):
                self.notify(eid)
                sent.append(eid)
        except Exception as exc:
            errors["system"] = f"{type(exc).__name__}: {exc}"
        # TM - #TREND-ZONE - Su kien can phan tich lai: chay sau khi da xet nen (SETUP_DONE vua ghi)
        replan = None
        if self.after_scan is not None:
            try:
                replan = await self.after_scan(self.now_ms())
            except Exception as exc:
                errors["replan"] = f"{type(exc).__name__}: {exc}"
        self.last_scan = {"at": now, "expected_candle": expected, "symbols": processed,
                          "notified_events": sent, "errors": errors}
        if replan:
            self.last_scan["replan"] = replan
        return self.last_scan

    async def run_forever(self) -> None:
        self._loop = asyncio.get_running_loop()
        self.running = True
        try:
            while True:
                try:
                    if self.watcher_cfg().get("enabled"):
                        await self.scan()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    print(f"BAMCP watcher loi: {type(exc).__name__}: {exc}", file=sys.stderr)
                now = self.now_ms()
                await self.sleep(max(1.0, (self.next_wake(now) - now) / 1000))
        finally:
            self.running = False
            for task in list(self._tasks):
                task.cancel()
