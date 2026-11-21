# TM - #BAMCP-PERF - R8 do dac: bang tool_metrics
"""Luu so do moi loi goi tool MCP (ts, tool, symbol, args_hash, response_chars, elapsed_ms, error).

Ghi la phan phu: loi ghi khong bao gio duoc lam hong loi goi tool (server bat va bo qua).
"""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Callable

import sqlite_db

COLUMNS = ("id", "ts", "tool", "symbol", "args_hash", "response_chars", "elapsed_ms", "error")
ERROR_MAX = 300
PRUNE_EVERY_MS = 3_600_000


def _now_ms() -> int:
    return int(time.time() * 1000)


def args_hash(arguments: Any) -> str:
    raw = json.dumps(arguments or {}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class MetricsStore:
    def __init__(self, path: Path, retention_days: int = 30, now_ms: Callable[[], int] | None = None) -> None:
        self.path = Path(path)
        self.retention_ms = max(1, int(retention_days)) * 86_400_000
        self.now_ms = now_ms or _now_ms
        self._pruned_at = 0
        sqlite_db.migrate(self.path)

    def _conn(self):
        return closing(sqlite_db.connect(self.path))

    def record(self, *, tool: str, symbol: str, arguments: Any, response_chars: int, elapsed_ms: float,
               error: str | None = None, ts: int | None = None) -> None:
        now = self.now_ms()
        with self._conn() as conn, conn:
            conn.execute(
                "INSERT INTO tool_metrics (ts, tool, symbol, args_hash, response_chars, elapsed_ms, error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (int(ts if ts is not None else now), str(tool), str(symbol or "").strip().upper(),
                 args_hash(arguments), int(response_chars or 0), round(float(elapsed_ms), 2),
                 str(error)[:ERROR_MAX] if error else None))
            if now - self._pruned_at > PRUNE_EVERY_MS:
                conn.execute("DELETE FROM tool_metrics WHERE ts < ?", (now - self.retention_ms,))
                self._pruned_at = now

    def rows(self, since_ms: int, symbol: str = "", exclude: tuple[str, ...] = ()) -> list[dict[str, Any]]:
        sql = "SELECT * FROM tool_metrics WHERE ts >= ?"
        params: list[Any] = [int(since_ms)]
        if symbol:
            sql += " AND symbol = ?"
            params.append(symbol.strip().upper())
        if exclude:
            sql += f" AND tool NOT IN ({', '.join('?' for _ in exclude)})"
            params.extend(exclude)
        with self._conn() as conn:
            found = conn.execute(sql + " ORDER BY ts, id", params).fetchall()
        return [{k: row[k] for k in COLUMNS} for row in found]
