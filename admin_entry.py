# TM - #ENTRY-ALERT - Entry setups & alerts
from __future__ import annotations

import html
import json
from typing import Any

import admin_ui
import entry_logic
import trend_zone  # TM - #TREND-ZONE - Lọc xu hướng & vùng entry động

CSS = """
  table.params td { vertical-align:middle; }
  table.params input[type=text] { min-width:90px; }
  tr.timeline > td { background:var(--surface-2); }
  .row > .end.pad { padding-bottom:9px; }
"""

PAGE = """<div class="page-head">
  <h1>Setups &amp; cảnh báo vào lệnh</h1>
  <p class="sub">Watcher xét setup trên mỗi nến M5 đã đóng (xem <a href="__SCHEDULES_PATH__">lịch kéo nến</a>)
    và báo qua Discord / Telegram.</p>
</div>
<div id="msg" data-msg="toast"></div>
__SETUP_BANNER__
__CFG_WARNING__

  <div class="card">
    <h2>Setups</h2>
    <form class="row" method="get">
      <div><label for="q_date">bias_date</label><input type="date" id="q_date" name="date" value="__Q_DATE__"></div>
      <div><label for="q_status">Trạng thái</label><select id="q_status" name="status">__STATUS_OPTIONS__</select></div>
      <div class="end" style="flex:0 0 auto"><button type="submit">Lọc</button></div>
    </form>
    <div class="scroll" style="margin-top:16px"><table>
      <thead><tr><th>Code</th><th>Hướng</th><th>Trạng thái</th><th>Vùng</th><th>Entry / SL / TP</th>
        <th>Trigger</th><th>Hết hạn</th><th>Event gần nhất</th><th></th></tr></thead>
      <tbody id="setup_rows">__SETUP_ROWS__</tbody>
    </table></div>
  </div>

  <div class="card">
    <h2>Tạo setup tay</h2>
    <p class="hint">Đi qua đúng kiểm tra của save_setups (created_by = admin). Không huỷ setup cũ.</p>
    <div class="row">
      <div><label for="s_symbol">Cặp</label><select id="s_symbol">__SYMBOL_OPTIONS__</select></div>
      <div><label for="s_direction">Hướng</label><select id="s_direction"><option>long</option><option>short</option></select></div>
      <div><label for="s_trigger">trigger_type</label><select id="s_trigger">__TRIGGER_OPTIONS__</select></div>
      <div><label for="s_bias">bias_date</label><input type="date" id="s_bias" value="__TODAY__"></div>
    </div>
    <!-- TM - #TR-BRANCH - Nhanh kich ban va ten tuong minh -->
    <div class="row">
      <div><label for="s_branch">branch <span class="small">· acc chỉ long, dist chỉ short</span></label>
        <select id="s_branch">__BRANCH_OPTIONS__</select></div>
      <div><label for="s_entry_event">entry_event</label><select id="s_entry_event">__ENTRY_EVENT_OPTIONS__</select></div>
      <div><label for="s_ref_event">ref_event <span class="small">· tuỳ chọn</span></label>
        <input type="text" id="s_ref_event" placeholder="SOW#1"></div>
      <div><label for="s_label">label <span class="small">· trống = tự sinh</span></label><input type="text" id="s_label"></div>
    </div>
    <div class="row">
      <div><label for="s_zl">zone_low</label><input type="number" step="any" id="s_zl"></div>
      <div><label for="s_zh">zone_high</label><input type="number" step="any" id="s_zh"></div>
      <div><label for="s_entry">entry</label><input type="number" step="any" id="s_entry"></div>
      <div><label for="s_stop">stop</label><input type="number" step="any" id="s_stop"></div>
      <div><label for="s_target">target</label><input type="number" step="any" id="s_target"></div>
      <div><label for="s_inv">invalidate_level</label><input type="number" step="any" id="s_inv"></div>
    </div>
    <div class="row">
      <div><label for="s_ctype">confirm_type</label><select id="s_ctype"><option value="">không</option>
        <option>close_above</option><option>close_below</option></select></div>
      <div><label for="s_clevel">confirm_level</label><input type="number" step="any" id="s_clevel"></div>
      <div><label for="s_chase">max_chase</label><input type="number" step="any" id="s_chase" placeholder="trống = tự tính"></div>
      <div><label for="s_expires">expires_at <span class="small">· trống = hết ngày</span></label>
        <input type="text" id="s_expires" placeholder="YYYY-MM-DD HH:MM"></div>
      <div class="end pad"><label class="check"><input type="checkbox" id="s_m15" checked> m15_filter</label></div>
    </div>
    <label for="s_params">trigger_params (JSON) <span class="small">· rejection bắt buộc có max_vol_mult hoặc min_vol_mult</span></label>
    <textarea id="s_params" rows="3" placeholder='{"vol_mult": 1.8, "ref_low": 67100}'></textarea>
    <label for="s_note">Ghi chú</label><input type="text" id="s_note">
    <div class="actions"><button type="button" class="primary" id="b_create">Tạo setup</button></div>
  </div>

  <div class="card">
    <h2>Watcher</h2>
    <p class="hint">Chạy ở giây thứ 20 sau mỗi mốc 5 phút. Lần quét gần nhất: __LAST_SCAN__</p>
    <div class="row">
      <div><label for="w_deadline">plan_deadline_utc (HH:MM UTC)</label>
        <input type="text" id="w_deadline" value="__W_DEADLINE__"></div>
      <div class="end pad"><label class="check"><input type="checkbox" id="w_enabled"__W_ENABLED__> Bật watcher</label></div>
    </div>
    <label for="w_symbols">watch_symbols</label>
    <select id="w_symbols" multiple>__W_SYMBOL_OPTIONS__</select>
    <div class="hint">Giữ Ctrl / Cmd để chọn nhiều.</div>
    <label>Tham số mặc định và override theo cặp (ô trống = kế thừa mặc định)</label>
    <div class="scroll"><table class="params"><thead><tr><th>Tham số</th><th>Mặc định</th>__PARAM_HEAD__</tr></thead>
      <tbody>__PARAM_ROWS__</tbody></table></div>
    <p class="hint">Thứ tự ưu tiên: trigger_params của setup → override theo cặp → mặc định.
      max_chase không có mặc định: watcher tự tính cho từng setup.</p>
    <div class="actions"><button type="button" class="primary" id="b_watcher">Lưu watcher</button></div>
  </div>

  <!-- TM - #TREND-ZONE - Lọc xu hướng & vùng entry động -->
  <div class="card">
    <h2>Xu hướng &amp; vùng entry · #TREND-ZONE</h2>
    <p class="hint">Cổng HTF của save_setups, ngưỡng ATR khi lưu setup (chỉ cảnh báo), breakout SOW/SOS (max_chase,
      chia vốn, setup LPSY/LPS con), phân tích lại theo sự kiện và replan_webhook. Có hiệu lực ngay.</p>
    __TZ_SECTIONS__
    <div class="actions"><button type="button" class="primary" id="b_trend">Lưu #TREND-ZONE</button></div>
    <label>Sự kiện cần phân tích lại (24h gần nhất)</label>
    <div class="scroll"><table>
      <thead><tr><th>Lúc</th><th>Cặp</th><th>Mã</th><th>Chi tiết</th><th>Tin</th><th>Webhook</th></tr></thead>
      <tbody>__TZ_EVENTS__</tbody>
    </table></div>
  </div>

  <!-- TM - #OFF-PLAN - Canh bao lenh ngoai ke hoach -->
  <div class="card">
    <h2>Off-plan · lệnh ngoài kế hoạch</h2>
    <p class="hint">position_watcher đối chiếu mỗi vị thế mới trên sàn với setup trong ngày và báo lệnh ngoài
      kế hoạch (mã OP-...). Chỉ cảnh báo, không chặn hay đóng lệnh. Cần bật đọc tài khoản sàn.
      Lần poll gần nhất: __OP_LAST__</p>
    __OP_WARNING__
    <div class="row">
      <div><label for="op_poll">poll_seconds</label><input type="number" id="op_poll" min="5" max="300" value="__OP_POLL__"></div>
      <div><label for="op_grace">no_stop_grace_seconds</label><input type="number" id="op_grace" min="0" max="3600" value="__OP_GRACE__"></div>
      <div><label for="op_revenge">revenge_window_minutes</label><input type="number" id="op_revenge" min="0" max="1440" value="__OP_REVENGE__"></div>
      <div class="end pad"><label class="check"><input type="checkbox" id="op_enabled"__OP_ENABLED__> Bật</label></div>
    </div>
    <p class="hint">Kênh nhận tin off-plan: route <code>* + OFF_PLAN</code> ở trang Thông báo (không có thì theo route của cặp / kênh mặc định).</p>
    <label>Gửi tin cho loại <span class="small">· IN_PLAN = trong kế hoạch nhưng vi phạm rule / thiếu SL</span></label>
    <div class="row">__OP_KIND_BOXES__</div>
    <div class="actions"><button type="button" class="primary" id="b_off_plan">Lưu off-plan</button></div>
  </div>

  <!-- TM - #NOTIFY-CHANNEL - Tách kênh thông báo theo cặp: kenh, route, gui thu o trang rieng -->
  <div class="card">
    <h2>Thông báo</h2>
    <p class="hint">Kênh Telegram / Discord theo từng cặp, route, giờ yên lặng và gửi thử nằm ở trang
      <a href="__NOTIFY_PATH__">Thông báo</a>.</p>
    <div class="small">__NOTIFY_SUMMARY__</div>
  </div>
  __SETUP_FIELD__
<script>
const ACTION = __ACTION_PATH__;
const PARAM_KEYS = __PARAM_KEYS__;
const OVERRIDE_SYMBOLS = __OVERRIDE_SYMBOLS__;
const $ = (id) => document.getElementById(id);

function say(text, ok, box) { const b = $(box || "msg"); b.textContent = text; b.className = ok ? "ok" : "err"; }

async function act(body, button, box) {
  if (button) button.disabled = true;
  const token = $("setup_token");
  if (token) body.setup_token = token.value;
  try {
    const res = await fetch(ACTION, {method: "POST", headers: {"Content-Type": "application/json"},
                                     body: JSON.stringify(body)});
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
    return data;
  } catch (e) { say(e.message, false, box); return null; }
  finally { if (button) button.disabled = false; }
}

function cell(v) { return v === null || v === undefined || v === "" ? "" : String(v); }
function num(id) { const v = $(id).value.trim(); return v === "" ? null : Number(v); }

$("b_watcher").addEventListener("click", async (e) => {
  const defaults = {}, overrides = {};
  OVERRIDE_SYMBOLS.forEach((s) => { overrides[s] = {}; });
  document.querySelectorAll("table.params input[data-key]").forEach((box) => {
    const key = box.dataset.key, sym = box.dataset.symbol;
    let value = box.type === "checkbox" ? box.checked : box.value.trim();
    if (box.type === "text" && value === "") return;
    if (box.dataset.kind === "bool" && box.type === "text") value = ["1", "true", "yes", "co"].includes(value.toLowerCase());
    else if (box.type === "text") value = Number(value);
    if (sym) overrides[sym][key] = value; else defaults[key] = value;
  });
  const data = await act({action: "watcher_save", enabled: $("w_enabled").checked,
    plan_deadline_utc: $("w_deadline").value.trim(),
    watch_symbols: Array.from($("w_symbols").selectedOptions).map((o) => o.value),
    defaults: defaults, symbol_overrides: overrides}, e.target);
  if (data) { say("Đã lưu watcher", true); setTimeout(() => location.reload(), 700); }
});

// TM - #OFF-PLAN - Canh bao lenh ngoai ke hoach
$("b_off_plan").addEventListener("click", async (e) => {
  const kinds = Array.from(document.querySelectorAll("input[data-op-kind]")).filter((b) => b.checked).map((b) => b.dataset.opKind);
  const data = await act({action: "off_plan_save", enabled: $("op_enabled").checked, poll_seconds: num("op_poll"),
    no_stop_grace_seconds: num("op_grace"), revenge_window_minutes: num("op_revenge"),
    notify_classifications: kinds}, e.target);
  if (data) { say("Đã lưu off-plan", true); setTimeout(() => location.reload(), 700); }
});

// TM - #TREND-ZONE - Lọc xu hướng & vùng entry động
$("b_trend").addEventListener("click", async (e) => {
  const block = {};
  document.querySelectorAll("[data-tz-section]").forEach((box) => {
    const section = box.dataset.tzSection, key = box.dataset.tzKey;
    block[section] = block[section] || {};
    block[section][key] = box.type === "checkbox" ? box.checked
      : (box.dataset.tzKind === "url" ? box.value.trim() : (box.value.trim() === "" ? null : Number(box.value)));
  });
  const data = await act({action: "trend_zone_save", trend_zone: block}, e.target);
  if (data) { say("Đã lưu #TREND-ZONE", true); setTimeout(() => location.reload(), 700); }
});

$("b_create").addEventListener("click", async (e) => {
  let params = {};
  const raw = $("s_params").value.trim();
  if (raw) { try { params = JSON.parse(raw); } catch (err) { say("trigger_params không phải JSON: " + err.message, false); return; } }
  const setup = {direction: $("s_direction").value, trigger_type: $("s_trigger").value,
    bias_date: $("s_bias").value, zone_low: num("s_zl"), zone_high: num("s_zh"), entry: num("s_entry"),
    stop: num("s_stop"), target: num("s_target"), invalidate_level: num("s_inv"),
    confirm_type: $("s_ctype").value || null, confirm_level: num("s_clevel"), max_chase: num("s_chase"),
    expires_at: $("s_expires").value.trim() || null, m15_filter: $("s_m15").checked,
    trigger_params: params, note: $("s_note").value.trim(),
    // TM - #TR-BRANCH - Nhanh kich ban va ten tuong minh
    branch: $("s_branch").value, entry_event: $("s_entry_event").value,
    ref_event: $("s_ref_event").value.trim() || null, label: $("s_label").value.trim() || null};
  const data = await act({action: "setup_create", symbol: $("s_symbol").value, setup: setup}, e.target);
  if (!data) return;
  if (data.rejected.length) { say("Bị từ chối: " + data.rejected[0].error, false); return; }
  const s = data.saved[0];
  say("Đã tạo " + s.code + " (" + s.label + ") · max_chase " + s.max_chase_effective + " · check_trade "
      + (s.check_trade.would_pass ? "pass" : "fail: " + s.check_trade.rule_violations.join("; ")), true);
  setTimeout(() => location.reload(), 1500);
});

document.addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  if (b.dataset.act === "cancel") {
    const reason = prompt("Lý do huỷ " + b.dataset.code + "?");
    if (!reason) return;
    if (await act({action: "setup_cancel", id: b.dataset.id, reason: reason}, b)) {
      say("Đã huỷ " + b.dataset.code, true); setTimeout(() => location.reload(), 700);
    }
  } else if (b.dataset.act === "timeline") {
    const row = b.closest("tr");
    if (row.nextElementSibling && row.nextElementSibling.classList.contains("timeline")) {
      row.nextElementSibling.remove(); return;
    }
    const data = await act({action: "setup_events", id: b.dataset.id}, b);
    if (!data) return;
    const tr = document.createElement("tr");
    tr.className = "timeline";
    const td = document.createElement("td");
    td.colSpan = 9;
    const table = document.createElement("table");
    table.innerHTML = "<thead><tr><th>Lúc</th><th>Event</th><th>Từ → sang</th><th>Nến</th><th>Giá</th><th>Tin</th><th>Chi tiết</th></tr></thead>";
    const body = document.createElement("tbody");
    data.events.forEach((ev) => {
      const r = document.createElement("tr");
      const tin = ev.notify_error ? "lỗi: " + ev.notify_error : (ev.notified ? "đã gửi" : "");
      [ev.at, ev.event, cell(ev.from_status) + " → " + cell(ev.to_status), cell(ev.candle), cell(ev.price),
       tin, JSON.stringify(ev.details)].forEach((v) => {
        const c = document.createElement("td"); c.textContent = v; c.className = "small"; r.appendChild(c);
      });
      body.appendChild(r);
    });
    table.appendChild(body);
    td.appendChild(table);
    tr.appendChild(td);
    row.after(tr);
  }
});
</script>
"""

SETUP_BANNER = """<div class="warn">
<strong>Chưa đặt mật khẩu.</strong> Mọi thao tác ghi cần <em>setup token</em> in trong log container
(ô ở cuối trang).
</div>"""

SETUP_FIELD = """<div class="card"><label for="setup_token">Setup token</label>
  <input type="text" id="setup_token" autocomplete="off" placeholder="dán chuỗi từ dòng BAMCP SETUP TOKEN"></div>"""

GO = ("ENTRY_VALID",)
STOPPED = ("BLOCKED", "MISSED", "INVALIDATED", "EXPIRED", "CANCELLED",
           "PRUNED")  # TM - #TR-BRANCH - loai vi nguoc nhanh TR


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _js(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c")


def _num(value: Any) -> str:
    if value is None:
        return "—"
    value = float(value)
    return f"{value:.2f}".rstrip("0").rstrip(".") if abs(value) >= 100 else f"{value:.6g}"


def _options(values: list[str], selected: Any = None, labels: dict[str, str] | None = None) -> str:
    chosen = selected if isinstance(selected, (list, tuple, set)) else [selected]
    return "".join(f'<option value="{_e(v)}"{" selected" if v in chosen else ""}>'
                   f'{_e((labels or {}).get(v, v))}</option>' for v in values)


def _setup_rows(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return '<tr><td colspan="9" class="small">Không có setup nào khớp bộ lọc.</td></tr>'
    out = []
    for s in rows:
        css = "go" if s["status"] in GO else "no" if s["status"] in STOPPED else ""
        last = s.get("last_event") or {}
        trigger = s["trigger_type"] + (f' → {s["confirm_type"]} {_num(s["confirm_level"])}'
                                       if s.get("confirm_type") else "")
        chase = (s.get("state") or {}).get("max_chase")
        cancel = ("" if s["terminal"] else
                  f'<button class="danger" data-act="cancel" data-id="{_e(s["id"])}" '
                  f'data-code="{_e(s["code"])}">Huỷ</button>')
        # TM - #ENTRY-HTF - Huong khung lon va nhan setup nguoc
        counter = s.get("htf_counter") or []
        htf = (f'<div class="small">{_e(entry_logic.htf_text(s.get("htf")))}</div>'
               + (f'<span class="pill no">NGƯỢC {_e(", ".join(counter))}</span>' if counter else ""))
        # TM - #TREND-ZONE - setup nguoc cong HTF (von gioi han), setup con, khoang cach theo ATR luc tao
        if s.get("counter_htf"):
            cap = s.get("capital_cap_pct")
            htf += f'<span class="pill no">NGƯỢC HTF{f" · vốn ≤{cap:g}%" if cap else ""}</span>'
        if s.get("parent_code"):
            htf += f'<div class="small">con của {_e(s["parent_code"])}</div>'
        if s.get("dist_atr_h4") is not None:
            htf += f'<div class="small">cách vùng {_e(s["dist_atr_h4"])}× ATR H4 lúc tạo</div>'
        # TM - #TR-BRANCH - Ten tuong minh va ly do loai
        label = f'<div class="small">{_e(s.get("label"))}</div>' if s.get("label") else ""
        pruned = ((s.get("state") or {}).get("pruned") or {}).get("reason")
        pruned = f'<div class="small">{_e(pruned)}</div>' if pruned else ""
        out.append(
            "<tr>"
            f'<td><b>{_e(s["code"])}</b>{label}<div class="small">{_e(s["created_by"])} · {_e(s["created_at"])}</div>'
            f'{pruned}</td>'
            f'<td>{_e(s["direction"])}{htf}</td><td><span class="pill {css}">{_e(s["status"])}</span></td>'
            f'<td class="num">{_num(s["zone_low"])}–{_num(s["zone_high"])}</td>'
            f'<td class="num">{_num(s["entry"])} / {_num(s["stop"])} / {_num(s["target"])}'
            f'<div class="small">max_chase {_num(chase if chase is not None else s.get("max_chase"))}'
            f' · inv {_num(s["invalidate_level"])}</div></td>'
            f'<td>{_e(trigger)}<div class="small">{_e(s.get("volume_rule"))}</div></td>'
            f'<td class="small">{_e(s["expires_at"])}</td>'
            f'<td class="small">{_e(last.get("event"))} {_e(last.get("at"))}'
            f'{" · lỗi tin" if last.get("notify_error") else ""}</td>'
            f'<td class="act"><button data-act="timeline" data-id="{_e(s["id"])}">Timeline</button>{cancel}</td>'
            "</tr>")
    return "".join(out)


def _param_rows(keys: list[str], defaults: dict[str, Any], overrides: dict[str, dict[str, Any]],
                symbols: list[str]) -> str:
    out = []
    for key in keys:
        value = defaults.get(key)
        if isinstance(value, bool):
            first = f'<input type="checkbox" data-key="{_e(key)}"{" checked" if value else ""}>'
        else:
            first = f'<input type="text" data-key="{_e(key)}" value="{_e(value)}">'
        cells = [f"<td><code>{_e(key)}</code></td><td>{first}</td>"]
        for sym in symbols:
            ov = (overrides.get(sym) or {}).get(key)
            kind = "bool" if isinstance(value, bool) else "num"
            cells.append(f'<td><input type="text" data-key="{_e(key)}" data-symbol="{_e(sym)}" '
                         f'data-kind="{kind}" value="{_e("" if ov is None else str(ov).lower() if isinstance(ov, bool) else ov)}"></td>')
        out.append("<tr>" + "".join(cells) + "</tr>")
    return "".join(out)


# TM - #TREND-ZONE - Lọc xu hướng & vùng entry động
TZ_SECTIONS = {
    "htf_gate": "Cổng HTF", "checks": "Kiểm tra vùng theo ATR (cảnh báo)", "breakout": "Breakout SOW/SOS",
    "setup": "Setup", "replan": "Phân tích lại theo sự kiện", "review": "Chấm điểm",
}
TZ_LABELS = {
    ("htf_gate", "enabled"): "Bật cổng HTF (từ chối setup ngược HTF)",
    ("htf_gate", "counter_cap_pct"): "Vốn tối đa setup ngược HTF (%)",
    ("checks", "zone_min_atr_h1"): "Vùng tối thiểu (× ATR H1, 0 = tắt)",
    ("checks", "stop_min_atr_m15"): "Entry → SL tối thiểu (× ATR M15)",
    ("checks", "dist_max_atr_h4"): "Giá cách vùng tối đa (× ATR H4)",
    ("breakout", "max_chase_atr_m15"): "max_chase mặc định (× ATR M15)",
    ("breakout", "first_pct"): "Vốn vào ngay ở ENTRY_VALID (%)",
    ("breakout", "child_enabled"): "Tự sinh setup LPSY / LPS con",
    ("breakout", "child_stop_atr_m15"): "Stop con: đỉnh/đáy nến trigger ± × ATR M15",
    ("breakout", "child_hours"): "Setup con hết hạn sau (giờ)",
    ("setup", "expiry_hours"): "expires_at mặc định = lúc tạo + (giờ)",
    ("replan", "enabled"): "Bật phát hiện sự kiện",
    ("replan", "pivot_bars"): "Swing H1: số nến mỗi bên",
    ("replan", "tr_break_atr_h4"): "TR_BREAK: H1 đóng ngoài TR (× ATR H4)",
    ("replan", "stale_dist_atr_h4"): "PLAN_STALE: mọi setup xa hơn (× ATR H4)",
    ("replan", "swing_lookback_hours"): "NEW_H1_SWING: chỉ xét swing trong (giờ)",
    ("replan", "webhook_url"): "replan_webhook (POST JSON, trống = tắt)",
    ("replan", "webhook_cooldown_min"): "Webhook cooldown (phút / cặp)",
    ("replan", "webhook_max_per_day"): "Webhook tối đa (lần / ngày / cặp)",
    ("review", "horizon_hours"): "Mô phỏng SL/TP sau khớp tối đa (giờ)",
}


def _trend_sections(cfg: dict[str, Any]) -> str:
    out = []
    for section, title in TZ_SECTIONS.items():
        cells = []
        for (sec, key), (kind, _, _) in trend_zone.FIELDS.items():
            if sec != section:
                continue
            value = (cfg.get(section) or {}).get(key)
            attrs = f'data-tz-section="{_e(sec)}" data-tz-key="{_e(key)}" data-tz-kind="{_e(kind)}"'
            label = _e(TZ_LABELS.get((sec, key), f"{sec}.{key}"))
            if kind == "bool":
                cells.append(f'<div class="end pad"><label class="check"><input type="checkbox" {attrs}'
                             f'{" checked" if value else ""}> {label}</label></div>')
            elif kind == "url":
                cells.append(f'<div style="flex:2 1 320px"><label>{label}</label>'
                             f'<input type="text" {attrs} value="{_e(value)}" placeholder="https://..."></div>')
            else:
                cells.append(f'<div><label>{label}</label><input type="number" step="any" {attrs} '
                             f'value="{_e(value)}"></div>')
        out.append(f'<label>{_e(title)}</label><div class="row">{"".join(cells)}</div>')
    return "".join(out)


def _replan_rows(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return '<tr><td colspan="6" class="small">Chưa có sự kiện nào trong 24h.</td></tr>'
    out = []
    for row in reversed(rows):
        details = row.get("details") or {}
        text = (details.get("reason") or details.get("label") or details.get("setup_code")
                or (f'{details.get("kind")} {_num(details.get("price"))}' if row["code"] == "NEW_H1_SWING" else "")
                or (f'{details.get("side")} · close {_num(details.get("close"))}'
                    + (" · redraw_required" if details.get("redraw_required") else "")))
        hook = row.get("webhook_error") or (row.get("webhook_at") and "đã gửi") or ""
        out.append(f'<tr><td class="small">{_e(row.get("at"))}</td><td>{_e(row.get("symbol"))}</td>'
                   f'<td><code>{_e(row.get("code"))}</code></td><td class="small">{_e(text)}</td>'
                   f'<td class="small">{"lỗi: " + _e(row["notify_error"]) if row.get("notify_error") else ("đã gửi" if row.get("notified") else "")}</td>'
                   f'<td class="small">{_e(hook)}</td></tr>')
    return "".join(out)


# TM - #OFF-PLAN - Canh bao lenh ngoai ke hoach
def _off_plan_parts(op: dict[str, Any]) -> dict[str, str]:
    poll = op.get("last_poll") or {}
    last = (f'{poll.get("at_text")} · cặp {", ".join(poll.get("symbols") or []) or "—"} · {poll.get("positions", 0)} vị thế'
            + (f' · lỗi {poll["errors"]}' if poll.get("errors") else "")) if poll else "chưa poll"
    warning = ""
    if op.get("enabled") and not op.get("account_enabled"):
        warning = '<div class="warn">Đọc tài khoản sàn đang tắt — position_watcher không chạy.</div>'
    chosen = set(op.get("notify_classifications") or [])
    boxes = "".join(f'<div class="end pad" style="flex:0 0 auto"><label class="check"><input type="checkbox" '
                    f'data-op-kind="{_e(k)}"{" checked" if k in chosen else ""}> {_e(k)}</label></div>'
                    for k in op.get("kinds") or [])
    return {
        "__OP_LAST__": _e(last), "__OP_WARNING__": warning,
        "__OP_POLL__": _e(op.get("poll_seconds")), "__OP_GRACE__": _e(op.get("no_stop_grace_seconds")),
        "__OP_REVENGE__": _e(op.get("revenge_window_minutes")),
        "__OP_ENABLED__": " checked" if op.get("enabled") else "",
        "__OP_KIND_BOXES__": boxes,
    }


def render(view: dict[str, Any], *, action_path: str, admin_path: str, schedules_path: str,
           setup_required: bool, nav: list[admin_ui.NavItem] | None = None) -> str:
    notify = view["notify"]
    watcher = view["watcher"]
    override_symbols = view["override_symbols"]
    scan = view.get("last_scan") or {}
    scan_text = (f'{scan.get("at_text")} · cặp {", ".join(scan.get("symbols") or []) or "—"}'
                 + (f' · lỗi {scan["errors"]}' if scan.get("errors") else "")) if scan else "chưa quét"
    replacements = {
        "__SCHEDULES_PATH__": _e(schedules_path),
        "__SETUP_BANNER__": SETUP_BANNER if setup_required else "",
        "__SETUP_FIELD__": SETUP_FIELD if setup_required else "",
        "__CFG_WARNING__": "".join(f'<div class="warn">{_e(w)}</div>' for w in view.get("warnings") or []),
        # TM - #NOTIFY-CHANNEL - Tách kênh thông báo theo cặp
        "__NOTIFY_PATH__": _e(notify.get("path")),
        "__NOTIFY_SUMMARY__": _e(f"{notify.get('channels', 0)} kênh · {notify.get('routes', 0)} route · "
                                 f"kênh mặc định: {', '.join(notify.get('default') or []) or 'chưa đặt'}"),
        "__LAST_SCAN__": _e(scan_text),
        "__W_ENABLED__": " checked" if watcher.get("enabled") else "",
        "__W_DEADLINE__": _e(watcher.get("plan_deadline_utc")),
        "__W_SYMBOL_OPTIONS__": _options(view["symbols"], watcher.get("watch_symbols") or []),
        "__PARAM_HEAD__": "".join(f"<th>{_e(s)}</th>" for s in override_symbols),
        "__PARAM_ROWS__": _param_rows(view["param_keys"], watcher.get("defaults") or {},
                                      watcher.get("symbol_overrides") or {}, override_symbols),
        "__Q_DATE__": _e(view.get("date")),
        "__STATUS_OPTIONS__": _options([""] + ["active"] + view["statuses"], view.get("status"),
                                       {"": "tất cả", "active": "đang chạy"}),
        "__SETUP_ROWS__": _setup_rows(view.get("setups") or []),
        "__SYMBOL_OPTIONS__": _options(view["symbols"]),
        "__TRIGGER_OPTIONS__": _options(view["triggers"]),
        # TM - #TR-BRANCH - Nhanh kich ban va su kien vao lenh
        "__BRANCH_OPTIONS__": _options(list(entry_logic.SETUP_BRANCHES), "range"),
        "__ENTRY_EVENT_OPTIONS__": _options(list(entry_logic.ENTRY_EVENTS), None,
                                            {e: f"{e} ({d})" for e, d in entry_logic.ENTRY_EVENTS.items()}),
        "__TODAY__": _e(view.get("today")),
        "__ACTION_PATH__": _js(action_path),
        "__PARAM_KEYS__": _js(view["param_keys"]),
        "__OVERRIDE_SYMBOLS__": _js(override_symbols),
        # TM - #OFF-PLAN - Canh bao lenh ngoai ke hoach
        **_off_plan_parts(view.get("off_plan") or {}),
        # TM - #TREND-ZONE - Lọc xu hướng & vùng entry động
        "__TZ_SECTIONS__": _trend_sections(view.get("trend_zone") or trend_zone.merge_cfg({})),
        "__TZ_EVENTS__": _replan_rows(view.get("replan_recent") or []),
    }
    page = PAGE
    for needle, value in replacements.items():
        page = page.replace(needle, value)
    return admin_ui.page(title="Setups & cảnh báo", active="alerts", body=page, css=CSS,
                         nav=nav or admin_ui.fallback_nav(admin_path))
