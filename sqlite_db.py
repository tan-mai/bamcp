# TM - #KL-SQL - Kline storage SQLite
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from pathlib import Path

MIGRATIONS: list[str] = [
    """
CREATE TABLE IF NOT EXISTS klines (
  id               TEXT    NOT NULL PRIMARY KEY,
  symbol           TEXT    NOT NULL,
  tf               TEXT    NOT NULL,
  open_time        INTEGER NOT NULL,
  close_time       INTEGER NOT NULL,
  open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
  volume           REAL NOT NULL,
  quote_volume     REAL,
  trades           INTEGER,
  taker_buy_volume REAL,
  UNIQUE (symbol, tf, open_time)
);
""",
    # TM - #M5-FETCH - Per-timeframe schedules + M5
    """
CREATE TABLE IF NOT EXISTS fetch_schedules (
  id               TEXT    NOT NULL PRIMARY KEY,
  name             TEXT    NOT NULL UNIQUE,
  timeframe        TEXT    NOT NULL,
  symbols          TEXT,
  cron             TEXT    NOT NULL,
  enabled          INTEGER NOT NULL DEFAULT 1,
  overlap_candles  INTEGER NOT NULL DEFAULT 3,
  last_run_at      INTEGER,
  last_status      TEXT,
  last_error       TEXT,
  last_duration_ms INTEGER,
  created_at       INTEGER NOT NULL,
  updated_at       INTEGER NOT NULL
);
""",
    # TM - #ENTRY-ALERT - Entry setups & alerts
    """
CREATE TABLE IF NOT EXISTS setups (
  id               TEXT NOT NULL PRIMARY KEY,
  code             TEXT NOT NULL UNIQUE,
  symbol           TEXT NOT NULL,
  bias_date        TEXT NOT NULL,
  direction        TEXT NOT NULL,
  status           TEXT NOT NULL,
  zone_low         REAL NOT NULL,
  zone_high        REAL NOT NULL,
  trigger_type     TEXT NOT NULL,
  trigger_params   TEXT,
  confirm_type     TEXT,
  confirm_level    REAL,
  entry            REAL NOT NULL,
  stop             REAL NOT NULL,
  target           REAL NOT NULL,
  max_chase        REAL,
  invalidate_level REAL NOT NULL,
  m15_filter       INTEGER NOT NULL DEFAULT 1,
  expires_at       INTEGER NOT NULL,
  tr_high REAL, tr_low REAL, tr_since INTEGER,
  state_data       TEXT,
  note             TEXT,
  created_by       TEXT,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS setup_events (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  setup_id     TEXT,
  at           INTEGER NOT NULL,
  event        TEXT NOT NULL,
  from_status  TEXT, to_status TEXT,
  tf TEXT, candle_open_time INTEGER, price REAL,
  details      TEXT,
  notified     INTEGER NOT NULL DEFAULT 0,
  notify_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_setups_active ON setups(symbol, status);
CREATE INDEX IF NOT EXISTS ix_events_setup ON setup_events(setup_id, at);
""",
    # TM - #ENTRY-HTF - Huong khung lon luu kem setup (JSON: w, d, h4, bias)
    """
ALTER TABLE setups ADD COLUMN htf TEXT;
""",
    # TM - #SETUP-PARAMS - Tham so setup theo cap (JSON), thay symbol_overrides trong alerts/config.json
    """
CREATE TABLE IF NOT EXISTS setup_params (
  symbol     TEXT NOT NULL PRIMARY KEY,
  params     TEXT NOT NULL,
  source     TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
""",
    # TM - #DASHBOARD - Setup dashboard
    """
ALTER TABLE setups ADD COLUMN invalidate_after_confirm INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS scenarios (
  id          TEXT NOT NULL PRIMARY KEY,
  symbol      TEXT NOT NULL,
  bias_date   TEXT NOT NULL,
  code        TEXT NOT NULL UNIQUE,
  kind        TEXT NOT NULL,
  label       TEXT NOT NULL,
  setup_codes TEXT NOT NULL,
  points      TEXT NOT NULL,
  condition   TEXT,
  status      TEXT NOT NULL,
  created_at  INTEGER NOT NULL,
  updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_scenarios_day ON scenarios(symbol, bias_date);
CREATE TABLE IF NOT EXISTS trading_ranges (
  id            TEXT NOT NULL PRIMARY KEY,
  symbol        TEXT NOT NULL,
  timeframe     TEXT NOT NULL,
  tr_high       REAL NOT NULL,
  tr_low        REAL NOT NULL,
  since         INTEGER NOT NULL,
  events        TEXT NOT NULL,
  redraw_rule   TEXT,
  superseded_by TEXT,
  created_at    INTEGER NOT NULL,
  updated_at    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_tr_symbol ON trading_ranges(symbol, created_at);
CREATE TABLE IF NOT EXISTS plan_snapshots (
  id         TEXT NOT NULL PRIMARY KEY,
  symbol     TEXT NOT NULL,
  bias_date  TEXT NOT NULL,
  revision   INTEGER NOT NULL,
  trigger    TEXT NOT NULL,
  payload    TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  UNIQUE (symbol, bias_date, revision)
);
CREATE TABLE IF NOT EXISTS setup_reviews (
  id                TEXT NOT NULL PRIMARY KEY,
  setup_id          TEXT NOT NULL UNIQUE REFERENCES setups(id),
  outcome           TEXT,
  auto_outcome      TEXT,
  r_multiple        REAL,
  exchange_fill_ids TEXT NOT NULL DEFAULT '[]',
  note              TEXT,
  reviewed_by       TEXT,
  reviewed_at       INTEGER
);
CREATE TABLE IF NOT EXISTS dashboard_users (
  id            TEXT NOT NULL PRIMARY KEY,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL,
  is_active     INTEGER NOT NULL DEFAULT 1,
  last_login_at INTEGER,
  created_at    INTEGER NOT NULL,
  updated_at    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS dashboard_sessions (
  id           TEXT NOT NULL PRIMARY KEY,
  user_id      TEXT NOT NULL,
  expires_at   INTEGER NOT NULL,
  ip           TEXT,
  user_agent   TEXT,
  csrf_token   TEXT NOT NULL,
  remember     INTEGER NOT NULL DEFAULT 0,
  created_at   INTEGER NOT NULL,
  last_seen_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_dash_sessions_user ON dashboard_sessions(user_id);
CREATE TABLE IF NOT EXISTS dashboard_audit (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  at      INTEGER NOT NULL,
  actor   TEXT NOT NULL,
  action  TEXT NOT NULL,
  target  TEXT NOT NULL,
  details TEXT,
  ip      TEXT
);
CREATE TABLE IF NOT EXISTS dashboard_login_log (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  at       INTEGER NOT NULL,
  username TEXT,
  ip       TEXT,
  ok       INTEGER NOT NULL,
  reason   TEXT
);
CREATE TABLE IF NOT EXISTS dashboard_login_guard (
  ip           TEXT NOT NULL PRIMARY KEY,
  failures     INTEGER NOT NULL,
  locked_until INTEGER,
  updated_at   INTEGER NOT NULL
);
""",
    # TM - #ADMIN-LOGIN - Form dang nhap admin
    """
CREATE TABLE IF NOT EXISTS admin_sessions (
  id         TEXT NOT NULL PRIMARY KEY,
  auth_fp    TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  created_at INTEGER NOT NULL
);
""",
    # TM - #WYCKOFF-TR - Wyckoff phases and events on locked TR
    # Cot json events cu giu lai toi khi nghiem thu xong, bo trong mot migration rieng.
    # events_migrated = 0: event cu con nam trong json, server chuyen sang tr_events luc khoi dong
    # (can nen de tinh so VSA nen khong lam bang SQL).
    """
ALTER TABLE trading_ranges ADD COLUMN schematic TEXT NOT NULL DEFAULT 'undetermined';
ALTER TABLE trading_ranges ADD COLUMN status TEXT NOT NULL DEFAULT 'hypothesis';
ALTER TABLE trading_ranges ADD COLUMN levels TEXT;
ALTER TABLE trading_ranges ADD COLUMN note TEXT;
ALTER TABLE trading_ranges ADD COLUMN events_migrated INTEGER NOT NULL DEFAULT 0;
UPDATE trading_ranges SET status = 'completed' WHERE superseded_by IS NOT NULL;
CREATE TABLE IF NOT EXISTS tr_phases (
  id         TEXT NOT NULL PRIMARY KEY,
  tr_id      TEXT NOT NULL REFERENCES trading_ranges(id),
  phase      TEXT NOT NULL,
  start_t    INTEGER NOT NULL,
  end_t      INTEGER,
  note       TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE (tr_id, phase)
);
CREATE TABLE IF NOT EXISTS tr_events (
  id           TEXT NOT NULL PRIMARY KEY,
  tr_id        TEXT NOT NULL REFERENCES trading_ranges(id),
  seq          INTEGER NOT NULL,
  type         TEXT NOT NULL,
  t            INTEGER NOT NULL,
  tf           TEXT NOT NULL,
  price        REAL NOT NULL,
  side         TEXT NOT NULL,
  vol_ratio    REAL,
  spread_ratio REAL,
  close_pct    REAL,
  status       TEXT NOT NULL DEFAULT 'tentative',
  confirmed_by TEXT,
  note         TEXT,
  created_by   TEXT NOT NULL,
  created_at   INTEGER NOT NULL,
  updated_at   INTEGER NOT NULL,
  UNIQUE (tr_id, type, t)
);
CREATE INDEX IF NOT EXISTS ix_tr_events_tr ON tr_events(tr_id, t);
CREATE TABLE IF NOT EXISTS tr_event_deletions (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  tr_id      TEXT NOT NULL,
  event      TEXT NOT NULL,
  reason     TEXT NOT NULL,
  deleted_at INTEGER NOT NULL
);
ALTER TABLE setups ADD COLUMN tr_id TEXT;
ALTER TABLE setups ADD COLUMN event_ref TEXT;
ALTER TABLE setups ADD COLUMN expects TEXT;
ALTER TABLE setups ADD COLUMN phase TEXT;
""",
    # TM - #TR-BRANCH - Nhanh kich ban TR
    # Nhanh cua TR khong luu: suy ra tu event va schematic moi lan doc (snapshot cu cung tinh lai duoc).
    # tr_prob_history: moi lan prob_evidence doi, gan plan revision sinh ra cung lan ghi.
    """
ALTER TABLE setups ADD COLUMN branch TEXT;
ALTER TABLE setups ADD COLUMN entry_event TEXT;
ALTER TABLE setups ADD COLUMN ref_event TEXT;
ALTER TABLE setups ADD COLUMN label TEXT;
CREATE INDEX IF NOT EXISTS ix_setups_tr ON setups(tr_id, status);
ALTER TABLE trading_ranges ADD COLUMN prob_evidence TEXT;
ALTER TABLE trading_ranges ADD COLUMN prob_accumulation INTEGER;
ALTER TABLE trading_ranges ADD COLUMN prob_distribution INTEGER;
CREATE TABLE IF NOT EXISTS tr_prob_history (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  tr_id             TEXT NOT NULL REFERENCES trading_ranges(id),
  at                INTEGER NOT NULL,
  prob_accumulation INTEGER,
  prob_distribution INTEGER,
  evidence          TEXT NOT NULL,
  bias_date         TEXT,
  plan_revision     INTEGER
);
CREATE INDEX IF NOT EXISTS ix_tr_prob_history ON tr_prob_history(tr_id, at);
""",
    # TM - #OFF-PLAN - Canh bao lenh ngoai ke hoach
    # Moi vi the watcher thay deu co mot dong (ke ca IN_PLAN, de so sanh trong / ngoai ke hoach).
    # code chi cap cho dong can Tan danh gia (ngoai ke hoach, hoac trong ke hoach ma pham rule).
    # opened_at / closed_at la epoch ms. orders: order id da xu ly (lenh mo dau roi cac lenh them).
    """
CREATE TABLE IF NOT EXISTS off_plan_trades (
  id                TEXT NOT NULL PRIMARY KEY,
  code              TEXT UNIQUE,
  position_id       TEXT,
  symbol            TEXT NOT NULL,
  side              TEXT NOT NULL,
  trade_date        TEXT NOT NULL,
  opened_at         INTEGER NOT NULL,
  closed_at         INTEGER,
  entry_avg         REAL,
  qty               REAL,
  margin_usd        REAL,
  leverage          REAL,
  exchange_sl       REAL,
  exchange_tp       REAL,
  classification    TEXT NOT NULL,
  flags             TEXT NOT NULL DEFAULT '[]',
  matched_setup_id  TEXT,
  candidate_setups  TEXT,
  tr_snapshot       TEXT,
  rule_check        TEXT,
  rule_set          TEXT,
  explain           TEXT,
  orders            TEXT NOT NULL DEFAULT '[]',
  realized_pnl      REAL,
  fee               REAL,
  r_multiple        REAL,
  review_status     TEXT NOT NULL DEFAULT 'PENDING',
  tan_reason        TEXT,
  claude_assessment TEXT,
  verdict           TEXT,
  lesson            TEXT,
  add_to_plan       INTEGER,
  notified          INTEGER NOT NULL DEFAULT 0,
  notify_error      TEXT,
  created_at        INTEGER NOT NULL,
  updated_at        INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_off_plan_day ON off_plan_trades(trade_date, symbol);
CREATE INDEX IF NOT EXISTS ix_off_plan_open ON off_plan_trades(symbol, closed_at);
CREATE TABLE IF NOT EXISTS off_plan_events (
  id           TEXT NOT NULL PRIMARY KEY,
  off_plan_id  TEXT NOT NULL REFERENCES off_plan_trades(id),
  event        TEXT NOT NULL,
  details      TEXT,
  at           INTEGER NOT NULL,
  notified     INTEGER NOT NULL DEFAULT 0,
  notify_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_off_plan_events ON off_plan_events(off_plan_id, at);
""",
    # TM - #NOTIFY-CHANNEL - Tách kênh thông báo theo cặp
    # Token / webhook KHONG luu o day: *_ref la ten bien moi truong (hoac ten secret luu tren volume).
    # Mot (symbol, category) co the co nhieu dong route -> gui nhieu kenh. '*' = moi cap / moi loai.
    """
CREATE TABLE IF NOT EXISTS notify_channels (
  id                     TEXT NOT NULL PRIMARY KEY,
  name                   TEXT NOT NULL,
  provider               TEXT NOT NULL,
  telegram_bot_token_ref TEXT,
  telegram_chat_id       TEXT,
  telegram_thread_id     INTEGER,
  discord_webhook_ref    TEXT,
  discord_username       TEXT,
  discord_avatar_url     TEXT,
  enabled                INTEGER NOT NULL DEFAULT 1,
  last_ok_at             INTEGER,
  last_error             TEXT,
  last_error_at          INTEGER,
  created_at             INTEGER NOT NULL,
  updated_at             INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS notify_routes (
  id           TEXT NOT NULL PRIMARY KEY,
  symbol       TEXT NOT NULL,
  category     TEXT NOT NULL,
  channel_id   TEXT NOT NULL REFERENCES notify_channels(id),
  min_severity TEXT NOT NULL DEFAULT 'low',
  digest       INTEGER NOT NULL DEFAULT 0,
  enabled      INTEGER NOT NULL DEFAULT 1,
  created_at   INTEGER NOT NULL,
  updated_at   INTEGER NOT NULL,
  UNIQUE (symbol, category, channel_id)
);
CREATE TABLE IF NOT EXISTS notify_log (
  id              TEXT NOT NULL PRIMARY KEY,
  symbol          TEXT NOT NULL,
  category        TEXT NOT NULL,
  severity        TEXT NOT NULL,
  channel_id      TEXT,
  dedupe_key      TEXT,
  status          TEXT NOT NULL,
  error           TEXT,
  payload_preview TEXT,
  created_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_notify_log_at ON notify_log(created_at);
CREATE INDEX IF NOT EXISTS ix_notify_log_symbol ON notify_log(symbol, created_at);
""",
    # TM - #BAMCP-PERF - R8 do dac: moi loi goi tool MCP mot dong
    """
CREATE TABLE IF NOT EXISTS tool_metrics (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  ts             INTEGER NOT NULL,
  tool           TEXT    NOT NULL,
  symbol         TEXT    NOT NULL DEFAULT '',
  args_hash      TEXT,
  response_chars INTEGER NOT NULL DEFAULT 0,
  elapsed_ms     REAL    NOT NULL,
  error          TEXT
);
CREATE INDEX IF NOT EXISTS ix_tool_metrics_ts ON tool_metrics(ts);
CREATE INDEX IF NOT EXISTS ix_tool_metrics_symbol ON tool_metrics(symbol, ts);
""",
    # TM - #TREND-ZONE - Lọc xu hướng & vùng entry động
    # setups: cong HTF (counter_htf, capital_cap_pct), ATR luc tao, chia tang (ladder_id, tier, capital_pct),
    # setup con LPSY/LPS (parent_code). setup_reviews: auto_version tang khi cach cham doi -> tinh lai,
    # auto_meta = khop gia dinh, cham target trong 72h. replan_events: su kien can phan tich lai.
    """
ALTER TABLE setups ADD COLUMN counter_htf INTEGER;
ALTER TABLE setups ADD COLUMN capital_cap_pct REAL;
ALTER TABLE setups ADD COLUMN atr_h4 REAL;
ALTER TABLE setups ADD COLUMN atr_h1 REAL;
ALTER TABLE setups ADD COLUMN atr_m15 REAL;
ALTER TABLE setups ADD COLUMN dist_atr_h4 REAL;
ALTER TABLE setups ADD COLUMN dist_pct REAL;
ALTER TABLE setups ADD COLUMN ladder_id TEXT;
ALTER TABLE setups ADD COLUMN tier INTEGER;
ALTER TABLE setups ADD COLUMN capital_pct REAL;
ALTER TABLE setups ADD COLUMN parent_code TEXT;
CREATE INDEX IF NOT EXISTS ix_setups_ladder ON setups(ladder_id);
ALTER TABLE setup_reviews ADD COLUMN auto_version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE setup_reviews ADD COLUMN auto_meta TEXT;
CREATE TABLE IF NOT EXISTS replan_events (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol        TEXT NOT NULL,
  code          TEXT NOT NULL,
  at            INTEGER NOT NULL,
  dedupe_key    TEXT NOT NULL UNIQUE,
  details       TEXT,
  notified      INTEGER NOT NULL DEFAULT 0,
  notify_error  TEXT,
  webhook_at    INTEGER,
  webhook_error TEXT
);
CREATE INDEX IF NOT EXISTS ix_replan_symbol ON replan_events(symbol, at);
""",
]

_MIGRATED: set[str] = set()
_LOCK = threading.Lock()


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def migrate(path: Path | str) -> int:
    key = str(Path(path).resolve())
    with _LOCK:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with closing(connect(path)) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
            row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
            current = int(row["v"] or 0) if row else 0
            for version, ddl in enumerate(MIGRATIONS[current:], start=current + 1):
                with conn:
                    for statement in [s for s in ddl.split(";") if s.strip()]:
                        conn.execute(statement)
                    conn.execute("DELETE FROM schema_version")
                    conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
                current = version
        _MIGRATED.add(key)
        return current


def ensure(path: Path | str) -> None:
    if str(Path(path).resolve()) not in _MIGRATED:
        migrate(path)
