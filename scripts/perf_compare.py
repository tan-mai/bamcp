# TM - #BAMCP-PERF - So sanh chuoi tool cu cua buoc 1 voi get_analysis_pack
"""Goi chuoi tool cu (buoc 1 "Lay du lieu" cua quy trinh) roi get_analysis_pack cho tung cap, in bang
response_chars / elapsed_ms va kiem tra goi co du khoa muc R6.

    python scripts/perf_compare.py                              # BTCUSDT, ETHUSDT, XAUUSDT tren 127.0.0.1:8848
    python scripts/perf_compare.py --symbols BTCUSDT --port 8849
    python scripts/perf_compare.py --url https://bamcp.online/mcp
    docker compose exec bamcp python scripts/perf_compare.py    # tren VPS, trong container

Dang nhap giong probe.py: BAMCP_USERNAME / BAMCP_PASSWORD (Basic auth) neu server bat auth.
Moi loi goi deu di qua lop MCP that (R1 JSON gon) va duoc ghi vao tool_metrics - xem get_tool_metrics.
Thoat ma 1 neu goi thieu khoa hoac vuot nguong (size_chars > 120000, giam < 60%).
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from pathlib import Path

import httpx2 as httpx

with contextlib.suppress(ImportError):
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)

PROTOCOL = "2025-06-18"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "XAUUSDT")
PACK_KEYS = ("meta", "rules", "today", "positions", "plan", "tr", "candles", "context", "htf_levels", "gann",
             "orderflow", "notes_truncated", "size_chars", "elapsed_ms")
PACK_MAX_CHARS = 120_000
MIN_REDUCTION = 0.60


def old_chain(symbol: str) -> list[tuple[str, dict]]:
    """Chuoi tool cua buoc 1 hien tai (ticket muc 0), dung tham so dang dung."""
    return [
        ("get_chart_data", {"symbol": symbol, "timeframe": "15m", "bars": 300}),
        ("get_chart_data", {"symbol": symbol, "timeframe": "1h", "bars": 96}),
        ("get_chart_data", {"symbol": symbol, "timeframe": "4h", "bars": 60}),
        ("get_setups", {"symbol": symbol, "status": "active"}),
        ("get_rules", {"symbol": symbol}),
        ("get_today_status", {"symbol": symbol}),
        ("get_sq9_levels", {"symbol": symbol}),
        ("get_orderflow_status", {}),
        ("get_liquidity_walls", {"symbol": symbol, "include_inactive": True}),
    ]


def _sse_json(text: str) -> dict:
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return json.loads(text)


class McpClient:
    """Bat tay streamable-http (initialize -> notifications/initialized) roi goi tools/call."""

    def __init__(self, url: str, auth: tuple[str, str] | None, timeout: float) -> None:
        self.url, self.auth, self.next_id = url, auth, 10
        self.http = httpx.Client(timeout=timeout)
        self.headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        init = self.http.post(url, auth=auth, headers=self.headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": PROTOCOL, "capabilities": {},
                       "clientInfo": {"name": "perf_compare", "version": "1"}}})
        if init.status_code != 200:
            raise SystemExit(f"initialize that bai: HTTP {init.status_code}\n{init.text[:400]}")
        session = init.headers.get("mcp-session-id")
        if not session:
            raise SystemExit("khong nhan duoc mcp-session-id")
        self.headers.update({"mcp-session-id": session, "mcp-protocol-version": PROTOCOL})
        self.http.post(url, auth=auth, headers=self.headers,
                       json={"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, tool: str, args: dict) -> tuple[str, float, bool]:
        """(text tra ve, elapsed_ms phia client, co loi khong)."""
        self.next_id += 1
        started = time.perf_counter()
        resp = self.http.post(self.url, auth=self.auth, headers=self.headers, json={
            "jsonrpc": "2.0", "id": self.next_id, "method": "tools/call",
            "params": {"name": tool, "arguments": args}})
        elapsed = (time.perf_counter() - started) * 1000
        body = _sse_json(resp.text)
        if "error" in body:
            return json.dumps(body["error"], ensure_ascii=False), elapsed, True
        result = body.get("result", {})
        text = "".join(b.get("text", "") for b in result.get("content", []) if b.get("type") == "text")
        return text, elapsed, bool(result.get("isError"))

    def close(self) -> None:
        self.http.close()


def _label(tool: str, args: dict) -> str:
    extra = ",".join(f"{k}={v}" for k, v in args.items() if k not in ("symbol",))
    return f"{tool}({extra})" if extra else tool


def run_symbol(client: McpClient, symbol: str, skip_old: bool, cpt: float) -> dict:
    rows = []
    if not skip_old:
        for tool, args in old_chain(symbol):
            text, ms, err = client.call(tool, args)
            rows.append((_label(tool, args), len(text), ms, err, text[:120] if err else ""))
    text, ms, err = client.call("get_analysis_pack", {"symbol": symbol})
    pack: dict = {}
    if not err:
        with contextlib.suppress(ValueError):
            pack = json.loads(text)
    old_chars = sum(r[1] for r in rows)
    old_ms = sum(r[2] for r in rows)
    print(f"\n=== {symbol} " + "=" * 60)
    print(f"{'loi goi':58} {'chars':>9} {'~token':>8} {'ms':>8}")
    for label, chars, ms_, err_, msg in rows:
        print(f"{label[:58]:58} {chars:>9,} {round(chars / cpt):>8,} {ms_:>8.0f}" + (f"  LOI: {msg}" if err_ else ""))
    if rows:
        print(f"{'TONG chuoi cu':58} {old_chars:>9,} {round(old_chars / cpt):>8,} {old_ms:>8.0f}")
    print(f"{'get_analysis_pack':58} {len(text):>9,} {round(len(text) / cpt):>8,} {ms:>8.0f}"
          + (f"  LOI: {text[:200]}" if err else ""))

    missing = [k for k in PACK_KEYS if k not in pack]
    errors = {k: v["error"] for k, v in pack.items() if isinstance(v, dict) and "error" in v}
    if pack:
        print(f"  pack: size_chars={pack.get('size_chars'):,}  elapsed_ms (server)={pack.get('elapsed_ms')}  "
              f"notes_truncated={pack.get('notes_truncated')}")
        for name, block in (pack.get("candles") or {}).items():
            if isinstance(block, dict) and "candles" in block:
                print(f"  candles {name}: {len(block['candles'])} nen" + (f", range={block['range']}"
                                                                          if block.get("range") else ""))
    if errors:
        print(f"  phan loi (co lap, khong lam hong goi): {errors}")
    reduction = 1 - len(text) / old_chars if old_chars else None
    checks = {"du khoa R6": not missing and not err,
              f"size_chars <= {PACK_MAX_CHARS:,}": bool(pack) and len(text) <= PACK_MAX_CHARS}
    if any(r[3] for r in rows):
        # Chuoi cu co loi goi hong thi tong chars nho gia - so sanh khong con y nghia
        print(f"  [ -- ] giam >= {MIN_REDUCTION:.0%}: bo qua, chuoi cu co {sum(1 for r in rows if r[3])} loi goi loi")
    elif reduction is not None:
        checks[f"giam >= {MIN_REDUCTION:.0%} (thuc {reduction:.0%})"] = reduction >= MIN_REDUCTION
    for name, ok in checks.items():
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}" + (f" - thieu {missing}" if name == "du khoa R6" and missing else ""))
    return {"symbol": symbol, "old_chars": old_chars, "old_ms": old_ms, "pack_chars": len(text), "pack_ms": ms,
            "ok": all(checks.values())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="", help="URL MCP day du; bo trong = http://127.0.0.1:<port>/mcp")
    parser.add_argument("--port", type=int, default=8848)
    parser.add_argument("--symbols", default=",".join(SYMBOLS))
    parser.add_argument("--skip-old", action="store_true", help="chi goi get_analysis_pack")
    parser.add_argument("--chars-per-token", type=float, default=3.0,
                        help="uoc luong token = chars / so nay (JSON nhieu so ~3; chi de tham khao)")
    parser.add_argument("--timeout", type=float, default=120.0)
    args = parser.parse_args()

    url = args.url or f"http://127.0.0.1:{args.port}/mcp"
    user = os.environ.get("BAMCP_USERNAME", "")
    auth = (user, os.environ.get("BAMCP_PASSWORD", "")) if user else None
    client = McpClient(url, auth, args.timeout)
    try:
        results = [run_symbol(client, s.strip().upper(), args.skip_old, args.chars_per_token)
                   for s in args.symbols.split(",") if s.strip()]
    finally:
        client.close()

    print("\n=== TONG KET " + "=" * 58)
    print(f"{'cap':10} {'chuoi cu chars':>15} {'pack chars':>11} {'giam':>6} {'chuoi cu ms':>12} {'pack ms':>9}")
    for r in results:
        cut = f"{1 - r['pack_chars'] / r['old_chars']:.0%}" if r["old_chars"] else "-"
        print(f"{r['symbol']:10} {r['old_chars']:>15,} {r['pack_chars']:>11,} {cut:>6} {r['old_ms']:>12.0f} "
              f"{r['pack_ms']:>9.0f}")
    print("Ghi chu: chuoi cu o day da duoc R1 (JSON gon) nen nho hon truoc ticket; so nen truoc ticket xem "
          "get_tool_metrics cua phien chay truoc khi deploy.")
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
