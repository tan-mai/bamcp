# syntax=docker/dockerfile:1

# ---------- build stage: cai dep vao venv rieng ----------
FROM python:3.12-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build
COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt

# ---------- runtime stage ----------
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/opt/venv/bin:$PATH" \
    BAMCP_CONFIG=/app/config.yaml \
    BAMCP_DATA_ROOT=/data

# User khong phai root. UID co dinh de quyen tren volume on dinh giua cac lan build.
RUN groupadd --system --gid 10001 bamcp \
    && useradd --system --uid 10001 --gid bamcp --no-create-home bamcp

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY server.py exchanges.py settings.py admin.py admin_ui.py probe.py config.yaml ./
# ORB: logic thuan, M5 lich su, scheduler + state, backtest, trang quan ly phien
COPY orb.py orb_history.py orb_runtime.py orb_backtest.py admin_orb.py ./
# TM - #ORB-RULES - ORB Rule Set: bo rule ORB rieng (orb.py import module nay)
COPY orb_rules.py ./

# TM - #GANN-TW - Gann Time Windows
COPY klines_coverage.py gann_pivots.py gann_windows.py gann_backtest.py admin_gann.py ./
# TM - #GANN-PL - Gann Price Levels
COPY gann_levels.py ./
# TM - #KL-SQL - Kline storage SQLite
COPY sqlite_db.py kline_store.py kline_migrate.py ./
# TM - #M5-FETCH - Per-timeframe schedules + M5
COPY cron_utc.py fetch_schedules.py admin_schedules.py ./
# TM - #ENTRY-ALERT - Entry setups & alerts
COPY entry_logic.py entry_store.py entry_watcher.py notifier.py admin_entry.py ./
# TM - #NOTIFY-CHANNEL - Tách kênh thông báo theo cặp
COPY notify_logic.py notify_store.py admin_notify.py ./
# TM - #DASHBOARD - Setup dashboard
COPY dashboard_logic.py dashboard_store.py dashboard_auth.py dashboard_ui.py admin_dashboard.py bamcp_cli.py ./
# TM - #ADMIN-LOGIN - Form dang nhap admin
COPY admin_auth.py ./
# TM - #WYCKOFF-TR - Wyckoff phases and events on locked TR
COPY tr_logic.py ./
# TM - #TREND-ZONE - Lọc xu hướng & vùng entry động (server, entry_watcher, admin_entry import module nay)
COPY trend_zone.py ./
# TM - #OFF-PLAN - Canh bao lenh ngoai ke hoach
COPY off_plan_logic.py off_plan_store.py off_plan_watcher.py ./
# TM - #BOOKMAP - Order flow Bookmap: collector chay container rieng cung image (service bamcp-orderflow)
COPY orderflow_config.py orderflow_store.py orderflow_logic.py orderflow_collector.py orderflow_backfill.py admin_orderflow.py ./
# TM - #LIQ-WALLS - Tường thanh khoản: wall tracker / rebuild_walls / truy van vung tuong
COPY orderflow_walls.py ./
# TM - #BAMCP-PERF - JSON gon, goi phan tich, do dac tool_metrics; perf_compare chay trong container
# (docker compose exec bamcp python scripts/perf_compare.py), giong probe.py
COPY perf_logic.py perf_store.py ./
COPY scripts/perf_compare.py ./scripts/
COPY static ./static
# Lenh `bamcp dashboard create-owner <username>`. Sinh ngay trong image de khong phu thuoc
# kieu xuong dong cua file tren may build.
RUN printf '#!/bin/sh\nexec python /app/bamcp_cli.py "$@"\n' > /usr/local/bin/bamcp \
    && chmod 755 /usr/local/bin/bamcp

RUN mkdir -p /data/klines /data/bias /data/journal /data/journal/orb_skips \
             /data/orb/state /data/orb/logs /data/orb/history /data/orb/backtests \
             /data/time_windows/pivots /data/time_windows/backtests \
             /data/orderflow/logs /data/orderflow/tmp \
    && chown -R bamcp:bamcp /data /app

USER bamcp
EXPOSE 8848

# Path phai khop server.health_path trong config.yaml
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request as u, sys; sys.exit(0 if u.urlopen('http://127.0.0.1:8848/healthz', timeout=4).status == 200 else 1)"

CMD ["python", "server.py"]
